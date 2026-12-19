"""Медиапланы: генератор + реестр (промежуточный контур аккаунта, пока без записи в
Битрикс/deal.amount). Хранение — 3 версии на group_id (старейшая удаляется). Каждое
«на согласование» = новая версия. Файлы (Excel/PDF) генерируются по запросу."""
import json
import os
from datetime import date, datetime
from io import BytesIO

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import Optional, List

from app.database import get_db
from app.permissions import require_permission
from app.audit import log_action
from app.sales import mp_row
from app import vat as vat_rules
from app.sales import periods
from app.notify import emit
from app.models import User, Counterparty, RolePermission
from app.sales.models import (SalesMediaPlan, SalesMediaPlanRow, SalesMediaPlanExtra,
                              SalesAdvertiser, SalesBrand, SalesAgency, SalesGeo)

from app.sales.deal_label import deal_label
from app.sales.row_context import merge_inventory
from app.sales import mp_registry

router = APIRouter()
# Ставка НДС — у ВЕРСИИ ПЛАНА, а не константой (правило владельца 23.09.2026: фиксируется на
# дату расчёта; до 2026 было 20 %, с 2026 — 22 %, пересчёт посчитанного недопустим).
# Правила ставки — в `app/vat.py`; здесь только запас для рендера без плана.
DEFAULT_VAT_PCT = vat_rules.DEFAULT_PCT


def _current_vat_pct(db) -> float:
    """Ставка для НОВОГО расчёта: из карточки нашего юрлица («НДС приход»)."""
    return vat_rules.current(db)


def _vat_frac(full) -> float:
    """Ставка плана долей (0.22) — из собранного плана (`_plan_full`) или словаря с ней."""
    rate = (full or {}).get("vat_rate")
    return (float(rate) if rate is not None else DEFAULT_VAT_PCT) / 100.0


# Подпись колонки НДС в шаблоне и запасной книге. Шаблон несёт «НДС 22%» текстом, и план
# 2025 года уходил клиенту с суммой по 20 % под заголовком 22 % (ревью 23.09.2026).
TEMPLATE_VAT_LABEL = "НДС 22%"


def vat_label(full) -> str:
    return f"НДС {round(_vat_frac(full) * 100, 2):g}%"
KEEP_VERSIONS = 3
MP_EDIT = require_permission("media_plans_editor", "edit")   # создание/правка МП
MP_REG_VIEW = require_permission("media_plans", "view")       # реестр + выгрузка
MP_REG_EDIT = require_permission("media_plans", "edit")       # удаление из реестра
MP_REG_DELETE = require_permission("media_plans", "delete")   # удаление плана целиком
MP_ED_VIEW = require_permission("media_plans_editor", "view")  # открыть в конструкторе


def _mp_own_only(db: Session, user: User, section: str) -> bool:
    """True → роль видит только свои МП (deals_scope='own'). Admin/all → False."""
    if user.role.key == "admin":
        return False
    row = db.query(RolePermission).filter(RolePermission.role_id == user.role_id,
                                          RolePermission.section == section).first()
    return bool(row) and (row.deals_scope or "all") == "own"


def _plan_owned(p, user) -> bool:
    """«Свой» МП: пользователь его создал либо назначен ответственным (продавец/аккаунт/
    трафик). Ответственные хранят id пользователя (см. роль-based модель)."""
    uid = user.id
    return (p.created_by == uid or p.sales_rep_id == uid
            or p.account_manager_id == uid or p.traffic_manager_id == uid)


def _guard_owned(db, plan, user, section):
    """403, если роль 'own' и МП не принадлежит пользователю."""
    if _mp_own_only(db, user, section) and not _plan_owned(plan, user):
        raise HTTPException(status_code=403, detail="Доступ только к своим медиапланам")


class MpRowIn(BaseModel):
    position: Optional[str] = None
    format: Optional[str] = None
    model: Optional[str] = None
    inventory: Optional[str] = None   # 'web' / 'app' / 'cross'
    volume: Optional[float] = 0
    unit_price: Optional[float] = 0
    discount: Optional[float] = 0
    forecast: Optional[dict] = None


class MpExtraIn(BaseModel):
    name: Optional[str] = None
    period: Optional[str] = None
    mode: Optional[str] = None
    price: Optional[float] = 0
    total: Optional[float] = 0


class MpIn(BaseModel):
    group_id: Optional[int] = None      # если задан — правим этот МП (версию решает сервер)
    title: Optional[str] = None
    advertiser_id: Optional[int] = None
    brand_id: Optional[int] = None
    agency_id: Optional[int] = None
    payer_counterparty_id: Optional[int] = None
    period: Optional[str] = None
    geo_id: Optional[int] = None
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    targeting: Optional[dict] = None
    goals: Optional[dict] = None
    sales_rep_id: Optional[int] = None
    account_manager_id: Optional[int] = None
    traffic_manager_id: Optional[int] = None
    deal_id: Optional[int] = None
    rows: List[MpRowIn] = []
    extras: List[MpExtraIn] = []
    # Отметки конструктора: «проверено» по блокам (размещения + прогноз) и
    # необязательный комментарий о причинах изменений. Оба — только для журнала: в самой
    # версии МП не хранятся, проставляются заново при каждом сохранении (это чек-лист
    # перед сохранением, а не свойство плана). «Проверено» — единственный гейт плана:
    # своего состояния у него нет, состояние плана = стадия его сделки.
    verified: Optional[bool] = None
    change_note: Optional[str] = None


# Арифметика строки живёт в app/sales/mp_row.py — её едят ещё приложение к договору и
# сборка РК, а три копии одной формулы в этом проекте уже расходились.
def _is_cpm(model) -> bool:
    return mp_row.is_cpm(model)


def _row_net(r):
    if not (r.position and r.volume and r.unit_price):
        return 0
    return mp_row.row_net(getattr(r, "model", None), r.volume, r.unit_price, r.discount)


def _fc_metrics(row, net, vat=DEFAULT_VAT_PCT / 100.0):
    """Прогнозные показатели строки — та же формула, что в конструкторе/PDF (чтобы Excel бился).
    Вход в forecast: imp (показы), freq, ctr(%), cr(%), price, sov(%). Остальное —
    производное от net и показов.

    `imp` добавлен 08.09.2026: до этого показы брались из `volume`, и у Фикса/Пакета, где
    в объёме лежат штуки закупки, вся таблица прогноза превращалась в бессмыслицу
    (Polza: 1 показ, охват 0,25, CPM 80 000 000 ₽)."""
    f = row.get("forecast") or {}
    pn = mp_row.num          # понимает десятичную запятую, см. mp_row.num
    freq = pn(f.get("freq"))
    ctr_pct, cr_pct, sov_pct = pn(f.get("ctr")), pn(f.get("cr")), pn(f.get("sov"))
    price = pn(f.get("price"))
    # Показы — ручной ввод аккаунта; объём годится за них только у CPM. См. mp_row.
    imp = mp_row.row_imp(row.get("model"), row.get("volume"), f)
    reach = imp / freq if freq > 0 else 0
    # Клики — общей арифметикой: у CPC они куплены и лежат в объёме, а не выводятся
    # из показов (mp_row.row_clicks).
    clicks = mp_row.row_clicks(row.get("model"), row.get("volume"), f)
    checks = clicks * cr_pct / 100
    revenue = checks * price
    gross = mp_row.rub(net * (1 + vat))
    return {
        "freq": freq or None, "reach": reach or None, "imp": imp or None,
        "ctr": ctr_pct or None, "clicks": clicks or None,
        "cpm": (net / imp * 1000) if imp > 0 else None,
        "cpc": (net / clicks) if clicks > 0 else None,
        "cpu": (net / reach) if reach > 0 else None,
        "cr": cr_pct or None, "checks": checks or None,
        "cpo": (net / checks) if checks > 0 else None,
        "price": price or None, "revenue": revenue or None,
        "roi": ((revenue - gross) / gross) if gross > 0 and revenue else None,
        "sov": sov_pct or None,
    }


def _xlsx_safe(v):
    """Защита от formula/CSV-injection: значения, начинающиеся с = + - @, Excel исполняет
    как формулу/DDE. Экранируем ведущей кавычкой (для внешнего клиента, открывающего файл)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return "'" + v
    return v


def _amounts(rows, extras, vat_pct: float):
    place = sum(_row_net(r) for r in rows)
    extra = sum((e.total or 0) for e in extras)
    net = place + extra
    return mp_row.rub(net), mp_row.rub(net * (1 + vat_pct / 100.0))


def _apply_fields(p, data: MpIn, db):
    """Поля шапки из формы. `deal_id` СЮДА НЕ ВХОДИТ намеренно.

    Привязка к сделке — свойство ГРУППЫ версий, а не отдельной версии: `link-deal`
    пишет её сразу во все версии, и новая версия наследует её у предыдущей. Пока
    `deal_id` копировался отсюда, сохранение без этого поля в payload молча отвязывало
    план от сделки — а с 30.08.2026 на этой связи держится всё состояние плана.
    Фронт поле шлёт, но «фронт не забывает» — не гарантия, а надежда."""
    for f in ("title", "advertiser_id", "brand_id", "agency_id", "payer_counterparty_id",
              "period", "geo_id", "date_from", "date_to", "targeting", "goals",
              "sales_rep_id", "account_manager_id", "traffic_manager_id"):
        setattr(p, f, getattr(data, f))
    # Ставка НДС фиксируется ОДИН РАЗ — при первом расчёте версии, текущей ставкой нашего
    # юрлица. Пересохранение считает по ставке, что уже записана в версии: план, посчитанный
    # по 20 %, не переезжает на 22 % от того, что его открыли и сохранили (23.09.2026).
    if p.vat_rate is None:
        p.vat_rate = _current_vat_pct(db)
    net, gross = _amounts(data.rows, data.extras, float(p.vat_rate))
    p.amount_net, p.amount_gross = net, gross


def _write_children(db, plan_id, data: MpIn):
    db.query(SalesMediaPlanRow).filter(SalesMediaPlanRow.plan_id == plan_id).delete()
    db.query(SalesMediaPlanExtra).filter(SalesMediaPlanExtra.plan_id == plan_id).delete()
    for i, r in enumerate(data.rows):
        db.add(SalesMediaPlanRow(plan_id=plan_id, sort_order=i, position=r.position, format=r.format,
                                 model=r.model, inventory=r.inventory, volume=r.volume, unit_price=r.unit_price,
                                 discount=r.discount, forecast=r.forecast or {}))
    for i, e in enumerate(data.extras):
        db.add(SalesMediaPlanExtra(plan_id=plan_id, sort_order=i, name=e.name, period=e.period,
                                   mode=e.mode, price=e.price, total=e.total))


def _enforce_cap(db, group_id):
    versions = (db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == group_id)
                .order_by(SalesMediaPlan.version.desc()).all())
    for old in versions[KEEP_VERSIONS:]:
        db.delete(old)   # каскад удалит строки/доп. услуги


# Сигнатура содержимого МП (шапка + строки + доп.услуги) — для change-detection: новую
# версию создаём только если контент реально изменился. Числа приводим к float (иначе
# int/float-шум из ORM даёт ложное «изменение»); даты — к YYYY-MM-DD.
_SIG_HEAD = ("title", "advertiser_id", "brand_id", "agency_id", "payer_counterparty_id",
             "period", "geo_id", "sales_rep_id", "account_manager_id", "traffic_manager_id")


def _norm(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return round(float(v), 6)
    if isinstance(v, dict):
        return {str(k): _norm(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def _dstr(x):
    if not x:
        return None
    return x.isoformat()[:10] if hasattr(x, "isoformat") else str(x)[:10]


def _content_sig(fields, rows, extras, with_dates: bool = True):
    head = {k: getattr(fields, k, None) for k in _SIG_HEAD}
    # Без дат — чтобы сравнить «изменилось ли что-то, КРОМЕ дат запуска»: на плане,
    # зафиксированном на «Сборке», открыты только они (`app/sales/plan_lock.py`).
    if with_dates:
        head["date_from"] = _dstr(getattr(fields, "date_from", None))
        head["date_to"] = _dstr(getattr(fields, "date_to", None))
    head["targeting"] = getattr(fields, "targeting", None) or {}
    head["goals"] = getattr(fields, "goals", None) or {}
    rowd = [{"position": getattr(r, "position", None), "format": getattr(r, "format", None),
             "model": getattr(r, "model", None), "inventory": getattr(r, "inventory", None),
             "volume": getattr(r, "volume", None), "unit_price": getattr(r, "unit_price", None),
             "discount": getattr(r, "discount", None), "forecast": getattr(r, "forecast", None) or {}} for r in rows]
    exd = [{"name": getattr(e, "name", None), "period": getattr(e, "period", None), "mode": getattr(e, "mode", None),
            "price": getattr(e, "price", None), "total": getattr(e, "total", None)} for e in extras]
    return json.dumps(_norm({"h": head, "r": rowd, "e": exd}), sort_keys=True, ensure_ascii=False)


def _plan_content_sig(db, plan, with_dates: bool = True):
    rows = db.query(SalesMediaPlanRow).filter(SalesMediaPlanRow.plan_id == plan.id).order_by(SalesMediaPlanRow.sort_order).all()
    extras = db.query(SalesMediaPlanExtra).filter(SalesMediaPlanExtra.plan_id == plan.id).order_by(SalesMediaPlanExtra.sort_order).all()
    return _content_sig(plan, rows, extras, with_dates)


def _deal_for_plan(db, deal_id, user):
    """Сделка, в которую медиаплан собирается писать: существует и видна пользователю.

    Область видимости сделок до 23.09.2026 проверялась только в файловых ручках брифа.
    Привязка переписывала ЧУЖОЙ сделке название, сумму и стадию, новый план с `deal_id`
    не проверял даже существование сделки, бриф чужой сделки читался и уходил в Битрикс
    (аудит 23.09.2026, 1.M1). Правило то же, что в реестре сделок.
    """
    from app.routers.sales_dashboard import _assert_deal_in_scope
    from app.sales.models import SalesDeal
    deal = db.query(SalesDeal).filter(SalesDeal.id == deal_id).first()
    if not deal:
        raise HTTPException(status_code=404, detail="Сделка не найдена")
    _assert_deal_in_scope(db, user, deal)
    return deal


def _lock_guard(db, deal_id, user, what: str) -> bool:
    """Фиксация плана на «Сборке» (решение владельца 23.09.2026, `app/sales/plan_lock.py`).

    Сделка ещё до «Сборки» → False, пишем как обычно. Сделка на «Сборке» и дальше:
    мастеру → True (вызывающий пишет это в журнал отдельным действием, «в обход фиксации»
    должно быть видно потом), остальным → 409 с объяснением, что осталось открытым.
    """
    from app.sales import plan_lock
    if not plan_lock.deal_locks_plan(db, deal_id):
        return False
    if plan_lock.may_edit_locked(user):
        return True
    raise HTTPException(
        status_code=409,
        detail=(f"{what}: медиаплан зафиксирован — сделка на стадии сборки или дальше. "
                "Меняются только даты запуска. Остальное может поправить администратор "
                "или мастер-аккаунт."))


def _log_locked_edit(db, user, plan_id, what: str):
    log_action(db, user, "media_plan_locked_edit", "media_plan", plan_id,
               f"{what} — правка зафиксированного плана мастером")


class LinkDealIn(BaseModel):
    deal_id: Optional[int] = None   # None → отвязать


@router.get("/deals-lookup")
def deals_lookup(q: str = "", sort: str = "id", direction: str = "desc",
                 page: int = 1, per_page: int = 50,
                 db: Session = Depends(get_db), current_user: User = Depends(MP_ED_VIEW)):
    """Табличный поиск сделок для привязки МП: поиск по всем полям, сортировка, статус
    «есть ли МП». Доступ по праву конструктора МП (без прав продаж). Объявлен ДО /{plan_id}.

    ОТДАЁМ НАШ КОД СДЕЛКИ, а не идентификатор Битрикса (владелец 08.09.2026). `code` —
    метка сделки в нашем контуре, она и стоит везде в интерфейсе и ссылках; битриксовый
    номер остаётся в ПОИСКЕ, потому что в переписке иногда называют именно его.

    СТАДИИ. Обычному аккаунту показываем сделки до «Брони» включительно: планы привязывают
    до реализации. МАСТЕР-АККАУНТУ — ВСЕ (владелец 08.09.2026): ему нужно править старые
    сделки, а они давно ушли дальше по цепочке, и фильтр прятал ровно то, ради чего он сюда
    заходит.

    СТРАНИЦЫ. Раньше запрос обрезался на 300 строках молча: список выглядел полным, а
    старые сделки в него просто не попадали. Теперь отдаём страницу и ОБЩЕЕ число —
    экран показывает «X из N», и видно, что дальше ещё есть."""
    from app.sales.models import (SalesDeal, SalesAdvertiser, SalesBrand, SalesAgency,
                                  SalesRep, SalesStage, SalesMediaPlan)
    from app.sales.catalog import Catalog
    from sqlalchemy import or_
    from sqlalchemy.orm import aliased

    cat = Catalog(db)
    # Мастер-аккаунт видит всю цепочку. Правило то же, что на карточке сделки: `is_master`
    # И рабочая группа `account`, а не один `is_master` — последний стоит и у «Мастер
    # Сейлз», а речь про зону аккаунтов. Админ проходит всегда.
    role = current_user.role
    is_master_account = (role.key == "admin"
                         or (bool(getattr(role, "is_master", False))
                             and (getattr(role, "staff_group", None) or "") == "account"))
    allowed_ids = None
    if not is_master_account:
        # стадии до «Бронь» включительно (по основной цепочке)
        bron = next((s for s in cat.stages if s.name.strip().lower() == "бронь"), None)
        if bron and bron.id in cat.flow:
            allowed_ids = set(cat.flow[:cat.flow.index(bron.id) + 1])

    adv = aliased(SalesAdvertiser); br = aliased(SalesBrand); ag = aliased(SalesAgency)
    rep = aliased(SalesRep); acc = aliased(SalesRep); st = aliased(SalesStage)
    qy = (db.query(SalesDeal, adv, br, ag, rep, acc, st)
          .outerjoin(adv, adv.id == SalesDeal.advertiser_id)
          .outerjoin(br, br.id == SalesDeal.brand_id)
          .outerjoin(ag, ag.id == SalesDeal.agency_id)
          .outerjoin(rep, rep.id == SalesDeal.sales_rep_id)
          .outerjoin(acc, acc.id == SalesDeal.account_manager_id)
          .outerjoin(st, st.id == SalesDeal.our_stage_id))
    if allowed_ids is not None:
        qy = qy.filter(or_(SalesDeal.our_stage_id.in_(allowed_ids), SalesDeal.our_stage_id.is_(None)))
    # Та же область «свои / все», что у самой привязки (`_deal_for_plan` →
    # `_assert_deal_in_scope`): список не предлагает сделку, которую потом нельзя привязать,
    # и не показывает чужие (аудит 01.10.2026, Н-8).
    from app.sales.scope import apply_own_scope, own_rep_ids_or_all
    qy = apply_own_scope(qy, own_rep_ids_or_all(db, current_user))

    qs = (q or "").strip()
    if qs:
        like = f"%{qs}%"
        qy = qy.filter(or_(
            SalesDeal.title.ilike(like), SalesDeal.bitrix_id.ilike(like),
            SalesDeal.code.ilike(like),
            adv.name.ilike(like), adv.short_name.ilike(like), br.name.ilike(like),
            ag.name.ilike(like), ag.short_name.ilike(like), rep.name.ilike(like), acc.name.ilike(like)))

    sortmap = {"id": SalesDeal.id, "code": SalesDeal.code,
               "bitrix_id": SalesDeal.bitrix_id, "title": SalesDeal.title,
               "advertiser": adv.name, "brand": br.name, "agency": ag.short_name,
               "sales_rep": rep.name, "account_manager": acc.name,
               "period": SalesDeal.period_from, "amount": SalesDeal.amount, "our_stage": st.sort_order}
    col = sortmap.get(sort, SalesDeal.id)
    # Общее число считаем ДО пагинации — иначе счётчик покажет размер страницы.
    total = qy.order_by(None).count()
    per_page = max(10, min(int(per_page or 50), 200))
    pages = max(1, -(-total // per_page))
    page = max(1, min(int(page or 1), pages))
    qy = qy.order_by(col.desc() if direction == "desc" else col.asc())
    # Вторичный ключ: без него строки с равным значением сортировки (пустой бренд,
    # одинаковый период) перетасовываются между страницами и одна и та же сделка
    # видна дважды либо не видна вовсе.
    rows = qy.order_by(SalesDeal.id.desc()).offset((page - 1) * per_page).limit(per_page).all()

    deal_ids = [r[0].id for r in rows]
    mp_deals = set()
    if deal_ids:
        for (did,) in (db.query(SalesMediaPlan.deal_id)
                       .filter(SalesMediaPlan.deal_id.in_(deal_ids)).distinct()):
            mp_deals.add(did)

    items = [{
        "id": d.id, "code": d.code, "bitrix_id": d.bitrix_id, "title": d.title,
        "advertiser": (adv_r.short_name or adv_r.name) if adv_r else None,
        "brand": br_r.name if br_r else None,
        "agency": (ag_r.short_name or ag_r.name) if ag_r else None,
        "sales_rep": rep_r.name if rep_r else None,
        "account_manager": acc_r.name if acc_r else None,
        "period": periods.month_key(d.period_from),
        "amount": d.amount,
        "our_stage": st_r.name if st_r else None,
        "has_mp": d.id in mp_deals,
    } for d, adv_r, br_r, ag_r, rep_r, acc_r, st_r in rows]
    # Экран говорит, ПОЧЕМУ список такой: без этого «вижу все» и «вижу до брони»
    # неотличимы, и человек не понимает, полон ли перед ним список.
    return {"items": items, "all_stages": is_master_account,
            "total": total, "page": page, "pages": pages, "per_page": per_page}


@router.post("/{plan_id}/link-deal")
def link_deal(plan_id: int, data: LinkDealIn, db: Session = Depends(get_db),
              current_user: User = Depends(MP_EDIT)):
    """Привязать/отвязать сделку. Пишем во ВСЕ версии группы — связь переживает
    версионирование (новые версии при «на согласование» наследуют её)."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    # Та же сделка — менять нечего. До ревью 23.09.2026 повтор привязки к зафиксированной
    # сделке получал 409 «зафиксирован», хотя ничего не менялось.
    if data.deal_id is not None and data.deal_id == p.deal_id:
        return {"message": "Сделка уже привязана", "deal_id": p.deal_id, "unchanged": True}
    if data.deal_id is not None:
        _deal_for_plan(db, data.deal_id, current_user)
    # Отвязка тоже меняет сделку — оставляет её без плана: область видимости проверяется и
    # у СТАРОЙ сделки (если она ещё существует — план удалённой отвязать можно всегда).
    from app.sales.models import SalesDeal
    if p.deal_id is not None and db.query(SalesDeal.id).filter(SalesDeal.id == p.deal_id).first():
        _deal_for_plan(db, p.deal_id, current_user)
    # И привязка, и отвязка меняют план зафиксированной сделки: привязка перевозит в неё
    # сумму ДРУГОГО плана, отвязка оставляет сборку без плана.
    for d_id in {p.deal_id, data.deal_id} - {None}:
        if _lock_guard(db, d_id, current_user, "Привязка медиаплана"):
            _log_locked_edit(db, current_user, p.id, f"привязка к сделке {data.deal_id}")
    old_deal = p.deal_id
    for pl in db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == p.group_id).all():
        pl.deal_id = data.deal_id
    # Привязали — сделка сразу берёт шапку и суммы плана. Это главный путь для СТАРЫХ
    # сделок (владелец 08.09.2026): им собирают корректный план и привязывают, а не
    # правят сделку руками. Отвязка (deal_id=None) ничего не переносит и ничего не чистит.
    if data.deal_id is not None:
        _sync_deal_from_plan(db, p, current_user)
        # Прикрепление плана и ЕСТЬ переход на «МП Отправлено» (владелец 13.09.2026).
        _advance_deal_on_link(db, current_user, p)
    db.commit()
    log_action(db, current_user, "link_deal_media_plan", "media_plan", p.id, f"deal_id={data.deal_id}")
    from app.sales import mp_follow
    mp_follow.follow_plan_change(db, [old_deal, data.deal_id], current_user)   # и прежняя сделка, и новая (18.11.2026)
    return {"message": "Сделка привязана" if data.deal_id else "Привязка снята", "deal_id": data.deal_id}


class CreateDealIn(BaseModel):
    title: Optional[str] = None      # пусто → собираем по шаблону


@router.post("/{plan_id}/create-deal")
def create_deal_from_plan(plan_id: int, data: CreateDealIn, db: Session = Depends(get_db),
                          current_user: User = Depends(MP_EDIT)):
    """Сделка из медиаплана — ВТОРОЙ путь рождения сделки, наравне с конвейером годового
    плана, а не вместо него. Годовой план собирает сделки пачкой из плана-пакета; малые
    медиапланы аккаунт собирает руками, и сделка появляется уже из плана.

    Право — конструктора МП (`media_plans_editor:edit`), не реестра сделок: сделку тут
    рождает тот, кто построил план. Тот же расклад у конвейера — он создаёт сделки под
    правом `year_plan`.

    Название собирается ТЕМ ЖЕ шаблоном, что у конвейера — «Рекламодатель · Агентство ·
    Бренд · Услуга · Период»: сделка, рождённая из плана, не должна отличаться на вид от
    сделки, рождённой из годового плана. (Генератор ⟳ на карточке сделки собирает своё,
    через «|» и в другом порядке — это расхождение старше и живёт отдельно.)

    Сделка встаёт СРАЗУ на «МП Отправлено»: она рождается из готового плана, то есть
    связь план↔сделка существует с первой секунды, а «Подготовка МП» — это стадия
    сделки, у которой плана ещё нет (владелец 13.09.2026). До этой даты сделка вставала
    на первую стадию и ждала, пока её двинет сохранение плана с отметкой «Проверено» —
    то есть проходила стадию, смысла которой не имела."""
    from datetime import datetime as _dt
    import uuid as _uuid
    from app.routers.sales_dashboard import _period_bounds
    from app.sales.catalog import Catalog
    from app.sales.deal_code import assign_code
    from app.sales.models import SalesDeal, SalesRep

    # Замок строки ДО проверки «уже есть сделка» (аудит 13.11.2026): двойной клик давал две сделки на один план, а вторая
    # привязка навсегда отключала перенос сумм из плана в сделку.
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).with_for_update().first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    if p.deal_id:
        raise HTTPException(status_code=409, detail="У этого медиаплана уже есть сделка")

    bounds = _period_bounds(p.period or "")
    if not bounds:
        raise HTTPException(status_code=400, detail="У плана не заполнен период (ГГГГ-ММ)")
    if not (p.advertiser_id or p.agency_id):
        raise HTTPException(status_code=400, detail="Нужен рекламодатель или агентство")
    # Пустой план — это план БЕЗ СТРОК, а не план с нулевой суммой: строки со 100 %
    # скидкой дают ноль законно, и такая сделка создаётся — их потом собирают в
    # мастер-сделку (владелец 24.09.2026; аудит 23.09.2026, 3.L5).
    first_row = (db.query(SalesMediaPlanRow).filter(SalesMediaPlanRow.plan_id == p.id)
                 .order_by(SalesMediaPlanRow.sort_order).first())
    if first_row is None:
        raise HTTPException(status_code=400, detail="В плане нет ни одной строки размещения")

    n = _names(db)
    product = first_row.position
    title = (data.title or "").strip() or " · ".join([x for x in [
        n["adv"].get(p.advertiser_id), n["agency"].get(p.agency_id),
        n["brand"].get(p.brand_id), product, p.period] if x])

    def _rep(user_id):
        """Ответственные плана — id ПОЛЬЗОВАТЕЛЕЙ, у сделки — id SalesRep."""
        if not user_id:
            return None
        row = db.query(SalesRep.id).filter(SalesRep.user_id == user_id).first()
        return row[0] if row else None

    _cat = Catalog(db)
    # Стадия, где план обязателен («МП Отправлено»). Падаем на первую, только если
    # каталог её не знает вовсе — иначе сделка осталась бы без стадии.
    stage = _mp_sent_stage(_cat) or _cat.first()
    deal = SalesDeal(
        bitrix_id="local-" + _uuid.uuid4().hex, title=title, pipeline="", bitrix_stage="",
        amount=p.amount_net, amount_with_vat=p.amount_gross, currency="RUB",
        advertiser_id=p.advertiser_id, brand_id=p.brand_id, agency_id=p.agency_id,
        payer_counterparty_id=p.payer_counterparty_id, product=product,
        # Услуга — ссылкой на справочник; `product` остаётся сырой подписью.
        service_id=_service_of_plan(db, p),
        sales_rep_id=_rep(p.sales_rep_id), account_manager_id=_rep(p.account_manager_id),
        our_stage_id=stage.id if stage else None,
        # Даты РК из плана, если он их знает: месяц периода — грубее, а по period_from
        # считается вся срочность очереди.
        period_from=p.date_from or bounds[0], period_to=p.date_to or bounds[1],
        date_create=_dt.utcnow())
    assign_code(db, deal)
    db.add(deal)
    db.flush()

    # Привязка — свойство ГРУППЫ версий (как в link-deal): иначе связь не пережила бы
    # рождение следующей версии.
    for pl in db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == p.group_id).all():
        pl.deal_id = deal.id
    # Первая постановка стадии (`from_stage_id` NULL) — сделка рождается сразу на
    # «МП Отправлено», и без этой строки «сколько она тут стоит» считать не от чего:
    # правило срочности по такой сделке просто не сработало бы.
    if stage:
        from app.sales.models import SalesDealStageHistory
        db.add(SalesDealStageHistory(deal_id=deal.id, from_stage_id=None,
                                     to_stage_id=stage.id, user_id=current_user.id,
                                     reason="сделка создана из медиаплана"))
    db.commit()
    log_action(db, current_user, "create_deal_from_media_plan", "sales_deal", deal.id,
               f"из МП #{p.id}: {title}")
    return {"deal_id": deal.id, "code": deal.code, "title": title,
            "stage": stage.name if stage else None}


class DealBriefIn(BaseModel):
    brief: Optional[str] = None


@router.get("/{plan_id}/deal-brief")
def mp_get_deal_brief(plan_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(MP_ED_VIEW)):
    """Бриф связанной сделки для конструктора МП (по праву МП, без прав продаж).
    Только из нашей БД: подгрузки из Битрикса нет с 03.10.2026 — Битрикс больше не источник."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    from app.sales.models import SalesDeal
    deal = db.query(SalesDeal).filter(SalesDeal.id == p.deal_id).first() if p.deal_id else None
    if not deal:
        return {"has_deal": False, "deal_id": None, "brief": "", "synced_at": None}
    # Бриф — содержание сделки: чужую не читаем.
    _deal_for_plan(db, deal.id, current_user)
    return {"has_deal": True, "deal_id": deal.id, "brief": deal.brief or "",
            "synced_at": deal.brief_synced_at.isoformat() if deal.brief_synced_at else None}


@router.put("/{plan_id}/deal-brief")
def mp_save_deal_brief(plan_id: int, data: DealBriefIn, db: Session = Depends(get_db),
                       current_user: User = Depends(MP_EDIT)):
    """Сохранение брифа связанной сделки — в нашу БД (в Битрикс не пишем с 03.10.2026)."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    if not p.deal_id:
        raise HTTPException(status_code=400, detail="Медиаплан не привязан к сделке")
    from datetime import datetime as _dt
    deal = _deal_for_plan(db, p.deal_id, current_user)
    text_val = data.brief or ""
    deal.brief = text_val
    deal.brief_synced_at = _dt.utcnow()
    db.commit()
    log_action(db, current_user, "save_deal_brief_mp", "media_plan", p.id, f"бриф {len(text_val)} симв.")
    return {"brief": deal.brief}


def _plan_deal_for_brief(db, plan_id: int, current_user):
    """Сделка медиаплана — для работы с файлами брифа из конструктора.

    Отдельные ручки, а не те же, что в реестре сделок: конструктор живёт на праве
    медиапланов, и требовать от аккаунта ещё и право реестра значило бы выдавать
    доступ ко всем сделкам ради одного вложения. Хранение при этом ОБЩЕЕ — вызываем
    те же функции, что и реестр, а не вторую копию правил.
    """
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    if not p.deal_id:
        raise HTTPException(status_code=400, detail="Медиаплан не привязан к сделке")
    from app.sales.models import SalesDeal
    from app.routers.sales_dashboard import _assert_deal_in_scope
    deal = db.query(SalesDeal).filter(SalesDeal.id == p.deal_id).first()
    if not deal:
        raise HTTPException(status_code=404, detail="Сделка не найдена")
    # Область видимости СДЕЛКИ — отдельно от владения ПЛАНОМ. `_guard_owned` выше
    # спрашивает «твой ли это медиаплан», и при `deals_scope='all'` (умолчание) не
    # спрашивает ничего; сама сделка при этом может быть вне зоны видимости человека.
    # Без этой строки право конструктора МП открывало бы файлы брифа любой сделки,
    # у которой есть план, в обход права реестра (прогон 21.09.2026).
    #
    # Сегодня не стреляет: у всех четырёх ролей с `media_plans_editor` область реестра
    # 'all' (замер 21.09.2026), то есть эти сделки им и так видны. Но это свойство
    # ДАННЫХ — ровно та же асимметрия, из-за которой написан `_own_rep_ids_or_all`.
    _assert_deal_in_scope(db, current_user, deal)
    return deal


@router.get("/{plan_id}/deal-brief/files")
def mp_list_brief_files(plan_id: int, db: Session = Depends(get_db),
                        current_user: User = Depends(MP_ED_VIEW)):
    from app.routers.sales_dashboard import brief_files_of
    deal = _plan_deal_for_brief(db, plan_id, current_user)
    return {"items": brief_files_of(db, deal.id)}


@router.post("/{plan_id}/deal-brief/files")
async def mp_upload_brief_file(plan_id: int, file: UploadFile = File(...),
                               db: Session = Depends(get_db),
                               current_user: User = Depends(MP_EDIT)):
    from app.routers.sales_dashboard import store_brief_file
    deal = _plan_deal_for_brief(db, plan_id, current_user)
    return await store_brief_file(db, deal, file, current_user)


@router.get("/{plan_id}/deal-brief/files/{file_id}")
def mp_download_brief_file(plan_id: int, file_id: int, db: Session = Depends(get_db),
                           current_user: User = Depends(MP_ED_VIEW)):
    from app.routers.sales_dashboard import brief_file_response
    deal = _plan_deal_for_brief(db, plan_id, current_user)
    return brief_file_response(db, deal.id, file_id)


@router.delete("/{plan_id}/deal-brief/files/{file_id}")
def mp_delete_brief_file(plan_id: int, file_id: int, db: Session = Depends(get_db),
                         current_user: User = Depends(MP_EDIT)):
    from app.routers.sales_dashboard import delete_brief_file
    deal = _plan_deal_for_brief(db, plan_id, current_user)
    return delete_brief_file(db, deal, file_id, current_user)


def _prefill_rows(db, deal):
    """Строка размещения для нового МП из сделки — собирается так же, как в конвейере
    годового плана (_build_mp): услуга ищется в справочнике по названию, дальше её
    тариф решает всё. Объём = сумма ÷ цену × (CPM → 1000), чтобы бюджет строки сошёлся
    с суммой сделки копейка в копейку.

    Услуги нет в справочнике (свободный текст в сделке) → отдаём Fix-строку
    «объём 1 × сумма»: бюджет всё равно верный, а объём проставят руками."""
    from app.sales.models import SalesService
    name = (deal.product or "").strip()
    amt = float(deal.amount or 0)
    if not name:
        return []
    svc = (db.query(SalesService)
           .filter(func.lower(SalesService.name) == name.lower()).first())
    if not svc:
        return [{"position": name, "format": None, "model": "Fix", "inventory": None,
                 "volume": 1, "unit_price": amt, "discount": 0, "forecast": {}}]
    # inventory строго по прайсу услуги: раздельный → web (дефолт), иначе кросс-девайс
    if svc.separate_price:
        inv, price = "web", svc.unit_price_web
    else:
        inv, price = "cross", svc.unit_price
    volume = (amt / price * (1000 if _is_cpm(svc.calc_form) else 1)) if price and price > 0 else 1
    return [{
        "position": svc.name, "format": svc.placement_type, "model": svc.calc_form,
        "inventory": inv, "volume": volume, "unit_price": price or amt,
        "discount": 0, "forecast": {},
    }]


@router.get("/deal-prefill/{deal_id}")
def mp_deal_prefill(deal_id: int, db: Session = Depends(get_db),
                    current_user: User = Depends(MP_ED_VIEW)):
    """Данные сделки для префилла нового МП (создание МП из карточки сделки): реквизиты
    брифа + free-text бриф. Доступ по праву конструктора МП."""
    from app.sales.models import SalesDeal
    from app.routers.sales_dashboard import _assert_deal_in_scope
    from app.sales.models import SalesRep
    deal = db.query(SalesDeal).filter(SalesDeal.id == deal_id).first()
    if not deal:
        raise HTTPException(status_code=404, detail="Сделка не найдена")
    # Область видимости сделок — та же, что в реестре: право конструктора МП открывает
    # конструктор, а не чужие сделки. Здесь читается бриф, то есть содержание сделки.
    _assert_deal_in_scope(db, current_user, deal)
    # Ответственные МП = id ПОЛЬЗОВАТЕЛЕЙ; у сделки — id SalesRep (Битрикс) → user_id
    def _rep_user(rid):
        if not rid:
            return None
        r = db.query(SalesRep.user_id).filter(SalesRep.id == rid).first()
        return r[0] if r else None
    return {
        "deal_id": deal.id, "title": deal.title,
        "advertiser_id": deal.advertiser_id, "brand_id": deal.brand_id,
        "agency_id": deal.agency_id, "payer_counterparty_id": deal.payer_counterparty_id,
        "period": periods.month_key(deal.period_from),
        "product": deal.product,   # услуга сделки → первая строка МП
        "amount": deal.amount,     # сумма сделки (без НДС) → сумма первой строки МП
        "rows": _prefill_rows(db, deal),   # готовая строка размещения (как в конвейере)
        "sales_rep_id": _rep_user(deal.sales_rep_id),         # user id (для owners МП)
        "account_manager_id": _rep_user(deal.account_manager_id),
        "brief": deal.brief or "",
    }


def _mp_sent_stage(cat):
    """Стадия, на которую встаёт сделка с готовым планом: ПЕРВАЯ в цепочке, где план
    обязателен (`requires_media_plan`). Сегодня это «МП Отправлено».

    Признак — не порядок и не имя. «Следующая за первой» сломалась бы от любой вставки
    в лестницу, а имя правится на экране настроек.

    Признак выбран не по порядку и не по имени: требование плана и ЕСТЬ та граница,
    которую проверенный план открывает. Вернут промежуточную стадию — сделка встанет
    туда же, где без плана нельзя, а не на первую попавшуюся."""
    for sid in cat.flow:
        if cat.by_id[sid].requires_media_plan:
            return cat.by_id[sid]
    return None


def _notify_mp_ready(db, actor, p, deal, stage):
    """Сейлзу — что план посчитан и сделка встала на его стадию.

    Событие на ПЕРЕХОД, а не на сохранение: пересохранение уже проверенного плана
    сделку не двигает и второго уведомления не порождает. Сам себе актор не пишет
    (см. emit) — аккаунт, совмещающий роль сейлза, письма о своей же работе не получит."""
    money = ""
    if p.amount_net:
        money = " · " + f"{p.amount_net:,.0f}".replace(",", " ") + " ₽ без НДС"
    emit(db, "mp_ready",
         title=f"МП посчитан: {p.title or ('#' + str(p.id))}",
         body=f"Сделка {deal_label(deal)}{money} · стадия «{stage.name}»",
         link=f"/accounts/mp/{p.id}", entity_type="media_plan", entity_id=p.id,
         actor=actor, ctx={"deal": deal, "media_plan": p})


def _advance_deal_on_link(db, current_user, p):
    """Появилась связь план↔сделка — сделка уходит на стадию, где план обязателен.

    Владелец 13.09.2026: «Подготовка МП» — это сделка, которую завёл сейлз и плана у
    неё пока нет. Как только аккаунт план прикрепил (или сам создал сделку из плана),
    она на «МП Отправлено». Промежуточных стадий между ними нет.

    Границу держит САМ ФАКТ СВЯЗИ, а не отметка в конструкторе. До 13.09.2026 сделку
    двигало сохранение плана с флагом `verified`, оставшимся от снятой 17.08 стадии
    «МП согласование»: `verified` — это «обе таблицы отмечены, можно сохранять», и
    гейтом перехода он стал случайно. Из-за этого прикрепление плана к сделке стадию
    не двигало вовсе, а двигало следующее за ним сохранение.

    Связь возникает тремя путями — ручка `link-deal`, сохранение плана с готовым
    `deal_id`, рождение сделки из плана — и правило одно на все три, поэтому
    четвёртого пути с собственным поведением появиться не может.

    Двигаем только с первой стадии: сделку, ушедшую дальше, перепривязка плана не
    откатывает и вперёд не перепрыгивает.

    Переход не молчит: сейлзу уходит «МП посчитан» — отправляет клиенту он."""
    if not p.deal_id:
        return
    # Связь должна быть В БАЗЕ до проверки требований: «МП привязан» читает её запросом (14.10.2026 требование стало общим для
    # всех услуг, и без записи связь, выставленная в этом же запросе, проверке не видна — сделка не двигалась).
    db.flush()
    from app.sales.models import SalesDeal
    from app.sales.catalog import Catalog
    deal = db.query(SalesDeal).filter(SalesDeal.id == p.deal_id).first()
    if not deal:
        return
    cat = Catalog(db)
    first = cat.first()
    if not first or deal.our_stage_id != first.id:
        return
    nxt = _mp_sent_stage(cat)
    # Только вперёд: если план обязателен уже на первой стадии, двигать некуда.
    if not nxt or not cat.is_before(first.id, nxt.id):
        return
    # Перевод — через общую точку (`app/sales/stage_move.py`): она проверит требования
    # цели, отразит привязку в Битрикс и запишет историю. Требование «план привязан» тут
    # выполнено по построению — мы только что его привязали, — но звать точку всё равно
    # обязаны: иначе это ещё один путь, который завтра разойдётся с остальными.
    from app.sales import stage_move
    plan = stage_move.plan_move(db, deal, nxt, cat)
    if not stage_move.may_move(plan):
        return
    stage_move.apply_move(db, deal, nxt, current_user, catalog=cat,
                          reason="медиаплан прикреплён к сделке")
    db.flush()
    log_action(db, current_user, "move_deal", "sales_deal", deal.id,
               f"{first.name} → {nxt.name} (медиаплан прикреплён к сделке)")
    _notify_mp_ready(db, current_user, p, deal, nxt)


def _mark_verified(p, data, user) -> None:
    """Виза (владелец 15.10.2026): сохранение из конструктора с обеими отметками «проверено» визирует план. Планы, созданные
    системой (годовой план, продление), визы не получают — пока аккаунт их не откроет и не проверит."""
    if getattr(data, "verified", None):
        p.verified_at = datetime.utcnow()
        p.verified_by = getattr(user, "id", None)


def _log_change_note(db, current_user, p, data):
    """Журнал конструктора: комментарий к изменениям плана.

    Записи «МП проверен» здесь больше нет (13.09.2026). Флаг `verified` приходит
    ИСТИННЫМ на каждом сохранении — конструктор просто не даёт сохранить, пока обе
    таблицы не отмечены, — поэтому строка журнала не отличала одно сохранение от
    другого и читалась как виза, которой в процессе нет. Стадию она двигала по той же
    инерции; теперь это делает прикрепление плана (`_advance_deal_on_link`)."""
    note = (getattr(data, "change_note", None) or "").strip()
    if note:
        log_action(db, current_user, "media_plan_change_note", "media_plan", p.id,
                   f"причина изменений: {note[:500]}")


def _plan_is_sealed(db, plan) -> bool:
    """Версия зафиксирована — правки в неё больше не ложатся, нужна новая.

    Признак один и он же виден человеку: сделка плана ушла с первой стадии, то есть
    план уже отдан клиенту («МП Отправлено»). До этого момента аккаунт собирает план и
    правит его на месте; после — предыдущая редакция это то, что клиент видел, и
    затирать её нельзя.

    Раньше границу ставила кнопка «На согласование» и статус `review`: клиент выбирал,
    когда версия становится неизменной. Кнопкой не пользовались ни разу (все планы в
    базе — `draft`), а состояние плана при этом жило параллельно стадии сделки и с ней
    расходилось. Здесь источник один — стадия."""
    if not plan or not plan.deal_id:
        return False
    from app.sales.models import SalesDeal
    from app.sales.catalog import Catalog
    deal = db.query(SalesDeal).filter(SalesDeal.id == plan.deal_id).first()
    if not deal or not deal.our_stage_id:
        return False
    first = Catalog(db).first()
    return bool(first and deal.our_stage_id != first.id)


# Поля сделки, которые ведёт медиаплан: слева атрибут плана, справа — сделки.
# Ответственные идут отдельно (_PLAN_REPS): у плана это id ПОЛЬЗОВАТЕЛЕЙ, у сделки —
# id из справочника sales_reps, и путать их нельзя.
_PLAN_TO_DEAL = (("advertiser_id", "advertiser_id"), ("brand_id", "brand_id"),
                 ("agency_id", "agency_id"),
                 ("payer_counterparty_id", "payer_counterparty_id"))
_PLAN_REPS = (("sales_rep_id", "sales_rep_id"),
              ("account_manager_id", "account_manager_id"),
              ("traffic_manager_id", "traffic_manager_id"))
# Поля, которые трогала кнопка «⟳ Обновить из Битрикса» (модуль синка сделки,
# setf). Только их и нужно закрывать строкой override: остальные она и так не трогает,
# а лишняя строка попала бы в очередь заливки НАШИХ правок обратно в Битрикс.
# 03.10.2026 кнопка, её модуль и заливка в Битрикс удалены (Битрикс больше не источник);
# строки override остались отметкой «правлено вручную» в реестре (manual_fields).
_SYNC_TOUCHES = {"advertiser_id", "brand_id", "sales_rep_id", "account_manager_id",
                 "amount", "amount_with_vat", "period_from"}


def _service_of_plan(db: Session, plan):
    """Услуга плана = справочная услуга ПЕРВОЙ строки размещения.

    Строка хранит имя (`position`), а не ссылку, — так устроен конструктор МП, — поэтому
    сопоставление здесь по имени и только здесь: дальше по системе ездит уже id. Имени
    нет в справочнике → None, и это честнее выдумывания: у сделки просто не будет услуги,
    и к ней применятся общие требования.
    """
    from app.sales.models import SalesService
    row = (db.query(SalesMediaPlanRow.position)
           .filter(SalesMediaPlanRow.plan_id == plan.id)
           .order_by(SalesMediaPlanRow.sort_order).first())
    name = (row[0] or "").strip() if row else ""
    if not name:
        return None
    svc = db.query(SalesService.id).filter(SalesService.name == name).first()
    return svc[0] if svc else None


def _sync_deal_from_plan(db: Session, plan, current_user) -> None:
    """Шапка и суммы медиаплана → сделка.

    Владелец 08.09.2026: Битрикс больше НЕ источник, источник — наша система, и сделка
    обязана повторять то, что стоит в плане. До этого из плана в сделку ехало ровно одно
    поле — имя (03.09.2026), а рекламодатель, агентство, бренд, плательщик, период и
    сумма не ехали никогда. Замер на проде: из 39 пар план↔сделка сумма расходилась во
    ВСЕХ 39, бренд в 9, рекламодатель в 3, агентство в 1.

    Что переносим и по каким правилам:

    · **справочные поля** (рекламодатель, бренд, агентство, плательщик) — когда в плане
      значение ЕСТЬ. Пустое поле плана сделку не чистит: «стёр в плане» и «убери из
      сделки» — разные намерения, а второе необратимо руками;
    · **период** — `date_from/date_to` плана, иначе границы месяца из `period`. Той же
      формулой, что и рождение сделки из плана (`create_deal_from_plan`), а не своей —
      два расчёта одного периода разъехались бы при первой правке;
    · **суммы** — `amount_net` → `amount` (без НДС), `amount_gross` → `amount_with_vat`.
      Слой денег в реестре и так предпочитал МП (`eff_net`), но сводка руководителя,
      выгрузка годового плана и конструктор ДС читают сырой `deal.amount` — там
      расхождение и было видно;
    · **ответственные** — только ЗАПОЛНЕНИЕ пустого поля сделки, без перезаписи. От
      `account_manager_id` зависит область видимости «свои»: молчаливая перезапись
      выдернула бы сделку из чужого списка, и человек решил бы, что она пропала.

    Каждое записанное поле помечается строкой `SalesDealFieldOverride` — она объявляет
    поле нашим, и ручная кнопка «⟳ Обновить из Битрикса» (осталась за владельцем) его
    больше не вернёт.

    Идемпотентна: совпало — не пишем и в журнал не сорим, поэтому зовётся на каждом
    сохранении плана.
    """
    from app.routers.sales_dashboard import _period_bounds, _upsert_override
    from app.sales.models import SalesDeal, SalesRep

    if not plan or not plan.deal_id:
        return
    # Та же защита, что была у имени: при ДВУХ группах планов на сделке кандидатов
    # столько же, и молча взять один значит переписать сделку тем планом, который
    # сохранили последним. Замер 03.09.2026: у всех сделок с планами группа одна.
    groups = {g for (g,) in db.query(SalesMediaPlan.group_id)
              .filter(SalesMediaPlan.deal_id == plan.deal_id).distinct().all()}
    if len(groups) != 1:
        return
    deal = db.query(SalesDeal).filter(SalesDeal.id == plan.deal_id).first()
    if deal is None:
        return

    changes = []          # человекочитаемо в журнал
    written = {}          # field -> value, для строк override

    def put(field, value, label):
        if value is None or getattr(deal, field) == value:
            return
        setattr(deal, field, value)
        written[field] = value
        changes.append(label)

    title = (plan.title or "").strip()
    if title:
        put("title", title, "название")

    for pf, df in _PLAN_TO_DEAL:
        put(df, getattr(plan, pf, None), df)

    bounds = _period_bounds(plan.period or "")
    old_period = (deal.period_from, deal.period_to)
    put("period_from", plan.date_from or (bounds[0] if bounds else None), "старт РК")
    put("period_to", plan.date_to or (bounds[1] if bounds else None), "конец РК")

    # `is not None`, а не «истинно» (15.09.2026): посчитанный в НОЛЬ план — это цена,
    # а не отсутствие цены. Услуга со стопроцентной скидкой даёт ноль, и сделка при
    # этом оставалась с суммой Битрикса (жалоба на MHNZUT: 372 000 при нулевом плане).
    # Та же поправка сделана в `app/sales/mp_amounts.py` — там ноль читался как
    # «плана нет».
    if plan.amount_net is not None:
        put("amount", float(plan.amount_net), "сумма без НДС")
        if plan.amount_gross is not None:
            put("amount_with_vat", float(plan.amount_gross), "сумма с НДС")

    # Услуга — ПЕРВАЯ строка плана (правило владельца 13.09.2026). Ехать она обязана
    # тем же переносом, что шапка и суммы: до этого услуга ставилась только в момент
    # рождения сделки и потом не догоняла план. Пустое поле сделку не чистит — общее
    # правило переноса: «стёр в плане» и «убери из сделки» это разные намерения.
    svc_id = _service_of_plan(db, plan)
    put("service_id", svc_id, "услуга")
    # Услуга текстом (`product`) — тоже: по ней реестр показывает услугу, её цвет и метку WEB/APP, трафик — дашборд (18.11.2026:
    # ссылка менялась, текст оставался прежним — на проде так было у 6 сделок)
    if svc_id:
        from app.sales.models import SalesService
        put("product", db.get(SalesService, svc_id).name, "услуга (название)")
    # Получатели сборки запуска — за периодом сделки (их период важнее живого в срочности трафика, 18.11.2026)
    from app.sales import mp_follow
    mp_follow.follow_period(db, deal.id, *old_period, deal.period_from, deal.period_to)

    for pf, df in _PLAN_REPS:
        if getattr(deal, df, None):
            continue                      # занято — не трогаем, см. про область видимости
        uid = getattr(plan, pf, None)
        if not uid:
            continue
        row = db.query(SalesRep.id).filter(SalesRep.user_id == uid).first()
        put(df, row[0] if row else None, df)

    if not changes:
        return
    for field, value in written.items():
        if field not in _SYNC_TOUCHES:
            continue
        is_ref = field.endswith("_id")
        _upsert_override(db, deal.id, field,
                         int(value) if is_ref else None,
                         None if is_ref else (value.isoformat() if hasattr(value, "isoformat")
                                              else str(value)),
                         current_user)
    log_action(db, current_user, "deal_from_mp", "sales_deal", deal.id,
               "из медиаплана: " + ", ".join(changes))


@router.post("")
def save_media_plan(data: MpIn, db: Session = Depends(get_db), current_user: User = Depends(MP_EDIT)):
    """ЕДИНСТВЕННАЯ точка записи медиаплана: и создание, и правка, и новая версия.

    Версию решает сервер, а не клиент кнопкой:

      · содержимое не изменилось     → ничего не пишем (но отметку «Проверено» отрабатываем);
      · план ещё не отдан клиенту    → правки ложатся В ТУ ЖЕ версию;
      · план уже отдан (`_plan_is_sealed`) → рождается СЛЕДУЮЩАЯ версия.

    До 30.08.2026 путей записи было два: PUT перетирал текущую версию, POST с group_id
    заводил новую, и выбирал между ними фронт по нажатой кнопке. Две ветки означали два
    ответа на вопрос «что считается новой редакцией», и правильный зависел от того, какую
    кнопку человек нажал."""
    # Доп. услуга без НАЗВАНИЯ — это не услуга, а брошенная строка. Название выбирается
    # из справочника (свободного ввода нет), значит пустое имя означает ровно одно:
    # строку добавили и не дозаполнили. В плане такая строка видна подсказкой «выберите
    # доп. услугу», а вот в ВЫГРУЖЕННОМ документе она превращается в пустой ряд, и
    # клиент видит бессмыслицу. Проверено 15.09.2026 на проде: из 66 строк доп. услуг
    # безымянная ровно одна — сделка WGUPN5, отсюда и жалоба «МП всё ещё без доп. услуг».
    #
    # Отказ, а не молчаливая чистка: человек добавлял строку осознанно, и решить, выбрать
    # услугу или удалить ряд, должен он. Номер строки в тексте — чтобы не искать глазами.
    for i, e in enumerate(data.extras or []):
        if not (e.name or "").strip():
            raise HTTPException(
                status_code=400,
                detail=f"Доп. услуга №{i + 1} без названия — выберите услугу или удалите строку")

    existing = None
    if data.group_id:
        # Правим существующий МП — own-scope проверяем против него (F1), иначе own-роль
        # могла бы дописать версию в чужой МП и выбить чужие версии по cap.
        existing = (db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == data.group_id)
                    .order_by(SalesMediaPlan.version.desc()).first())
        if not existing:
            raise HTTPException(status_code=404, detail="Группа медиаплана не найдена")
        _guard_owned(db, existing, current_user, "media_plans_editor")

    # Фиксация на «Сборке»: всё, кроме дат запуска, закрыто. Сравниваем БЕЗ дат — если
    # отличие только в них, это разрешённая правка и идёт обычным путём.
    if existing is not None and existing.deal_id:
        if (_content_sig(data, data.rows, data.extras, with_dates=False)
                != _plan_content_sig(db, existing, with_dates=False)):
            if _lock_guard(db, existing.deal_id, current_user, "Правка медиаплана"):
                _log_locked_edit(db, current_user, existing.id, existing.title or "")
    elif existing is None and data.deal_id:
        _deal_for_plan(db, data.deal_id, current_user)
        if _lock_guard(db, data.deal_id, current_user, "Новый медиаплан к сделке"):
            _log_locked_edit(db, current_user, None, f"новый план к сделке {data.deal_id}")

    # Объёмы по площадкам против плана РК — ДО правки: уменьшенный план может сделать их
    # больше плана, и тогда аккаунт с трафиком узнают об этом сразу (владелец 27.09.2026).
    from app.launch_prep import volumes
    from app.sales import mp_follow
    vol_deal = existing.deal_id if existing is not None else data.deal_id
    vol_before = volumes.check(db, vol_deal) if vol_deal else None

    if existing is not None:
        same = _content_sig(data, data.rows, data.extras) == _plan_content_sig(db, existing)
        if same or not _plan_is_sealed(db, existing):
            if not same:
                _apply_fields(existing, data, db)
                old_rows = mp_follow.snapshot_rows(db, existing.id)
                _write_children(db, existing.id, data)
                mp_follow.carry_fact_entries(db, existing.deal_id, old_rows, existing.id)   # факт сверки — на новые строки (18.11.2026)
                log_action(db, current_user, "update_media_plan", "media_plan", existing.id,
                           f"{existing.title} v{existing.version}")
            _log_change_note(db, current_user, existing, data)
            visa_now = existing.verified_at is None and bool(getattr(data, "verified", None))
            _mark_verified(existing, data, current_user)
            if visa_now:
                log_action(db, current_user, "media_plan_verified", "media_plan", existing.id,
                           f"{existing.title} v{existing.version}: виза — план проверен")
            _sync_deal_from_plan(db, existing, current_user)
            # Связь план↔сделка могла появиться этим сохранением (у плана уже стоял
            # deal_id). Отрабатываем и на сохранении БЕЗ правок: содержимое совпало,
            # а сделка всё ещё на первой стадии — двинуть надо.
            _advance_deal_on_link(db, current_user, existing)
            db.commit()
            volumes.notify_if_newly_blocked(db, vol_deal, vol_before, current_user)
            if not same:
                mp_follow.follow_plan_change(db, vol_deal, current_user)   # РК, лимиты DSP, черновые ДС — сразу (18.11.2026)
            db.refresh(existing)
            return {"id": existing.id, "group_id": existing.group_id, "version": existing.version,
                    "unchanged": same, "verified_now": visa_now}
        version = (existing.version or 0) + 1
    else:
        version = 1

    p = SalesMediaPlan(group_id=data.group_id, version=version,
                       created_by=current_user.id if current_user else None)
    # Новая версия — новый расчёт и потому текущая ставка. КРОМЕ правки одних дат: деньги
    # те же, расчёта не было, и ставка остаётся той, по которой план посчитан. Иначе сдвиг
    # старта РК на зафиксированном плане 2025 года переводил его на 22 % и менял сумму
    # сделки (ревью 23.09.2026).
    if existing is not None and (_content_sig(data, data.rows, data.extras, with_dates=False)
                                 == _plan_content_sig(db, existing, with_dates=False)):
        p.vat_rate = existing.vat_rate
    _apply_fields(p, data, db)
    # Сделка: у новой версии — от предыдущей, у самой первой — из payload (так работает
    # «+ МП» с карточки сделки, `deal-prefill`). Дальше её меняет только `link-deal`.
    p.deal_id = existing.deal_id if existing is not None else data.deal_id
    db.add(p)
    db.flush()
    if not p.group_id:
        p.group_id = p.id
    old_rows = mp_follow.snapshot_rows(db, existing.id if existing is not None else None)
    _write_children(db, p.id, data)
    mp_follow.carry_fact_entries(db, p.deal_id, old_rows, p.id)     # факт сверки — на строки новой версии (18.11.2026)
    _enforce_cap(db, p.group_id)
    _mark_verified(p, data, current_user)
    db.flush()
    log_action(db, current_user, "create_media_plan", "media_plan", p.id, f"{p.title} v{p.version}")
    _log_change_note(db, current_user, p, data)
    _sync_deal_from_plan(db, p, current_user)
    _advance_deal_on_link(db, current_user, p)
    db.commit()
    volumes.notify_if_newly_blocked(db, vol_deal, vol_before, current_user)
    mp_follow.follow_plan_change(db, vol_deal, current_user)   # РК, лимиты DSP, черновые ДС — сразу (18.11.2026)
    db.refresh(p)
    return {"id": p.id, "group_id": p.group_id, "version": p.version, "unchanged": False}


class MpPatch(BaseModel):
    """Частичная правка МП из реестра (без строк размещения). Только присланные поля."""
    title: Optional[str] = None
    agency_id: Optional[int] = None
    advertiser_id: Optional[int] = None
    brand_id: Optional[int] = None
    period: Optional[str] = None
    sales_rep_id: Optional[int] = None
    account_manager_id: Optional[int] = None
    payer_counterparty_id: Optional[int] = None


@router.patch("/{plan_id}")
def patch_media_plan(plan_id: int, data: MpPatch, db: Session = Depends(get_db),
                     current_user: User = Depends(MP_REG_EDIT)):
    """Инлайн-правка поля из реестра (клик по ячейке). Строки/суммы не трогаются."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans")
    # Из реестра правятся только поля шапки, дат запуска среди них нет — значит на
    # зафиксированном плане открыто здесь ничего.
    if _lock_guard(db, p.deal_id, current_user, "Правка из реестра"):
        _log_locked_edit(db, current_user, p.id, p.title or "")
    # Версия, отданная клиенту, на месте не правится: конструктор в этом случае рождает
    # НОВУЮ версию, а инлайн-правка из реестра переписывала ту, что клиент уже видел
    # (аудит 23.09.2026, 3.M7). Мастер на зафиксированном плане прошёл выше и сюда не
    # доходит с отказом: его правка — осознанное исключение с записью в журнал.
    elif _plan_is_sealed(db, p):
        raise HTTPException(
            status_code=409,
            detail=("Эта версия медиаплана уже отдана клиенту — правка из реестра переписала "
                    "бы её. Откройте план в конструкторе: сохранение создаст новую версию."))
    fields = data.dict(exclude_unset=True)   # только явно присланные (в т.ч. null для сброса)
    for k, v in fields.items():
        setattr(p, k, v)
    # Перенос в сделку — и отсюда тоже (15.09.2026). Его здесь НЕ БЫЛО, и это половина
    # жалобы «медиаплан не всегда обновляет сделку»: правка из реестра меняет ровно те
    # поля, которые перенос и возит — рекламодателя, бренд, агентство, плательщика,
    # период, название, — а до сделки они не доезжали. Со стороны аккаунта: одно и то же
    # поле, исправленное в конструкторе, доходит, а исправленное в реестре — нет.
    _sync_deal_from_plan(db, p, current_user)
    db.commit()
    log_action(db, current_user, "patch_media_plan", "media_plan", p.id, ", ".join(fields.keys()))
    from app.sales import mp_follow
    mp_follow.follow_plan_change(db, p.deal_id, current_user)   # период из реестра — и в РК (18.11.2026)
    return {"ok": True}


# ── Своего состояния у медиаплана нет ────────────────────────────────────────
# Здесь жила стейт-машина draft→review→approved/rejected→archived с правом
# `media_plans:approve` и пятью уведомлениями вокруг неё. Убрана 30.08.2026 вместе со
# стадией «МП согласование», которую она дублировала: стадию убрали 17.08 как
# бюрократию, а план от неё не отвязали, и два ответа на вопрос «где сейчас план»
# жили рядом. Замер на день удаления: 24 плана в базе, ВСЕ в `draft`; ни у одного
# `decided_by`/`reject_reason` не заполнены — воркфлоу не пользовались ни разу.
#
# Единый контур: состояние плана = стадия его сделки, промежуточных ступеней нет
# (владелец 13.09.2026). «МП Подготовка» — сделка есть, плана нет; «МП Отправлено» —
# план прикреплён и ушёл клиенту; дальше вилка «Бронь» / «Сделка не случилась».
# Границу держит ПРИКРЕПЛЕНИЕ плана (`_advance_deal_on_link`), а не отметка в
# конструкторе. Колонки `status`/`reject_reason`/`decided_by`/`decided_at` заморожены
# по правилу проекта (не дропаем), но больше не читаются и не пишутся.

def _names(db):
    adv = dict(db.query(SalesAdvertiser.id, SalesAdvertiser.short_name).all())
    advf = dict(db.query(SalesAdvertiser.id, SalesAdvertiser.name).all())
    return {
        "adv": {k: (v or advf.get(k)) for k, v in adv.items()},
        "brand": dict(db.query(SalesBrand.id, SalesBrand.name).all()),
        "agency": dict(db.query(SalesAgency.id, SalesAgency.short_name).all()),
        "user": dict(db.query(User.id, User.name).all()),   # ответственные = пользователи
        "geo": dict(db.query(SalesGeo.id, SalesGeo.name).all()),
        "cp": dict(db.query(Counterparty.id, Counterparty.name).all()),
    }


@router.get("")
def list_media_plans(db: Session = Depends(get_db), current_user: User = Depends(MP_REG_VIEW)):
    """Реестр: последняя версия каждого МП (по group_id). Роль 'own' — только свои."""
    own_only = _mp_own_only(db, current_user, "media_plans")
    rows = db.query(SalesMediaPlan).order_by(SalesMediaPlan.group_id, SalesMediaPlan.version.desc()).all()
    latest = {}
    for p in rows:
        if p.group_id not in latest:
            latest[p.group_id] = p
    if own_only:
        latest = {gid: p for gid, p in latest.items() if _plan_owned(p, current_user)}
    n = _names(db)
    # Сделки — одним запросом на весь реестр, не по строке: строк тут столько же,
    # сколько групп планов, и N+1 здесь вырастет вместе с ними.
    deal_ids = {p.deal_id for p in latest.values() if p.deal_id}
    deals = {}
    if deal_ids:
        from app.sales.models import SalesDeal, SalesStage
        for did, code, stage in (db.query(SalesDeal.id, SalesDeal.code, SalesStage.name)
                                 .outerjoin(SalesStage, SalesStage.id == SalesDeal.our_stage_id)
                                 .filter(SalesDeal.id.in_(deal_ids)).all()):
            deals[did] = (code, stage)
    # Услуга и поверхность плана — из его же строк: своего поля под них у плана нет.
    # Нужны реестру, чтобы кнопка «собрать название» давала то же имя, что конструктор
    # и сделка (общий модуль frontend/lib/dealTitle.js). Одним запросом на страницу.
    # `text` берём локально: на модульном уровне имя уже занято переменной цикла ниже
    # (F402), а переименовывать её ради одного запроса — трогать чужой код без нужды.
    from sqlalchemy import text as sa_text

    svc = {}
    label = {}
    plan_ids = [p.id for p in latest.values()]
    if plan_ids:
        raw = {}
        for r in db.execute(sa_text(
            "SELECT plan_id, position, inventory FROM sales_media_plan_rows "
            "WHERE plan_id = ANY(:i)"), {"i": plan_ids}).mappings():
            name = (r["position"] or "").strip()
            if name:
                raw.setdefault(r["plan_id"], {}).setdefault(name, set()).add(r["inventory"])
        for pid, by_name in raw.items():
            # Услугу подставляем, только когда она в плане ОДНА: две услуги в имени —
            # это уже не имя, а перечисление, и что из них главное, знает человек.
            if len(by_name) == 1:
                name, vals = next(iter(by_name.items()))
                svc[pid] = (name, merge_inventory(vals))
            # Колонка «Услуга» реестра v2 (17.11.2026): одна услуга — её имя, несколько — «N услуги»; поверхность —
            # свод по ВСЕМ строкам плана. Для имени плана выше остаётся прежнее правило «только одна».
            n_svc = len(by_name)
            label[pid] = (next(iter(by_name)) if n_svc == 1
                          else f"{n_svc} {'услуги' if n_svc < 5 else 'услуг'}",
                          merge_inventory(set().union(*by_name.values())))

    extra = mp_registry.registry_extras(db, list(latest.values()), current_user, _plan_owned)
    items = [{
        "id": p.id, "group_id": p.group_id, "version": p.version, "title": p.title,
        "product": svc.get(p.id, (None, None))[0],
        "inventory": svc.get(p.id, (None, None))[1],
        "advertiser_id": p.advertiser_id, "advertiser": n["adv"].get(p.advertiser_id),
        "brand_id": p.brand_id, "brand": n["brand"].get(p.brand_id),
        "agency_id": p.agency_id, "agency": n["agency"].get(p.agency_id),
        "period": p.period,
        "amount_net": p.amount_net, "amount_gross": p.amount_gross,
        "sales_rep_id": p.sales_rep_id, "sales_rep": n["user"].get(p.sales_rep_id),
        "account_manager_id": p.account_manager_id, "account_manager": n["user"].get(p.account_manager_id),
        "payer_counterparty_id": p.payer_counterparty_id, "payer": n["cp"].get(p.payer_counterparty_id),
        "updated_at": p.updated_at, "deal_id": p.deal_id,
        # Колонка «Сделка» вместо снятого «Статуса»: состояние плана это и есть его
        # сделка, и из реестра до неё теперь один клик. Без сделки — план ни к чему
        # не привязан, и это как раз то, что стоит видеть.
        "deal_code": deals.get(p.deal_id, (None, None))[0],
        "deal_stage": deals.get(p.deal_id, (None, None))[1],
        "product_label": label.get(p.id, (None, None))[0],
        "surface": label.get(p.id, (None, None))[1],
        # Этап, замок, виза, «кто обновил», «мой» — app/sales/mp_registry.py.
        **extra.get(p.id, {}),
    } for p in sorted(latest.values(), key=lambda x: (x.updated_at or x.created_at or 0), reverse=True)]
    from app.sales import plan_lock
    return {"items": items,
            # Роли с областью «свои» переключатель «Мои» не нужен — у неё и так только свои.
            "own_only": own_only,
            # Зафиксированный план из реестра правит только администратор или мастер-аккаунт (сервер пропускает их
            # правку с записью в журнал) — экран открывает им ячейки, остальным показывает замок.
            "can_edit_locked": plan_lock.may_edit_locked(current_user),
            "buckets": [{"key": k, "label": v} for k, v in mp_registry.BUCKETS]}


def _deal_code(db, deal_id):
    """Наш 6-значный код сделки (см. deal-code) — в интерфейсе показываем его,
    а не внутренний id и не bitrix_id."""
    if not deal_id:
        return None
    from app.sales.models import SalesDeal
    row = db.query(SalesDeal.code).filter(SalesDeal.id == deal_id).first()
    return row[0] if row else None


def _year_plan_of_deal(db, deal_id):
    """Материнский годовой план сделки, к которой прикреплён МП (или None).
    Тот же контракт, что в раскрытии сделки: deal → строка плана → пакет."""
    if not deal_id:
        return None
    from app.sales.models import SalesYearPlanLine, SalesYearPlan, SalesDeal
    deal = db.query(SalesDeal).filter(SalesDeal.id == deal_id).first()
    if not deal or not deal.year_plan_line_id:
        return None
    ln = db.query(SalesYearPlanLine).filter(SalesYearPlanLine.id == deal.year_plan_line_id).first()
    if not ln:
        return None
    pl = db.query(SalesYearPlan).filter(SalesYearPlan.id == ln.plan_id).first() if ln.plan_id else None
    # Комментарий рекламодателя из формы плана (brief.adv_comment): своя строка,
    # иначе любая соседняя того же плана.
    comment = ((ln.brief or {}).get("adv_comment") or "").strip()
    if not comment and ln.plan_id:
        for sl in db.query(SalesYearPlanLine).filter(SalesYearPlanLine.plan_id == ln.plan_id).all():
            c = ((sl.brief or {}).get("adv_comment") or "").strip()
            if c:
                comment = c
                break
    return {
        "line_id": ln.id, "plan_id": ln.plan_id,
        "title": (pl.title if pl else None),
        "comment": comment or None,
        "year": (pl.year if pl else ln.year),
        "rep_id": (pl.sales_rep_id if pl else ln.sales_rep_id),
        "month": deal.plan_month,
        "deal_code": deal.code,
    }


def _plan_full(db, p, n):
    rows = db.query(SalesMediaPlanRow).filter(SalesMediaPlanRow.plan_id == p.id).order_by(SalesMediaPlanRow.sort_order).all()
    extras = db.query(SalesMediaPlanExtra).filter(SalesMediaPlanExtra.plan_id == p.id).order_by(SalesMediaPlanExtra.sort_order).all()
    return {
        "year_plan": _year_plan_of_deal(db, p.deal_id),
        "id": p.id, "group_id": p.group_id, "version": p.version, "title": p.title,
        # «Отдан клиенту»: правки в эту версию больше не ложатся, сохранение родит новую.
        # Признак производный (от стадии сделки), в базе не хранится — конструктору он
        # нужен, чтобы называть кнопку тем, что она сделает.
        "sealed": _plan_is_sealed(db, p),
        # Ставка НДС версии — по ней считают конструктор, выгрузка и PDF. Не считавшийся
        # план показывается по текущей ставке: её он и получит при первом сохранении.
        "vat_rate": float(p.vat_rate) if p.vat_rate is not None else _current_vat_pct(db),
        "advertiser_id": p.advertiser_id, "brand_id": p.brand_id, "agency_id": p.agency_id,
        "payer_counterparty_id": p.payer_counterparty_id, "period": p.period, "geo_id": p.geo_id,
        "date_from": p.date_from, "date_to": p.date_to, "targeting": p.targeting or {}, "goals": p.goals or {},
        "sales_rep_id": p.sales_rep_id, "account_manager_id": p.account_manager_id, "traffic_manager_id": p.traffic_manager_id,
        "amount_net": p.amount_net, "amount_gross": p.amount_gross, "deal_id": p.deal_id,
        # наш код сделки — для ссылки «← Сделка XXXXXX» в конструкторе (bitrix_id/внутренний
        # id в интерфейсе не показываем, см. deal-code)
        "deal_code": _deal_code(db, p.deal_id),
        "created_at": p.created_at, "updated_at": p.updated_at,
        "advertiser": n["adv"].get(p.advertiser_id), "brand": n["brand"].get(p.brand_id), "agency": n["agency"].get(p.agency_id),
        "payer": n["cp"].get(p.payer_counterparty_id), "geo": n["geo"].get(p.geo_id),
        "rows": [{"position": r.position, "format": r.format, "model": r.model, "inventory": r.inventory,
                  "volume": r.volume, "unit_price": r.unit_price, "discount": r.discount, "forecast": r.forecast or {}} for r in rows],
        "extras": [{"name": e.name, "period": e.period, "mode": e.mode, "price": e.price, "total": e.total} for e in extras],
    }


@router.get("/{plan_id}")
def get_media_plan(plan_id: int, db: Session = Depends(get_db), current_user: User = Depends(MP_ED_VIEW)):
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    from app.sales import plan_lock
    out = _plan_full(db, p, _names(db))
    # Зафиксирован на «Сборке»: конструктор запирает всё, кроме дат запуска, и говорит
    # почему. Мастеру — открыто, но с той же плашкой: правка пойдёт в журнал.
    out["locked"] = plan_lock.deal_locks_plan(db, p.deal_id)
    out["can_edit_locked"] = plan_lock.may_edit_locked(current_user)
    out["lock_notice"] = plan_lock.NOTICE
    return out


@router.get("/{plan_id}/pdf-data")
def pdf_data(plan_id: int, db: Session = Depends(get_db), current_user: User = Depends(MP_REG_VIEW)):
    """Данные для печатного PDF. Гейт как у выгрузки (media_plans:view) — доступно и из
    реестра, и из конструктора; own-scope по разделу реестра."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans")
    return _plan_full(db, p, _names(db))


PDF_SERVICE_URL = os.getenv("PDF_SERVICE_URL", "http://pdf:3001")


@router.get("/{plan_id}/pdf")
def pdf_file(plan_id: int, db: Session = Depends(get_db), current_user: User = Depends(MP_REG_VIEW)):
    """Нативный (текстовый) PDF: данные плана уходят в headless-Chromium сайдкар, который
    рендерит нашу же страницу и печатает её. Доступ проверяется здесь — сайдкар без гейта."""
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans")
    payload = jsonable_encoder({"plan": _plan_full(db, p, _names(db))})
    try:
        r = httpx.post(f"{PDF_SERVICE_URL}/render", json=payload, timeout=60.0)
        r.raise_for_status()
    except Exception:
        raise HTTPException(status_code=502, detail="Сервис генерации PDF недоступен")
    fname = f"MP_{plan_id}_v{p.version}.pdf"
    return StreamingResponse(BytesIO(r.content), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/{plan_id}/versions")
def plan_versions(plan_id: int, db: Session = Depends(get_db), current_user: User = Depends(MP_ED_VIEW)):
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans_editor")
    vs = (db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == p.group_id)
          .order_by(SalesMediaPlan.version.desc()).all())
    return {"items": [{"id": v.id, "version": v.version,
                       "amount_gross": v.amount_gross, "updated_at": v.updated_at} for v in vs]}


@router.delete("/{plan_id}")
def delete_media_plan(plan_id: int, whole_group: bool = False, db: Session = Depends(get_db), current_user: User = Depends(MP_REG_DELETE)):
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans")
    if _lock_guard(db, p.deal_id, current_user, "Удаление медиаплана"):
        _log_locked_edit(db, current_user, p.id, "удаление")
    deal_id = p.deal_id
    if whole_group:
        db.query(SalesMediaPlan).filter(SalesMediaPlan.group_id == p.group_id).delete()
    else:
        db.delete(p)
    db.commit()
    log_action(db, current_user, "delete_media_plan", "media_plan", plan_id, "весь МП" if whole_group else "версия")
    from app.sales import mp_follow
    mp_follow.follow_plan_change(db, deal_id, current_user)   # план РК — по оставшейся версии (18.11.2026)
    return {"message": "Удалено"}


# Формат листа «МП» — 1-в-1 с эталонным Excel клиента (ДЕНИС МП_Simb-ad).
_MP_BLUE = "FF7299E8"      # заливка шапок таблиц
_MP_INV = {"web": "WEB", "app": "IN-APP", "cross": "Кросс-девайс"}
_MP_UNIT = {"CPM": "Показов", "CPC": "Кликов"}   # ед. измерения объёма по модели
# Примечания и бонус-сноска — из эталонного МП (юротдел согласовал текст).
_MP_NOTES = [
    '1. В случае размещения по модели CPM (единица закупки — "1000 показов"), гарантированными показателями являются количество показов и стоимость закупки за 1000 показов, все остальные показатели являются прогнозными.',
    '2. Плановые показатели прогнозных значений основываются на данных и опыте Команды. Фактические показатели (результаты) рекламной кампании могут измениться как в меньшую, так и в большую сторону. Команда несет ответственность только за ключевые параметры закупки: количество кликов и стоимость за клик (для модели CPC) и кол-во показов и стоимость за 1000 показов (для модели CPM). Команда не дает 100% гарантии достижения прогнозируемых результатов рекламной кампании, указанных в данном медиаплане.',
    '3. Дедлайн предоставления согласованных креативных материалов под все форматы — не менее чем за 2 рабочих дня до старта рекламной кампании. В случае нарушения сроков предоставления исполнитель не может гарантировать своевременный старт рекламной кампании.',
    '4. Медиаплан актуален в течение 14 календарных дней с даты составления.',
    '5. В случае, если после согласования медиаплана и старта РК будут внесены изменения в ключевые KPI и модель закупки медиа-инвентаря, данный медиаплан подлежит перерасчету и согласованию повторно.',
    '6. KPI по CTR подтверждается при условии закупки по CPM и наличии всех форматов из медиаплана. Иначе прогнозные показатели должны быть обновлены.',
]
_MP_BONUS = ('*Бонусом при условии: от 500 000 рублей до НДС на бренд в месяц при первом размещении бренда '
             'или при размещении от 1,5М рублей до НДС в месяц на бренд.')


def _mp_targeting_text(targeting):
    """{группа: [значения]} → 'группа: v1, v2; …' для блока ЦА."""
    if not isinstance(targeting, dict):
        return ""
    parts = []
    for g, vals in targeting.items():
        vals = vals if isinstance(vals, list) else [vals]
        vals = [str(v) for v in vals if v not in (None, "")]
        if vals:
            parts.append(f"{g}: {', '.join(vals)}")
    return "; ".join(parts)


def _wb_programmatic(full, p):
    """Фолбэк: собрать книгу с нуля (если шаблон mp_template.xlsx недоступен)."""
    VAT = _vat_frac(full)   # ставка ПЛАНА, не константа (23.09.2026)
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "МП"
    ws.sheet_view.showGridLines = False

    F10 = Font(name="Calibri", size=10)
    F10B = Font(name="Calibri", size=10, bold=True)
    HDR = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")     # белый на синем
    FILL = PatternFill("solid", fgColor=_MP_BLUE)
    thin = Side(style="thin", color="FFBFBFBF")
    BORD = Border(left=thin, right=thin, top=thin, bottom=thin)
    CTR = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
    RIGHT = Alignment(horizontal="right", vertical="center")
    MONEY, MONEY0, INT, PCT2, ROI = "#,##0.00", "#,##0", "#,##0", "0.00", "0%"
    # Скидка: целую печатаем целой, дробную — с копейками процента. С форматом «#,##0»
    # скидка 12,5 % печаталась как 13 %, и документ переставал сходиться: разница
    # «до скидки минус скидка» не давала суммы к оплате.
    PCT_D = "#,##0.##"

    def put(r, c, v=None, font=F10, fill=None, align=None, border=None, numfmt=None):
        cell = ws.cell(r, c)
        if v is not None:
            cell.value = _xlsx_safe(v) if isinstance(v, str) else v
        cell.font = font
        if fill:
            cell.fill = fill
        cell.alignment = align or LEFT
        if border:
            cell.border = border
        if numfmt:
            cell.number_format = numfmt
        return cell

    def hdrcell(r, c, v):
        return put(r, c, v, font=HDR, fill=FILL, align=CTR, border=BORD)

    def span(rng, font=HDR, fill=FILL, align=CTR, border=BORD):
        """Стилизуем каждую ячейку диапазона (для видимой заливки под merge), затем merge."""
        cells = ws[rng]
        for row in cells:
            for cell in row:
                cell.font = font
                if fill:
                    cell.fill = fill
                cell.alignment = align
                if border:
                    cell.border = border
        ws.merge_cells(rng)
        return ws[rng.split(":")[0]]

    # ── Шапка: реквизиты (лево) + Итого (право) ─────────────────────────────
    span("B2:C4", font=Font(name="Calibri", size=16, bold=True, color="FF2F5496"),
         fill=None, align=Alignment(horizontal="left", vertical="center"), border=None).value = "SIMB-AD"
    reqs = [("Агентство", full.get("agency")), ("Рекламодатель", full.get("advertiser")),
            ("Бренд", full.get("brand")), ("Название РК", full.get("title")),
            ("Период размещения", full.get("period")),
            ("Дата", (full.get("created_at").strftime("%d.%m.%Y") if full.get("created_at") else date.today().strftime("%d.%m.%Y")))]
    for i, (label, val) in enumerate(reqs):
        rr = 6 + i
        put(rr, 2, label, font=F10B)
        put(rr, 3, val or "—")
    # Таргетинг (B12:B13) + гео (C12) + ЦА (C13)
    span("B12:B13", font=F10B, fill=None, align=Alignment(horizontal="left", vertical="center"), border=None).value = "Таргетинг"
    span("C12:H12", font=F10, fill=None, align=LEFT, border=None).value = full.get("geo") or "—"
    ca = _mp_targeting_text(full.get("targeting"))
    span("C13:H13", font=F10, fill=None, align=LEFT, border=None).value = f"ЦА: {ca}" if ca else "ЦА: —"
    # Итого-блок
    span("E6:H6", font=F10B, fill=None, align=Alignment(horizontal="center", vertical="center"), border=None).value = "Итого"
    net_total, gross_total = full.get("amount_net") or 0, full.get("amount_gross") or 0
    tot = [("Стоимость до НДС", net_total), ("НДС", mp_row.rub(gross_total - net_total)), ("Стоимость с НДС", gross_total)]
    for i, (label, val) in enumerate(tot):
        rr = 7 + i
        span(f"E{rr}:F{rr}", font=F10B, fill=None, align=Alignment(horizontal="left", vertical="center"), border=None).value = label
        span(f"G{rr}:H{rr}", font=F10B, fill=None, align=RIGHT, border=None)
        put(rr, 7, val, font=F10B, align=RIGHT, numfmt=MONEY)

    # ── Таблица размещений: двухстрочная шапка (15–16) ──────────────────────
    H1 = 15
    base_cols = [("B", "Место размещения"), ("C", "Позиция"), ("D", "Гео"), ("E", "Формат"),
                 ("F", "Девайс"), ("G", "Тип ротации (для медийных форматов)"), ("H", "Модель закупки"),
                 ("K", "Период"), ("L", "Сезонный коэффициент"), ("M", "Стоимость за единицу закупки"),
                 ("N", "Стоимость без скидки"), ("O", "Скидка,%"), ("P", "Скидка,руб"),
                 ("Q", "Итоговая стоимость размещения до НДС"), ("R", vat_label(full)),
                 ("S", "Итоговая стоимость размещения с НДС")]
    for col, name in base_cols:
        span(f"{col}{H1}:{col}{H1+1}").value = name
    span(f"I{H1}:J{H1+1}").value = "Объем размещения"       # I=число, J=ед. изм.
    span(f"T{H1}:AH{H1}").value = "Прогнозные показатели"
    fc_heads = ["Частота\n(max)", "Охват", "Показы", "CTR, %", "Клики", "CPM", "CPC", "CPU",
                "CR,%", "CR, кол-во чеков", "CPО", "Цена", "Доход", "ROI", "SOV,%"]
    for i, name in enumerate(fc_heads):        # T(20)…AH(34)
        hdrcell(H1 + 1, 20 + i, name)

    # ── Строки размещений ───────────────────────────────────────────────────
    r = H1 + 2
    agg = {"vol": 0, "n": 0, "p": 0, "q": 0, "r": 0, "s": 0, "rev": 0}
    for row in full["rows"]:
        net = _row_net(MpRowIn(**{k: row.get(k) for k in ("position", "format", "model", "volume", "unit_price", "discount")}))
        model = row.get("model") or ""
        div = 1000 if _is_cpm(model) else 1
        vol, unit, disc = row.get("volume") or 0, row.get("unit_price") or 0, row.get("discount") or 0
        n_noded = mp_row.rub(vol * unit / div) if (vol and unit) else 0     # до скидки
        disc_rub = n_noded - net
        gross = mp_row.rub(net * (1 + VAT))
        m = _fc_metrics(row, net, VAT)
        put(r, 2, "SIMB-AD", align=LEFT, border=BORD)
        put(r, 3, row.get("position"), align=LEFT, border=BORD)
        put(r, 4, full.get("geo") or "—", align=CTR, border=BORD)
        put(r, 5, row.get("format"), align=CTR, border=BORD)
        put(r, 6, _MP_INV.get(row.get("inventory") or "cross", "Кросс-девайс"), align=CTR, border=BORD)
        put(r, 7, "Динамика", align=CTR, border=BORD)
        put(r, 8, model, align=CTR, border=BORD)
        put(r, 9, vol, align=RIGHT, border=BORD, numfmt=INT)
        put(r, 10, _MP_UNIT.get((model or "").strip().upper(), "—"), align=CTR, border=BORD)
        put(r, 11, row.get("period") or full.get("period"), align=CTR, border=BORD)
        put(r, 12, 1, align=CTR, border=BORD, numfmt=INT)
        put(r, 13, unit, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 14, n_noded, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 15, mp_row.rub(disc * 100), align=CTR, border=BORD, numfmt=PCT_D)
        put(r, 16, disc_rub, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 17, net, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 18, mp_row.rub(net * VAT), align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 19, gross, align=RIGHT, border=BORD, numfmt=MONEY)
        # прогноз T…AH
        fc_vals = [(m["freq"], INT), (m["reach"], INT), (m["imp"], INT), (m["ctr"], PCT2),
                   (m["clicks"], INT), (m["cpm"], MONEY0), (m["cpc"], MONEY0), (m["cpu"], MONEY),
                   (m["cr"], PCT2), (m["checks"], INT), (m["cpo"], MONEY0), (m["price"], MONEY0),
                   (m["revenue"], MONEY0), (m["roi"], ROI), (m["sov"], PCT2)]
        for i, (val, nf) in enumerate(fc_vals):
            put(r, 20 + i, val, align=RIGHT if nf != PCT2 else CTR, border=BORD, numfmt=nf)
        agg["vol"] += vol; agg["n"] += n_noded; agg["p"] += disc_rub
        agg["q"] += net; agg["r"] += mp_row.rub(net * VAT); agg["s"] += gross
        agg["rev"] += m["revenue"] or 0
        r += 1
    # ИТОГО по размещениям
    put(r, 2, "ИТОГО:", font=F10B, align=LEFT, border=BORD)
    for c in (3, 4, 5, 6, 7, 8, 10, 11, 12, 13):
        put(r, c, border=BORD)
    put(r, 9, agg["vol"], font=F10B, align=RIGHT, border=BORD, numfmt=INT)
    put(r, 14, agg["n"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
    put(r, 15, "", border=BORD)
    put(r, 16, agg["p"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
    put(r, 17, agg["q"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
    put(r, 18, agg["r"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
    put(r, 19, agg["s"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
    put(r, 32, agg["rev"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY0)   # AF Доход
    r += 2

    # ── Дополнительные услуги ───────────────────────────────────────────────
    if full["extras"]:
        put(r, 2, "ДОПОЛНИТЕЛЬНЫЕ УСЛУГИ:", font=F10B, align=LEFT)
        r += 1
        for col, name in [("B", "Место размещения"), ("C", "Позиция"), ("K", "Период"),
                          ("L", "Сезонный коэффициент"), ("M", "Стоимость за единицу закупки"),
                          ("N", "Стоимость без скидки"), ("O", "Скидка,%"), ("P", "Скидка,руб"),
                          ("Q", "Итоговая стоимость размещения до НДС"), ("R", vat_label(full)),
                          ("S", "Итоговая стоимость размещения с НДС")]:
            col_i = {"B": 2, "C": 3, "K": 11, "L": 12, "M": 13, "N": 14, "O": 15, "P": 16, "Q": 17, "R": 18, "S": 19}[col]
            hdrcell(r, col_i, name)
        span(f"I{r}:J{r}").value = "Объем размещения"
        r += 1
        ex = {"n": 0, "p": 0, "q": 0, "r": 0, "s": 0}
        for e in full["extras"]:
            price = e.get("price") or 0
            total = e.get("total") or 0
            disc_rub = mp_row.rub(price - total)
            r_vat = mp_row.rub(total * VAT)
            put(r, 2, "SIMB-AD", align=LEFT, border=BORD)
            put(r, 3, e.get("name"), align=LEFT, border=BORD)
            put(r, 9, 1, align=RIGHT, border=BORD, numfmt=INT)
            put(r, 10, "—", align=CTR, border=BORD)
            put(r, 11, e.get("period") or "—", align=CTR, border=BORD)
            put(r, 12, 1, align=CTR, border=BORD, numfmt=INT)
            put(r, 13, price, align=RIGHT, border=BORD, numfmt=MONEY)
            put(r, 14, price, align=RIGHT, border=BORD, numfmt=MONEY)
            put(r, 15, mp_row.rub((disc_rub / price * 100) if price else 0), align=CTR, border=BORD, numfmt=PCT_D)
            put(r, 16, disc_rub, align=RIGHT, border=BORD, numfmt=MONEY)
            put(r, 17, total, align=RIGHT, border=BORD, numfmt=MONEY)
            put(r, 18, r_vat, align=RIGHT, border=BORD, numfmt=MONEY)
            put(r, 19, mp_row.rub(total + r_vat), align=RIGHT, border=BORD, numfmt=MONEY)
            for c in (4, 5, 6, 7, 8):
                put(r, c, border=BORD)
            ex["n"] += price; ex["p"] += disc_rub; ex["q"] += total
            ex["r"] += r_vat; ex["s"] += mp_row.rub(total + r_vat)
            r += 1
        put(r, 2, "ИТОГО:", font=F10B, align=LEFT, border=BORD)
        for c in (3, 9, 10, 11, 12, 13):
            put(r, c, border=BORD)
        put(r, 14, ex["n"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 16, ex["p"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 17, ex["q"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 18, ex["r"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
        put(r, 19, ex["s"], font=F10B, align=RIGHT, border=BORD, numfmt=MONEY)
        r += 1
        put(r, 2, _MP_BONUS, font=Font(name="Calibri", size=9, italic=True), align=LEFT)
        span(f"B{r}:S{r}", font=Font(name="Calibri", size=9, italic=True), fill=None, align=LEFT, border=None)
        r += 1
    r += 1

    # ── Примечания ──────────────────────────────────────────────────────────
    put(r, 2, "ПРИМЕЧАНИЯ:", font=F10B, align=LEFT)
    r += 1
    for note in _MP_NOTES:
        ws.merge_cells(f"B{r}:S{r}")
        put(r, 2, note, font=Font(name="Calibri", size=9), align=LEFT)
        ws.row_dimensions[r].height = 30
        r += 1

    # ── Ширины колонок (из эталона) ─────────────────────────────────────────
    widths = {"A": 3, "B": 24.3, "C": 45.8, "D": 8, "E": 14, "F": 12, "G": 15, "H": 13,
              "I": 12, "J": 10, "K": 11, "L": 12.4, "M": 15, "N": 13, "O": 9, "P": 12,
              "Q": 15, "R": 12, "S": 15, "T": 9.1, "U": 11, "V": 11, "W": 8, "X": 10,
              "Y": 9.1, "Z": 9, "AA": 9, "AB": 8, "AC": 10.8, "AD": 9.9, "AE": 9,
              "AF": 12.8, "AG": 9.9, "AH": 8}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    ws.row_dimensions[H1].height = 40
    ws.row_dimensions[H1 + 1].height = 28
    return wb


# ── Рендер по пользовательскому шаблону (mp_template.xlsx) ────────────────────
# Шаблон правит аккаунт в Excel; мы лишь подставляем значения в токены {{...}} и
# клонируем строки-образцы размещения ({{r.*}}) и доп.услуги ({{e.*}}) под факт.
TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "..", "templates", "mp_template.xlsx")
LOGO_PATH = os.path.join(os.path.dirname(__file__), "..", "templates", "mp_logo.png")


def _insert_logo(ws, coord):
    """Вставить логотип (mp_logo.png) в ячейку-якорь coord (маркер {{logo}}), масштабируя под
    объединённую область. openpyxl теряет встроенные картинки при round-trip, поэтому лого
    добавляем на бэкенде каждый рендер. Без Pillow/файла — молча пропускаем."""
    if not coord:
        return
    path = os.path.abspath(LOGO_PATH)
    if not os.path.exists(path):
        return
    try:
        from openpyxl.drawing.image import Image as XLImage
        from openpyxl.utils import get_column_letter, coordinate_to_tuple
        img = XLImage(path)               # требует Pillow
    except Exception:
        return
    row0, col0 = coordinate_to_tuple(coord)
    box = next(((mr.min_row, mr.max_row, mr.min_col, mr.max_col) for mr in ws.merged_cells.ranges
                if mr.min_row <= row0 <= mr.max_row and mr.min_col <= col0 <= mr.max_col),
               (row0, row0, col0, col0))
    r1, r2, c1, c2 = box
    bw = sum((ws.column_dimensions[get_column_letter(c)].width or 8.43) * 7 + 5 for c in range(c1, c2 + 1))
    bh = sum((ws.row_dimensions[r].height or 15) * 4 / 3 for r in range(r1, r2 + 1))
    if img.width and img.height:
        ratio = min(bw / img.width, bh / img.height) * 0.92   # небольшой внутренний отступ
        img.width, img.height = int(img.width * ratio), int(img.height * ratio)
    ws.add_image(img, get_column_letter(c1) + str(r1))


def _row_ctx(row, full):
    VAT = _vat_frac(full)   # ставка ПЛАНА
    net = _row_net(MpRowIn(**{k: row.get(k) for k in ("position", "format", "model", "volume", "unit_price", "discount")}))
    model = row.get("model") or ""
    div = 1000 if _is_cpm(model) else 1
    vol, unit, disc = row.get("volume") or 0, row.get("unit_price") or 0, row.get("discount") or 0
    n_nodisc = mp_row.rub(vol * unit / div) if (vol and unit) else 0
    m = _fc_metrics(row, net, VAT)
    return {
        "r.place": "SIMB-AD", "r.position": row.get("position"), "r.geo": full.get("geo") or "—",
        "r.format": row.get("format"), "r.device": _MP_INV.get(row.get("inventory") or "cross", "Кросс-девайс"),
        "r.rotation": "Динамика", "r.model": model, "r.volume": vol,
        "r.unit_name": _MP_UNIT.get((model or "").strip().upper(), "—"),
        # Период строки, если он у неё свой: на листе «Годовой МП» строки разных
        # месяцев лежат вперемешку, и период шапки (год) их бы не различал.
        "r.period": row.get("period") or full.get("period"), "r.season": 1,
        "r.unit_price": unit, "r.net_nodisc": n_nodisc, "r.disc_pct": mp_row.rub(disc * 100),
        "r.disc_rub": mp_row.rub(n_nodisc - net), "r.net": net, "r.vat": mp_row.rub(net * VAT), "r.gross": mp_row.rub(net * (1 + VAT)),
        "r.freq": m["freq"], "r.reach": m["reach"], "r.imp": m["imp"], "r.ctr": m["ctr"],
        "r.clicks": m["clicks"], "r.cpm": m["cpm"], "r.cpc": m["cpc"], "r.cpu": m["cpu"],
        "r.cr": m["cr"], "r.checks": m["checks"], "r.cpo": m["cpo"], "r.price": m["price"],
        "r.revenue": m["revenue"], "r.roi": m["roi"], "r.sov": m["sov"],
        "_net": net, "_n_nodisc": n_nodisc, "_disc_rub": mp_row.rub(n_nodisc - net), "_revenue": m["revenue"] or 0,
    }


def _extra_ctx(e, full=None):
    VAT = _vat_frac(full)   # ставка ПЛАНА
    price, total = e.get("price") or 0, e.get("total") or 0
    disc_rub = mp_row.rub(price - total)
    vat = mp_row.rub(total * VAT)
    return {
        "e.place": "SIMB-AD", "e.name": e.get("name"), "e.volume": 1, "e.unit_name": "—",
        "e.period": e.get("period") or "—", "e.season": 1, "e.unit_price": price,
        "e.net_nodisc": price, "e.disc_pct": mp_row.rub((disc_rub / price * 100) if price else 0),
        "e.disc_rub": disc_rub, "e.total": total, "e.vat": vat, "e.gross": mp_row.rub(total + vat),
        "_price": price, "_total": total, "_disc_rub": disc_rub, "_vat": vat, "_gross": mp_row.rub(total + vat),
    }


def _sub_cell(cell, mapping):
    """Подстановка токенов в ячейку. Точный одиночный токен → нативный тип (число/строка/None,
    формат числа берётся из шаблона). Токен внутри текста → строковая замена."""
    import re
    v = cell.value
    if not isinstance(v, str) or "{{" not in v:
        return
    m = re.fullmatch(r"\s*\{\{([\w.]+)\}\}\s*", v)
    if m and m.group(1) in mapping:
        cell.value = mapping[m.group(1)]
        return
    cell.value = re.sub(r"\{\{([\w.]+)\}\}",
                        lambda mm: ("" if mapping.get(mm.group(1)) is None else str(mapping.get(mm.group(1), mm.group(0)))), v)


def _find_token_row(ws, prefix):
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and prefix in cell.value:
                return cell.row
    return None


def _clone_below(ws, src, count):
    """Вставить count копий строки src сразу под ней (стиль+высота+токены), сдвинув merge ниже.

    Копируются и ОБЪЕДИНЕНИЯ ВНУТРИ самой строки-образца. Их здесь не было до
    15.09.2026, и это стоило наименований доп. услуг: в шаблоне название растянуто на
    C..H (`C26:H26`), клон получал стиль и значение, но не объединение — имя оставалось
    в узкой колонке C с переносом по словам и клонированной фиксированной высотой,
    то есть обрезалось до невидимого. Первая доп. услуга при этом выглядела правильно
    (она садится в саму строку-образец с её объединением), а вторая и дальше — пустыми.
    Жалоба владельца 15.09.2026: «пропало наименование доп. услуг».
    """
    from copy import copy
    if count <= 0:
        return
    # Снимаем ДО вставки: сама строка-образец не сдвигается, но ниже мы обходим
    # merged_cells.ranges ещё раз, и смешивать два списка нельзя.
    inner = [(mr.min_col, mr.max_col) for mr in ws.merged_cells.ranges
             if mr.min_row == mr.max_row == src]
    moved = []
    for mr in list(ws.merged_cells.ranges):
        if mr.min_row > src:
            moved.append((mr.min_row, mr.max_row, mr.min_col, mr.max_col))
            ws.unmerge_cells(str(mr))
    ws.insert_rows(src + 1, count)
    for r1, r2, c1, c2 in moved:
        ws.merge_cells(start_row=r1 + count, end_row=r2 + count, start_column=c1, end_column=c2)
    maxc = ws.max_column
    for k in range(1, count + 1):
        ws.row_dimensions[src + k].height = ws.row_dimensions[src].height
        for c in range(1, maxc + 1):
            s, d = ws.cell(src, c), ws.cell(src + k, c)
            d.value = s.value
            d.font = copy(s.font)
            d.fill = copy(s.fill)
            d.border = copy(s.border)
            d.alignment = copy(s.alignment)
            d.number_format = s.number_format
        # Объединять ПОСЛЕ копирования значений: в объединённой области все ячейки,
        # кроме левой верхней, становятся read-only, и присваивание упало бы.
        for c1, c2 in inner:
            ws.merge_cells(start_row=src + k, end_row=src + k,
                           start_column=c1, end_column=c2)


def _token_cols(ws, row, prefix):
    """{field: буква_колонки} для токенов {{prefix.field}} в строке row."""
    import re
    pat = re.compile(r"\{\{" + re.escape(prefix) + r"\.(\w+)\}\}")
    cols = {}
    for cell in ws[row]:
        if isinstance(cell.value, str):
            m = pat.fullmatch(cell.value.strip())
            if m:
                cols[m.group(1)] = cell.column_letter
    return cols


def _find_token_cell(ws, name):
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.strip() == "{{" + name + "}}":
                return cell.coordinate
    return None


def _tg_join(full, key):
    t = full.get("targeting") or {}
    vals = t.get(key) or []
    vals = [str(v) for v in (vals if isinstance(vals, list) else [vals]) if v not in (None, "")]
    return ", ".join(vals) if vals else "—"


def _row_formula_ctx(row, full, C, R):
    """Значения строки размещения: входные — числами (редактируемые), производные — Excel-формулами
    (НДС/итоги/прогноз пересчитываются в файле). Формулы ссылаются на колонки C[field] строки R."""
    VAT = _vat_frac(full)   # ставка ПЛАНА
    def n(x):
        # Пусто остаётся пустым, «0,8» становится числом (mp_row.num, десятичная запятая).
        return None if x in (None, "") else mp_row.num(x, default=None)
    model = row.get("model") or ""
    disc = row.get("discount") or 0
    fc = row.get("forecast") or {}
    v = str(VAT)
    ctx = {
        "r.place": "SIMB-AD", "r.position": row.get("position"), "r.geo": full.get("geo") or "—",
        "r.format": row.get("format"), "r.device": _MP_INV.get(row.get("inventory") or "cross", "Кросс-девайс"),
        "r.rotation": "Динамика", "r.model": model, "r.volume": row.get("volume") or 0,
        "r.unit_name": _MP_UNIT.get((model or "").strip().upper(), "—"),
        # Период строки, если он у неё свой: на листе «Годовой МП» строки разных
        # месяцев лежат вперемешку, и период шапки (год) их бы не различал.
        "r.period": row.get("period") or full.get("period"), "r.season": 1,
        "r.unit_price": row.get("unit_price") or 0, "r.disc_pct": mp_row.rub(disc * 100),
        "r.freq": n(fc.get("freq")), "r.ctr": n(fc.get("ctr")), "r.cr": n(fc.get("cr")),
        "r.price": n(fc.get("price")), "r.sov": n(fc.get("sov")),
        # производные — формулы (KeyError → фолбэк на числа в вызывающем коде)
        "r.net_nodisc": f'=IF({C["model"]}{R}="CPM",{C["volume"]}{R}*{C["unit_price"]}{R}/1000,{C["volume"]}{R}*{C["unit_price"]}{R})',
        "r.disc_rub": f'={C["net_nodisc"]}{R}*{C["disc_pct"]}{R}/100',
        "r.net": f'={C["net_nodisc"]}{R}-{C["disc_rub"]}{R}',
        "r.vat": f'={C["net"]}{R}*{v}',
        "r.gross": f'={C["net"]}{R}+{C["vat"]}{R}',
        # Показы: у CPM это тот же объём (живая формула — правка объёма в книге
        # пересчитает прогноз), у остальных моделей объём это штуки или клики, и
        # показы приходят числом из ручного ввода аккаунта.
        # У CPC куплены КЛИКИ (они в объёме), а показы выводятся из них через CTR —
        # живой формулой, чтобы правка CTR в книге пересчитала и показы, и CPM.
        "r.imp": (f'={C["volume"]}{R}' if _is_cpm(model)
                  else (f'=IF({C["ctr"]}{R}>0,{C["volume"]}{R}/{C["ctr"]}{R}*100,"")' if mp_row.is_cpc(model)
                        else (mp_row.row_imp(model, row.get("volume"), fc) or ""))),
        "r.reach": f'=IF({C["freq"]}{R}>0,{C["imp"]}{R}/{C["freq"]}{R},"")',
        "r.clicks": (f'={C["volume"]}{R}' if mp_row.is_cpc(model)
                     else f'={C["imp"]}{R}*{C["ctr"]}{R}/100'),
        "r.cpm": f'=IF({C["imp"]}{R}>0,{C["net"]}{R}/{C["imp"]}{R}*1000,"")',
        "r.cpc": f'=IF({C["clicks"]}{R}>0,{C["net"]}{R}/{C["clicks"]}{R},"")',
        "r.cpu": f'=IF(AND({C["freq"]}{R}>0,{C["imp"]}{R}>0),{C["net"]}{R}*{C["freq"]}{R}/{C["imp"]}{R},"")',
        "r.checks": f'={C["clicks"]}{R}*{C["cr"]}{R}/100',
        "r.cpo": f'=IF({C["checks"]}{R}>0,{C["net"]}{R}/{C["checks"]}{R},"")',
        "r.revenue": f'={C["checks"]}{R}*{C["price"]}{R}',
        "r.roi": f'=IF(AND({C["gross"]}{R}>0,{C["revenue"]}{R}>0),({C["revenue"]}{R}-{C["gross"]}{R})/{C["gross"]}{R},"")',
    }
    return ctx


def _extra_formula_ctx(e, C, R, full=None):
    VAT = _vat_frac(full)   # ставка ПЛАНА
    price, total = e.get("price") or 0, e.get("total") or 0
    disc_pct = mp_row.rub((1 - total / price) * 100) if price else 0
    v = str(VAT)
    return {
        "e.place": "SIMB-AD", "e.name": e.get("name"), "e.volume": 1, "e.unit_name": "—",
        "e.period": e.get("period") or "—", "e.season": 1, "e.unit_price": price, "e.disc_pct": disc_pct,
        "e.net_nodisc": f'={C["unit_price"]}{R}',
        "e.disc_rub": f'={C["net_nodisc"]}{R}*{C["disc_pct"]}{R}/100',
        "e.total": f'={C["net_nodisc"]}{R}-{C["disc_rub"]}{R}',
        "e.vat": f'={C["total"]}{R}*{v}',
        "e.gross": f'={C["total"]}{R}+{C["vat"]}{R}',
    }


def _fill_block(ws, src, prefix, items, ctx_fn, fallback_fn):
    """Клонировать строку-образец src под len(items), заполнить каждую (формулы/значения).

    Элемент вида {"_band": "Название"} — не размещение, а полоса-разделитель (годовая
    выгрузка отбивает ею бренды). Элемент {"_subtotal": "Название"} — строка подытога,
    её формулы проставляет вызывающий код (он знает границы своих групп). Токены такой
    строки гасятся, а сама строка попадает в список служебных для оформления.

    Возвращает (первая_строка, последняя_строка, {field: колонка}, [(строка, элемент)]).
    Служебные строки числовых значений не несут, поэтому =СУММ по диапазону блока их не
    видит — но подытог, заполненный позже, УЖЕ виден: см. `sum_rows` в render_mp_sheet."""
    maxc = ws.max_column
    cols = _token_cols(ws, src, prefix)
    n = len(items)
    if n == 0:
        for c in range(1, maxc + 1):
            _sub_cell(ws.cell(src, c), {})   # пусто — гасим токены образца
        return src, src, cols, []
    if n > 1:
        _clone_below(ws, src, n - 1)
    specials = []
    for i, it in enumerate(items):
        R = src + i
        if isinstance(it, dict) and (it.get("_band") or it.get("_subtotal")):
            for c in range(1, maxc + 1):
                _sub_cell(ws.cell(R, c), {})
            specials.append((R, it))
            continue
        try:
            ctx = ctx_fn(it, cols, R)
        except KeyError:
            ctx = fallback_fn(it)            # нет нужной колонки в шаблоне → числа
        for c in range(1, maxc + 1):
            _sub_cell(ws.cell(R, c), ctx)
    return src, src + n - 1, cols, specials


# Полоса-разделитель бренда на месячном листе годовой выгрузки: цвета из макета
# сводной (navy-tint-200 / navy-700), чтобы месячные листы читались одной семьёй.
BAND_FILL, BAND_TEXT = "DFE4F0", "14265E"


def _style_bands(ws, bands, cols):
    """Оформить строки-полосы: объединить по ширине блока, подписать бренд."""
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import column_index_from_string
    if not bands or not cols:
        return
    idx = [column_index_from_string(c) for c in cols.values()]
    c1, c2 = min(idx), max(idx)
    for r, text in bands:
        # В строке-образце шаблона уже есть свои объединения (название позиции растянуто
        # на несколько колонок), и они клонируются вместе с ней. Наложить поверх ещё одно
        # нельзя: пересекающиеся объединения Excel считает повреждением файла и «чинит»
        # его, выкидывая их при открытии. Снимаем прежние по этой строке.
        for mr in list(ws.merged_cells.ranges):
            if mr.min_row <= r <= mr.max_row and not (mr.max_col < c1 or mr.min_col > c2):
                ws.unmerge_cells(str(mr))
        ws.merge_cells(start_row=r, end_row=r, start_column=c1, end_column=c2)
        cell = ws.cell(r, c1)
        cell.value = text
        cell.font = Font(name="Arial", size=10, bold=True, color=BAND_TEXT)
        cell.fill = PatternFill("solid", fgColor=BAND_FILL)
        cell.alignment = Alignment(horizontal="left", vertical="center")


def subtotal_formulas(cols, tcol, ranges):
    """Формулы строки-подытога: {колонка: =СУММ по своим строкам}.

    Пишутся в ячейки НАПРЯМУЮ, а не через _sub_cell: служебная строка приходит из
    _fill_block с уже погашенными токенами, подставлять в неё нечего.

    `ranges` — список диапазонов (a, b) либо одиночных номеров строк. Одиночные нужны
    верхним уровням: подытог бренда суммирует строки-подытоги месяцев, а не данные,
    иначе месяц и его итог сложились бы дважды."""
    parts = [x if isinstance(x, (tuple, list)) else (x, x) for x in ranges]
    out = {}
    for f, tc in tcol.items():
        col = cols.get(f, tc)
        out[col] = "=SUM(" + ",".join(
            f"{col}{a}:{col}{b}" if a != b else f"{col}{a}" for a, b in parts) + ")"
    return out


def cpm_volume_total(model_col, volume_col, first, last):
    """Формула «Объём размещения» в строке ИТОГО — только CPM-показы.
    У CPC в объёме клики, у Фикса/Пакета — штуки; складывать их с показами нельзя.
    Если CPM-строк нет, пусто (а не ложный ноль). Строки-полосы/подытоги модель не
    заполняют — SUMIF/COUNTIF их игнорируют."""
    return (f'=IF(COUNTIF({model_col}{first}:{model_col}{last},"CPM")>0,'
            f'SUMIF({model_col}{first}:{model_col}{last},"CPM",'
            f'{volume_col}{first}:{volume_col}{last}),"")')


def render_mp_sheet(ws, full, rows=None, extras=None, row_hook=None):
    """Заполнить ОДИН лист-шаблон МП данными плана.

    Вынесено из _render_from_template, чтобы годовая выгрузка могла отрендерить этим же
    кодом двенадцать месячных листов в одной книге: месячный лист годовой выгрузки —
    это тот же МП, только строки собраны по всем брендам и отбиты полосами.
    rows/extras можно передать явно (полосы = элементы {"_band": ...}).
    Подпись колонки НДС в шаблоне переписывается под ставку плана (`vat_label`).
    row_hook(ws, cols, tcol, first, last, specials) вызывается после заливки блока
    размещений — им лист «Годовой МП» проставляет свои подытоги. Если хук вернул список
    строк, ИТОГО суммирует ИХ, а не весь диапазон: иначе подытоги, попавшие внутрь
    диапазона, удвоили бы годовую сумму."""
    label = vat_label(full)
    for row in ws.iter_rows():
        for cell in row:
            if cell.value == TEMPLATE_VAT_LABEL:
                cell.value = label
    rows = full["rows"] if rows is None else rows
    extras = full["extras"] if extras is None else extras

    net_cell = _find_token_cell(ws, "total_net")
    gross_cell = _find_token_cell(ws, "total_gross")

    # Размещения + строка ИТОГО (t.*) = СУММ по колонкам.
    src_r = _find_token_row(ws, "{{r.")
    t_map = {}
    if src_r:
        tcol = _token_cols(ws, src_r + 1, "t")   # колонки итоговой строки (до сдвига)
        first, last, rcol, specials = _fill_block(ws, src_r,
                                                  "r", rows,
                                                  lambda it, C, R: _row_formula_ctx(it, full, C, R),
                                                  lambda it: _row_ctx(it, full))
        _style_bands(ws, [(R, it["_band"]) for R, it in specials if it.get("_band")], rcol)
        sum_rows = row_hook(ws, rcol, tcol, first, last, specials) if row_hook else None
        tot_row = last + 1
        if sum_rows:
            tctx = {f"t.{f}": "=SUM(" + ",".join(f"{rcol.get(f, col)}{r}" for r in sum_rows) + ")"
                    for f, col in tcol.items()}
        else:
            tctx = {f"t.{f}": f"=SUM({rcol.get(f, col)}{first}:{rcol.get(f, col)}{last})" for f, col in tcol.items()}
        # «Объём размещения» в ИТОГО — только CPM-показы: у CPC в объёме КЛИКИ,
        # у Фикса/Пакета — штуки; складывать их с показами нельзя. Для «Годового МП»
        # SUMIF по колонке модели сам отбирает CPM-строки (полосы/подытоги модель не
        # заполняют), поэтому итог не двоится и не смешивает единицы. Если CPM-строк
        # нет — пусто, а не ложный ноль.
        if "volume" in tcol and rcol.get("volume") and rcol.get("model"):
            vc, mc = rcol["volume"], rcol["model"]
            tctx["t.volume"] = cpm_volume_total(mc, vc, first, last)
        for c in range(1, ws.max_column + 1):
            _sub_cell(ws.cell(tot_row, c), tctx)
        t_map = {"net": f'{rcol.get("net", "Q")}{tot_row}', "gross": f'{rcol.get("gross", "S")}{tot_row}'}

    # Доп.услуги + строка ИТОГО (te.*) — образец ищем заново (строки сдвинулись).
    src_e = _find_token_row(ws, "{{e.")
    te_map = {}
    if src_e:
        tecol = _token_cols(ws, src_e + 1, "te")
        efirst, elast, ecol, especials = _fill_block(ws, src_e,
                                                     "e", extras,
                                                     lambda it, C, R: _extra_formula_ctx(it, C, R, full),
                                                     lambda it: _extra_ctx(it, full))
        _style_bands(ws, [(R, it["_band"]) for R, it in especials if it.get("_band")], ecol)
        etot_row = elast + 1
        tectx = {f"te.{f}": f"=SUM({ecol.get(f, col)}{efirst}:{ecol.get(f, col)}{elast})" for f, col in tecol.items()}
        for c in range(1, ws.max_column + 1):
            _sub_cell(ws.cell(etot_row, c), tectx)
        te_map = {"total": f'{ecol.get("total", "Q")}{etot_row}', "gross": f'{ecol.get("gross", "S")}{etot_row}'}

    # Итого-блок = формулы (размещения + доп.услуги).
    net_f = "=" + t_map.get("net", "0") + (("+" + te_map["total"]) if (te_map and extras) else "")
    gross_f = "=" + t_map.get("gross", "0") + (("+" + te_map["gross"]) if (te_map and extras) else "")
    vat_f = f"={gross_cell}-{net_cell}" if (net_cell and gross_cell) else 0

    adv, brand, agency = full.get("advertiser"), full.get("brand"), full.get("agency")

    def d(x):
        return x.strftime("%d.%m.%Y") if hasattr(x, "strftime") else (str(x) if x else "")

    created = d(full.get("created_at")) or date.today().strftime("%d.%m.%Y")
    ca = _mp_targeting_text(full.get("targeting"))
    g = {
        "agency": agency or "—", "advertiser": adv or "—", "brand": brand or "—",
        "title": full.get("title") or "—", "period": full.get("period") or "—",
        "date": created, "date_from": d(full.get("date_from")) or "—", "date_to": d(full.get("date_to")) or "—",
        "mp_title": f"Медиаплан · {adv or '—'}" + (f" | {brand}" if brand else ""),
        # В конце подзаголовка — код сделки, к которой прикреплён МП, через вертикальный
        # разделитель: по выгрузке видно, к какой сделке она относится. Нет привязки — нет хвоста.
        "mp_subtitle": (f"SIMB-AD · {agency or adv or '—'} · от {created} · МП актуален 14 дней"
                        + (f" | {full['deal_code']}" if full.get("deal_code") else "")),
        "geo": full.get("geo") or "—", "ca": ca or "—",
        "tg_geo": full.get("geo") or "—", "tg_audience": _tg_join(full, "audience"),
        "tg_buys": _tg_join(full, "buys"), "tg_interests": _tg_join(full, "interests"),
        "tg_behavior": _tg_join(full, "behavior"), "tg_competitors": _tg_join(full, "competitors"),
        "total_net": net_f, "total_gross": gross_f, "total_vat": vat_f,
    }
    g.update(full.get("head_override") or {})   # годовая выгрузка правит шапку (бренд, подзаголовок)
    logo_coord = _find_token_cell(ws, "logo")   # до подстановки: {{logo}} очистится в проходе ниже
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and "{{" in cell.value:
                _sub_cell(cell, g)
    _insert_logo(ws, logo_coord)
    return ws


def _render_from_template(full, p, path):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ws = wb["МП"] if "МП" in wb.sheetnames else wb.active
    render_mp_sheet(ws, full)
    try:
        wb.calculation.fullCalcOnLoad = True   # Excel пересчитает формулы при открытии
    except Exception:
        pass
    return wb


@router.get("/{plan_id}/export.xlsx")
def export_xlsx(plan_id: int, db: Session = Depends(get_db), current_user: User = Depends(MP_REG_VIEW)):
    p = db.query(SalesMediaPlan).filter(SalesMediaPlan.id == plan_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Медиаплан не найден")
    _guard_owned(db, p, current_user, "media_plans")
    full = _plan_full(db, p, _names(db))
    tpl = os.path.abspath(TEMPLATE_PATH)
    wb = _render_from_template(full, p, tpl) if os.path.exists(tpl) else _wb_programmatic(full, p)
    buf = BytesIO()
    from app.xlsx_safe import save_workbook   # формулы только наши (аудит, 1.L7)
    save_workbook(wb, buf)
    buf.seek(0)
    fname = f"MP_{plan_id}_v{p.version}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})
