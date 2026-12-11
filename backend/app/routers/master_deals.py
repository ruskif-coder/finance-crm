# -*- coding: utf-8 -*-
"""Мастер-сделки (владелец 15.10.2026): развилка «Отправить в ДО», конструктор закрытия, реестр, статусы, выставление, сканы.
Здесь только ручки: разбор запроса, область видимости, журнал. Логика — пакет `app/master_deal` (scope, registry, view, files,
status, issue, deal_stages, …). Пишущие ручки берут пакет через `_master_rw`: все сделки пакета в области пользователя и строка
пакета заблокирована до коммита (аудит 20.10: иначе запись проходила, а ответ был 403; две параллельные отметки шли обе)."""
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, constr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import log_action
from app.database import get_db
from app.master_deal import deal_stages as DST
from app.master_deal import files as FL
from app.master_deal import registry as RG
from app.master_deal import scope as SC
from app.master_deal import service as MS
from app.master_deal import start as SP
from app.master_deal import status as MST
from app.master_deal import to_annex as TA
from app.master_deal import view as VW
from app.notify import closing as CN
from app.models import User
from app.permissions import require_permission
from app.routers.final_recon import _deal

router = APIRouter()

# Своё право с 19.10.2026 (`master_deals`: нет / просмотр / редактирование) — реестр в «Финансах» и карточка пакета.
# Область видимости — от реестра сделок: «свои» видят пакеты, где есть их сделка.
MD_VIEW = require_permission("master_deals", "view")
MD_EDIT = require_permission("master_deals", "edit")
MD_SIGN = require_permission("master_deals_sign", "edit")           # отметки подписи и отправка — финансы (04.12.2026)
MD_SIGN_VIEW = require_permission("master_deals_sign", "view")
MD_REVERT = require_permission("master_deals_revert", "edit")      # возврат стадии (12.11.2026)


# ── пакет и область ───────────────────────────────────────────────────────────────────────────────

def _master(db: Session, code: str, user, *, lock: bool = False):
    from app.master_deal.models import MasterDeal
    q = db.query(MasterDeal).filter(MasterDeal.code == code)
    m = (q.with_for_update() if lock else q).first()
    if not m:
        raise HTTPException(404, "Мастер-сделка не найдена")
    if not SC.in_scope(db, m, SC.own_reps(db, user)):
        raise HTTPException(403, "Мастер-сделка вне вашей зоны видимости")
    return m


def _scope_all(db: Session, m, user) -> list:
    """Сделки пакета; каждая — в области видимости пользователя (как карточка сделки)."""
    from app.master_deal.models import MasterDealItem
    ids = [i.deal_id for i in db.query(MasterDealItem).filter(MasterDealItem.master_deal_id == m.id).order_by(MasterDealItem.id)]
    return [_deal(db, i, user) for i in ids]


def _master_ro(db: Session, code: str, user):
    """Пакет для чтения его документов (архив, сканы): та же область, что у карточки — ВСЕ сделки пакета свои (ревью 21.10.2026).
    Одной своей сделки мало: в архиве и сканах лежат ДС и суммы чужих сделок того же пакета."""
    m = _master(db, code, user)
    _scope_all(db, m, user)
    return m


def _master_rw(db: Session, code: str, user):
    """Пакет для записи: заблокирован и ВСЕ его сделки в области пользователя — проверка до записи, не после."""
    m = _master(db, code, user, lock=True)
    _scope_all(db, m, user)
    return m


def _view(db: Session, m, user) -> dict:
    return VW.card(db, m, user, _scope_all(db, m, user))


def _err(e: MS.MasterError):
    raise HTTPException(e.status, e.message)


def _done(db: Session, user, m, action: str, details: str, **extra) -> dict:
    db.commit()
    log_action(db, user, action, "master_deal", m.id, f"{m.code}: {details}")
    return {**extra, **_view(db, m, user)} if extra else _view(db, m, user)


# ── развилка «Отправить в ДО» ─────────────────────────────────────────────────────────────────────

class SendIn(BaseModel):
    target: str                       # new | join | existing
    master_id: Optional[int] = None
    with_deals: List[int] = []        # доп. сделки того же договора и месяца — в тот же пакет сразу


@router.get("/deal/{deal_id}/fork")
def deal_fork(deal_id: int, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """Что показать в модалке «Отправить в ДО»: уже в пакете / открытые пакеты того же договора и месяца / почему нельзя."""
    from app.master_deal import scope as SC
    return MS.fork(db, _deal(db, deal_id, user), SC.own_reps(db, user))


@router.post("/deal/{deal_id}/start")
def deal_start(deal_id: int, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«Создать» ДС в карточке сделки (02.11.2026): пакет со стартовым ДС — одна сделка, раскладка по МП. Повторное нажатие
    ведёт в тот же пакет. Отказ — почему нельзя (стадия, доходный договор, период)."""
    d = _deal(db, deal_id, user)
    _lock_deals(db, [d.id])
    existed = MS.item_of(db, d.id) is not None
    try:
        m = SP.start(db, d, user)
    except MS.MasterError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    db.commit()
    if not existed:
        log_action(db, user, "master_deal_start", "sales_deal", d.id, f"{d.code}: ДС на старте — мастер-сделка {m.code}")
    return {"code": m.code}


def _lock_deals(db: Session, ids) -> None:
    """Сделки «Отправить в ДО» — под замком строк, по возрастанию id (один порядок — без взаимной блокировки): второе нажатие
    из соседней вкладки ждёт первое и видит, что сделка уже в пакете (аудит 21.10.2026, D5)."""
    from app.sales.models import SalesDeal
    db.query(SalesDeal.id).filter(SalesDeal.id.in_(sorted(set(ids)))).order_by(SalesDeal.id).with_for_update().all()


@router.put("/deal/{deal_id}/send")
def deal_send(deal_id: int, payload: SendIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    from sqlalchemy.exc import IntegrityError
    d = _deal(db, deal_id, user)
    extra = [_deal(db, i, user) for i in dict.fromkeys(payload.with_deals) if i != deal_id]
    _lock_deals(db, [d.id] + [x.id for x in extra])
    try:
        out = MS.send_with(db, d, extra, user, target=payload.target, master_id=payload.master_id)
    except MS.MasterError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Сделку уже отправили в ДО — обновите экран")
    db.commit()
    where = {"new": "своё ДС", "join": "в мастер-сделку"}.get(payload.target, "мастер-сделка")
    log_action(db, user, "deal_send_to_do", "sales_deal", d.id,
               f"{d.code}: «Отправить в ДО» — {where} {out['master']['code']}" + (f", вместе с {', '.join(out['added'])}" if out.get("added") else "")
               + (f", стадия «{out['moved_to']}»" if out["moved_to"] else ""))
    return out


# ── реестр и карточка ─────────────────────────────────────────────────────────────────────────────

@router.get("/registry/list")
def master_registry(db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    return {"rows": RG.rows(db, user), "statuses": list(MST.STATUSES), "hidden": list(MST.HIDDEN)}


@router.get("/count")
def master_count(db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """Сколько пакетов стоит в «выставление» — только число, для счётчика в меню (24.11.2026).

    Тот же отбор, что у вкладки «выставление» реестра: область «свои». Поэтому цифра на иконке и строки
    на экране не расходятся. Объявлено ВЫШЕ `/{code}`: иначе FastAPI отдал бы «count» карточке как код пакета."""
    return {"waiting": RG.count_status(db, user, MST.ISSUE)}


@router.get("/edo-log")
def master_edo_log(limit: int = 500, only_errors: bool = False, deal: Optional[str] = None,
                   db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """Лог Диадока для шапки мастер-сделок: сообщения, события синхронизации и заявки."""
    from app.traffic import logs
    lim = None if int(limit) <= 0 else int(limit)
    return {"system": "edo", "rows": logs.edo_rows(db, lim, only_errors, (deal or "").strip() or None)}


@router.get("/{code}")
def master_view(code: str, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """Карточка пакета: шапка и сделки, раскладка, номера ДС договора, документы, выставление, «что нужно сейчас».
    Черновые ДС пакета подтягивают строки из сделок (06.11.2026) — правка МП после «Создать ДС» видна сразу."""
    from app.master_deal import sync_rows as SR
    m = _master(db, code, user)
    SR.on_open(db, m, user)
    return _view(db, m, user)


class TakeDsIn(BaseModel):
    annex_id: int


@router.post("/{code}/take-ds")
def master_take_ds(code: str, payload: TakeDsIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Взять в пакет осиротевший ДС (пакет расформирован, 03.12.2026): документом — если состав совпал, иначе номером —
    если ДС не подписан (старый документ аннулируется, номер уходит новому ДС)."""
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    try:
        out = PK.take_ds(db, m, payload.annex_id, user)
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    what = (f"взят документ ДС № {out['no']}" if out["mode"] == "document"
            else f"взят номер ДС № {out['no']} (старый ДС аннулирован)")
    return _done(db, user, m, "master_deal_take_ds", what)


class RebuildIn(BaseModel):
    deal_ids: List[int]
    reason: constr(max_length=500)


@router.post("/{code}/rebuild")
def master_rebuild(code: str, payload: RebuildIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«Пересобрать пакет» (03.12.2026, Д3): админ меняет состав сделок, ДС пересобираются с теми же номерами и датами.
    Осознанное исключение: подписанный документ меняет содержимое — поэтому причина обязательна и всё в журнале."""
    if getattr(getattr(user, "role", None), "key", None) != "admin":
        raise HTTPException(403, "Пересобрать пакет может только администратор")
    from app.master_deal import rebuild as RB
    m = _master_rw(db, code, user)
    try:
        out = RB.rebuild(db, m, payload.deal_ids, payload.reason, user)
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    nums = ", ".join(f"№ {x['no']}" for x in out["annexes"] if x.get("no") is not None) or "черновики"
    return _done(db, user, m, "master_deal_rebuild",
                 f"состав: {', '.join(out['deals'])}; ДС: {nums}; причина: {payload.reason.strip()}")


@router.post("/{code}/disband")
def master_disband(code: str, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«Расформировать пакет» (03.12.2026): пустой черновик убирается из реестра, подтверждённые ДС остаются
    документами договора с пометкой «расформирован» (номер не освобождается — он в документе). Только администратор:
    действие необратимое."""
    if getattr(getattr(user, "role", None), "key", None) != "admin":
        raise HTTPException(403, "Расформировать пакет может только администратор")
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    try:
        out = PK.disband(db, m)
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    db.commit()
    nums = ", ".join(f"№ {x['no']}" for x in out["detached"] if x["no"] is not None)
    det = f"; ДС остались без пакета: {nums}" if nums else ""
    dr = f"; удалено черновиков ДС: {out['drafts']}" if out["drafts"] else ""
    log_action(db, user, "master_deal_disband", "master_deal", out["id"], f"{out['code']}: пакет расформирован{det}{dr}")
    return {"ok": True, "code": out["code"], "detached": out["detached"], "drafts": out["drafts"]}


@router.get("/{code}/efficiency")
def master_efficiency(code: str, db: Session = Depends(get_db),
                      user: User = Depends(require_permission("master_deals_finance", "view"))):
    """Эффективность пакета отдельно — для тех, у кого есть право «Эффективность мастер-сделок»."""
    from app.master_deal import efficiency as EF
    from app.master_deal import scope as SC
    m = _master(db, code, user)
    deals = _scope_all(db, m, user)
    eff = EF.of_master(db, deals)
    return EF.with_full(db, deals, eff) if SC.can_special(db, user) else eff


# ── статус ────────────────────────────────────────────────────────────────────────────────────────

class StatusIn(BaseModel):
    to: str


@router.post("/{code}/status")
def master_status(code: str, payload: StatusIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Ручной шаг статуса: вперёд — у кого есть редактирование, назад на шаг — мастер или админ."""
    m = _master_rw(db, code, user)
    was = m.status
    try:
        MST.move(db, m, payload.to, user)
    except MST.StatusError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    moved = DST.journal_tail(DST.follow(db, m, was, user), m.status)
    CN.status_changed(db, m, was, user)
    return _done(db, user, m, "master_deal_status", f"статус «{was}» → «{MST.label(db, m)}»{moved}")


# ── раскладка и ДС ────────────────────────────────────────────────────────────────────────────────

class SettingsIn(BaseModel):
    addons_mode: Optional[str] = None            # separate | together | fold
    bonus_addons: Optional[str] = None          # zero | hide
    ds_by_brand: Optional[bool] = None
    ds_by_service: Optional[bool] = None
    upd_by_brand: Optional[bool] = None
    upd_by_service: Optional[bool] = None
    moved: Optional[List[str]] = None            # id строк-допов, перенесённых в основной ДС


class StartNoIn(BaseModel):
    no: int
    # Вид документа по договору — «приложение» | «дс» (владелец 31.10.2026). Выбирается здесь, при первой сборке, вместе
    # со стартовым номером, и фиксируется в договоре; дальше менять — только администратор (`doc_kind.assign`).
    # Не прислан — вид не трогаем.
    annex_word: Optional[str] = None


class AddDealIn(BaseModel):
    deal_id: int


class BasisIn(BaseModel):
    text: Optional[str] = None       # пусто — вернуть текст по умолчанию


@router.post("/{code}/preview")
def master_preview(code: str, payload: SettingsIn, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """Предпросмотр черновика раскладки — тот же серверный расчёт, ничего не пишет."""
    from app.master_deal import layout as LY
    m = _master(db, code, user)
    _scope_all(db, m, user)
    return LY.layout(db, m, payload.dict(exclude_none=True))


@router.put("/{code}/settings")
def master_settings(code: str, payload: SettingsIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    try:
        PK.save_settings(db, m, payload.dict(exclude_none=True), user)
    except MS.MasterError as e:
        _err(e)
    return _done(db, user, m, "master_deal_settings",
                 "раскладка сохранена — " + ", ".join(f"{k}={v}" for k, v in payload.dict(exclude_none=True).items()))


@router.get("/{code}/start-no/check")
def master_start_no_check(code: str, no: int, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    from app.master_deal import package as PK
    return PK.check_start_no(db, _master(db, code, user), no)


@router.put("/{code}/start-no")
def master_start_no(code: str, payload: StartNoIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    try:
        PK.set_start_no(db, m, payload.no, user)
    except MS.MasterError as e:
        _err(e)
    note = f"последний ДС по договору — № {payload.no}"
    if payload.annex_word is not None:
        from app.annex_tpl import doc_kind as DK
        from app.models import Contract
        c = db.get(Contract, m.contract_id)
        try:
            word = DK.assign(c, payload.annex_word, user)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        note += f"; вид документа — {DK.forms(word)['ui'] if word else 'не выбран'}"
    return _done(db, user, m, "master_deal_start_no", note)


@router.post("/{code}/deals")
def master_add_deal(code: str, payload: AddDealIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    d = _deal(db, payload.deal_id, user)
    was_start = bool(m.issued_at_start)
    try:
        PK.add_deal(db, m, d, user)
    except MS.MasterError as e:
        _err(e)
    tail = "" if not (was_start and not m.issued_at_start) else " · стартовый пакет стал закрывающим: ДС на старте по нему не выпускается"
    return _done(db, user, m, "master_deal_deals", f"+ {d.code}{tail}")


@router.delete("/{code}/deals/{deal_id}")
def master_remove_deal(code: str, deal_id: int, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    from app.master_deal import package as PK
    m = _master_rw(db, code, user)
    d = _deal(db, deal_id, user)
    try:
        PK.remove_deal(db, m, deal_id)
    except MS.MasterError as e:
        _err(e)
    return _done(db, user, m, "master_deal_deals", f"× {d.code}")


@router.post("/{code}/to-annex")
def master_to_annex(code: str, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«В конструктор ДС →»: черновики ДС пакета из сохранённой раскладки (строки — снимком), распределение по сделкам, комплекты УПД."""
    m = _master_rw(db, code, user)
    try:
        made = TA.create(db, m, user)
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    CN.ds_created(db, m, [x["number"] for x in made], user)
    return _done(db, user, m, "master_deal_to_annex", "ДС пакета созданы — " + ", ".join(x["number"] for x in made), annexes=made)


@router.post("/{code}/revert")
def master_revert(code: str, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«Вернуть в раскладку»: удалить черновики ДС пакета — пока ни один не подтверждён и по ним нет заявок юристу.
    Сверка сделок пакета при этом размораживается (03.12.2026): пакет соберётся заново, значит и цифры — заново."""
    m = _master_rw(db, code, user)
    reopened: list = []
    try:
        n = TA.revert(db, m, user, report=reopened)
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    tail = f"; сверка заново: {', '.join(reopened)}" if reopened else ""
    return _done(db, user, m, "master_deal_revert", f"возврат в раскладку, удалено черновиков ДС: {n}{tail}")


# ── возврат стадии и «Обновить из сделки» (владелец 12.11.2026) ─────────────────────────────────────

class BackIn(BaseModel):
    to: constr(max_length=20)
    reason: constr(max_length=500)


@router.post("/{code}/back", dependencies=[Depends(MD_EDIT)])     # правка пакета И право «возврат стадии»
def master_back(code: str, payload: BackIn, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """Вернуть пакет на более раннюю стадию с причиной: «ждём 1С» — комплекты снова у бухгалтера, «согласование» — ДС
    пересобираются. Бухгалтеру и аккаунту — уведомление почтой и в телеграм."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    try:
        out = RV.revert(db, m, payload.to, user, payload.reason)
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    CN.reverted(db, m, out["was"], payload.reason.strip(), out, user)
    moved = DST.journal_tail(out["deals"], MST.ISSUE if m.status not in DST.STAGE else m.status)
    lost = (f"; ответ 1С снят с комплектов: {out['in_1c']}" if out["in_1c"] else "") + (f"; ДС на пересборку: {out['ds']}" if out["ds"] else "")
    return _done(db, user, m, "master_deal_back", f"возврат «{out['was']}» → «{m.status}»: {payload.reason.strip()}{lost}{moved}")


@router.get("/{code}/refresh/preview")
def master_refresh_preview(code: str, db: Session = Depends(get_db), user: User = Depends(MD_VIEW),
                           _e: User = Depends(MD_EDIT)):     # GET — с правом просмотра, но пересобирать вхолостую может только правящий
    """Что перепишет «Обновить из сделки» — «было → станет» по ДС и комплектам (владелец 17.11.2026), ничего не сохраняя."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    try:
        out = RV.preview(db, m, user)
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    db.rollback()
    return {**out, "may_back": RV.ST.AGREE in RV.targets(db, m) and _may_revert(db, user)}


class RefreshIn(BaseModel):
    reason: Optional[constr(max_length=500)] = None     # пакет не на «согласовании» — вернуть туда с этой причиной


def _may_revert(db: Session, user) -> bool:
    from app.permissions import get_permissions_for_user
    return bool((get_permissions_for_user(db, user).get("master_deals_revert") or {}).get("edit"))


@router.post("/{code}/refresh")
def master_refresh(code: str, payload: Optional[RefreshIn] = None, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«Обновить из сделки»: ДС и комплекты пакета по текущим данным, номера и даты прежние. Пакет дальше «согласования» —
    сначала возврат туда (право «возврат стадии», причина обязательна): ДС снова на подпись, комплекты снова у бухгалтера."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    back = None
    try:
        if not RV.may_refresh(m):
            raise RV.RevertError(409, RV.refresh_refusal(m))
        if m.status != RV.ST.AGREE:
            if not _may_revert(db, user):
                raise RV.RevertError(403, "Пакет дальше «согласования» — вернуть его туда может роль с правом «возврат стадии»")
            back = RV.revert(db, m, RV.ST.AGREE, user, (payload.reason if payload else None) or "")
        out = RV.refresh(db, m, user)
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    if back:
        reason = payload.reason.strip()
        CN.reverted(db, m, back["was"], reason, back, user)
        log_action(db, user, "master_deal_back", "master_deal", m.id,
                   f"{m.code}: возврат «{back['was']}» → «{m.status}» для обновления из сделки: {reason}")
    return _done(db, user, m, "master_deal_refresh", "обновлено из сделки — " + ", ".join(out["ds"]))


@router.post("/{code}/agreed")
def master_agreed(code: str, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """«ДС проверены → в 1С»: после возврата на «согласование» ДС уже с номерами — пакет идёт к бухгалтеру."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    was = m.status
    try:
        RV.agreed(db, m, user)
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    if m.status != was:
        CN.status_changed(db, m, was, user)
    return _done(db, user, m, "master_deal_status", f"ДС проверены — «{was}» → «{m.status}»")


@router.post("/{code}/confirm-ds")
def master_confirm_ds(code: str, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Подтвердить ДС пакета одним действием (основной, затем допы) тем же путём, что кнопка в конструкторе ДС, но одной транзакцией:
    отказ по любому — ни один номер не занят."""
    from app.routers import annexes as AX
    from app.sales.models import SalesAnnex
    m = _master_rw(db, code, user)
    drafts = (db.query(SalesAnnex).filter(SalesAnnex.master_deal_id == m.id, SalesAnnex.no.is_(None))
              .order_by(SalesAnnex.sub_no.isnot(None), SalesAnnex.id).all())
    if not drafts:
        raise HTTPException(409, "Неподтверждённых ДС в пакете нет")
    was = m.status
    # Атомарно (владелец 21.10.2026: до релиза): все ДС пакета подтверждаются в ОДНОЙ транзакции — основной, затем допы (номер допов
    # берётся от основного, записанного `flush` в этой же транзакции). Отказ по любому — откат всего: ни один номер не занят.
    def work():
        out = []
        for a in drafts:
            AX.confirm_one(db, a, AX.ConfirmIn(), user)
            db.flush()                                 # сессии без autoflush: номер основного ДС должен быть виден ДС допов
            out.append(a)
        db.flush()
        TA.after_confirm(db, m, user)                  # все ДС пакета подтверждены — ждём 1С (стартовый пакет — ждёт закрытия)
        return out
    try:
        done = AX.commit_confirm(db, None, drafts[0].id, work)
    except HTTPException:
        db.rollback()                                  # отказ проверки на любом ДС — откат и уже сделанных в этой транзакции
        raise
    for a in done:
        db.refresh(a)
        log_action(db, user, "annex_confirm", "contract", a.contract_id, a.number)
    if m.status == MST.WAIT_1C and was == MST.AGREE:   # «ждём 1С» — только когда статус и правда сменился
        CN.status_changed(db, m, was, user)
    done = [a.number for a in done]
    return _done(db, user, m, "master_deal_confirm_ds", "ДС подтверждены — " + ", ".join(map(str, done)), confirmed=done)


class FixedIn(BaseModel):
    text: Optional[str] = None


@router.post("/{code}/upd/{upd_no}/onec-fixed")
def master_onec_fixed(code: str, upd_no: int, payload: FixedIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Бухгалтер вернула комплект — аккаунт исправил: комплект снова в очереди «Документов для 1С» (05.11.2026)."""
    from app.master_deal.models import MasterDealUpd
    from app.onec_desk import service as SV
    m = _master_rw(db, code, user)
    k = db.query(MasterDealUpd).filter_by(master_deal_id=m.id, upd_no=upd_no).first()
    if k is None:
        raise HTTPException(404, f"УПД № {upd_no} в пакете нет")
    try:
        SV.fixed(db, m, k, payload.text, user)
    except SV.DeskError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    return _done(db, user, m, "master_deal_onec_fixed", f"УПД № {upd_no} исправлен" + (f": {payload.text.strip()}" if (payload.text or "").strip() else ""))


@router.post("/{code}/upd/{upd_no}/onec-reply")
def master_onec_reply(code: str, upd_no: int, payload: FixedIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Ответ аккаунта на вопрос бухгалтера — без возврата комплекта; в её очереди у заявки появится «ответ» (05.11.2026)."""
    from app.master_deal.models import MasterDealUpd
    from app.onec_desk import service as SV
    m = _master_rw(db, code, user)
    k = db.query(MasterDealUpd).filter_by(master_deal_id=m.id, upd_no=upd_no).first()
    if k is None:
        raise HTTPException(404, f"УПД № {upd_no} в пакете нет")
    try:
        SV.reply(db, m, k, payload.text, user)
    except SV.DeskError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    return _done(db, user, m, "master_deal_onec_reply", f"УПД № {upd_no}: ответ бухгалтеру — {payload.text.strip()}")


@router.put("/{code}/upd/{upd_no}/basis")
def master_upd_basis(code: str, upd_no: int, payload: BasisIn, db: Session = Depends(get_db), user: User = Depends(MD_EDIT)):
    """Основание для закрытия по одной УПД (одна УПД = одно основание); до отправки в 1С."""
    m = _master_rw(db, code, user)
    try:
        TA.set_basis(db, m, upd_no, payload.text)
    except MS.MasterError as e:
        _err(e)
    return _done(db, user, m, "master_deal_upd_basis",
                 f"основание УПД № {upd_no} — " + ((payload.text or "").strip()[:200] or "по умолчанию"))


# ── выставление: ЭДО / бумага, сканы ──────────────────────────────────────────────────────────────

@router.get("/{code}/edo/preview")
def master_edo_preview(code: str, db: Session = Depends(get_db), user: User = Depends(MD_SIGN_VIEW)):
    """Что уйдёт в ЭДО по пакету: ДС, комплекты, отчёты сделок, получатель и причины, почему нельзя. Ничего не пишет."""
    from app.edo import service as EDO
    return EDO.envelope(db, _master_ro(db, code, user))


@router.post("/{code}/edo/draft")
def master_edo_draft(code: str, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Собрать локальный черновик конверта: документы и хэши, без Диадока. Один черновик на пакет."""
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        out = EDO.create_draft(db, m, user)
        db.commit()
        from app.edo.client import config as edo_config
        if edo_config()["configured"]:
            out = EDO.upload_draft(db, m, user)
            db.commit()
    except EDO.EdoBuildError as e:
        EDO.discard_draft(db, m)       # старый черновик больше не соответствует документам
        db.commit()
        raise HTTPException(409, "; ".join(e.errors))
    except Exception as e:             # сеть/Диадок: локальный черновик уже сохранён, его можно пересобрать
        db.commit()
        raise HTTPException(502, f"Черновик не выгружен в Диадок: {e}")
    return out


@router.delete("/{code}/edo/draft")
def master_edo_draft_discard(code: str, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        done = EDO.discard_draft(db, m)
        db.commit()
    except EDO.EdoBuildError as e:
        db.rollback()
        raise HTTPException(409, "; ".join(e.errors))
    return {"ok": done}


@router.post("/{code}/edo/redo-ds")
def master_edo_redo_ds(code: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """Переделать только отклонённый ДС, не трогая уже отправленные УПД."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    try:
        out = RV.reissue_ds_only(db, m, user, (payload or {}).get("reason"))
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    return _done(db, user, m, "master_deal_edo_redo_ds", f"ДС на пересборку: {out['ds']}; пакет — {m.status}")


@router.get("/{code}/edo/parts")
def master_edo_parts(code: str, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """План разбивки конверта по лимиту: сколько частей и что в каждой. Ничего не отправляет."""
    from app.edo import service as EDO
    m = _master(db, code, user)
    try:
        parts = EDO.parts_plan(db, m)
    except EDO.EdoBuildError as e:
        raise HTTPException(409, "; ".join(e.errors))
    return {"parts": parts, "limit_bytes": EDO.MAX_MESSAGE_BYTES}


@router.get("/{code}/edo/annul/options")
def master_edo_annul_options(code: str, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """Что можно отозвать в пакете: ДС и УПД со своим состоянием."""
    from app.edo import annulment as AN
    m = _master(db, code, user)
    return AN.options(db, m)


@router.post("/{code}/edo/annul/{annulment_id}/cancel")
def master_edo_annul_cancel(code: str, annulment_id: int, db: Session = Depends(get_db),
                            user: User = Depends(MD_REVERT)):
    """Отменить ещё не подписанную заявку на аннулирование."""
    from app.edo import annulment as AN
    m = _master_rw(db, code, user)
    try:
        out = AN.cancel(db, m, annulment_id)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    return _done(db, user, m, "master_deal_edo_annul_cancel", f"заявка на аннулирование отменена: {out['id']}")


@router.post("/{code}/edo/annul/{document_id}/patch")
def master_edo_annul_patch(code: str, document_id: int, payload: dict, db: Session = Depends(get_db),
                           user: User = Depends(MD_REVERT)):
    """Отправить подписанный XML аннулирования (подпись получена вне системы)."""
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        EDO.send_revocation(db, m, document_id, (payload or {}).get("content"),
                            (payload or {}).get("signature"), user)
        db.commit()
    except EDO.EdoBuildError as e:
        db.rollback()
        raise HTTPException(409, "; ".join(e.errors))
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise HTTPException(502, f"Диадок не принял аннулирование: {e}")
    return _done(db, user, m, "master_deal_edo_annul_patch", "предложение об аннулировании отправлено")


@router.post("/{code}/edo/reissue-ds")
def master_edo_reissue_ds(code: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """Пересобрать аннулированный ДС и отдать его аккаунту на согласование."""
    from app.master_deal import revert as RV
    m = _master_rw(db, code, user)
    try:
        out = RV.reissue_annulled_ds(db, m, user, (payload or {}).get("reason"))
    except RV.RevertError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    return _done(db, user, m, "master_deal_edo_reissue_ds", f"ДС на пересборку: {out['ds']}; статус — {m.status}")


@router.post("/{code}/edo/annul")
def master_edo_annul(code: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """Заявка на аннулирование; подписывает и отправляет человек в Диадоке."""
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        out = EDO.request_annul(db, m, user, (payload or {}).get("reason"), bool((payload or {}).get("agreement")),
                                document_ids=(payload or {}).get("documents"),
                                mode=(payload or {}).get("mode") or "only")
    except EDO.EdoBuildError as e:
        db.rollback()
        raise HTTPException(409, "; ".join(e.errors))
    return _done(db, user, m, "master_deal_edo_annul", f"заявка на аннулирование №{out['id']}", annul=out)


@router.get("/{code}/edo/annul/{document_id}/xml")
def master_edo_annul_xml(code: str, document_id: int, db: Session = Depends(get_db), user: User = Depends(MD_REVERT)):
    """XML предложения об аннулировании: подписывает и отправляет человек в Диадоке."""
    from fastapi.responses import Response
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        name, data = EDO.revocation_xml(db, m, document_id, user)
    except EDO.EdoBuildError as e:
        raise HTTPException(409, "; ".join(e.errors))
    return Response(data, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/{code}/edo/send")
def master_edo_send(code: str, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Поставить заявку «отправить»: черновик в Диадоке + заявка; подписывает владелец в кабинете."""
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        EDO.send_draft(db, m, user)
    except EDO.EdoBuildError as e:
        db.rollback()
        raise HTTPException(409, "; ".join(e.errors))
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise HTTPException(502, f"Диадок не принял черновик: {e}")
    return _done(db, user, m, "master_deal_edo_send", "черновик в Диадоке, заявка на подпись")


@router.post("/{code}/edo/sync")
def master_edo_sync(code: str, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Сверить статусы документов с Диадоком (по кнопке)."""
    from app.edo import service as EDO
    m = _master_rw(db, code, user)
    try:
        out = EDO.sync_package(db, m, user)
        db.commit()
    except EDO.EdoBuildError as e:
        db.rollback()
        raise HTTPException(409, "; ".join(e.errors))
    except Exception as e:  # noqa: BLE001 — сеть/Диадок: понятный отказ, локальное состояние не трогаем
        db.rollback()
        raise HTTPException(502, f"Статусы не получены: {e}")
    return out


class DocSignIn(BaseModel):
    annex_id: Optional[int] = None                       # один ДС пакета …
    upd_no: Optional[int] = None                         # … или один УПД
    state: constr(max_length=20)
    reason: Optional[constr(max_length=500)] = None      # отказ — причина клиента; отправка бумаги — трек


@router.post("/{code}/doc-sign")
def master_doc_sign(code: str, payload: DocSignIn, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Отметка подписи ОДНОГО документа пакета (02.11.2026): клиент может отказать в подписи одного документа, поэтому
    отметки — у документа, а не у пакета. Все выставлены — пакет сам уходит в «ждём оплату»."""
    from app.master_deal import doc_sign as DSG
    from app.master_deal import issue as IS
    m = _master_rw(db, code, user)
    doc = IS.find_doc(db, m, payload.annex_id, payload.upd_no)
    if doc is None:
        raise HTTPException(404, "Такого документа в пакете нет (или ДС ещё не подтверждён)")
    was = m.status
    try:
        IS.mark_doc(db, m, doc, payload.state, user, payload.reason)
    except DSG.SignError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    moved = DST.journal_tail(DST.follow(db, m, was, user), m.status)   # пакет ушёл в «ждём оплату» — сделки в «Оплату»
    if m.status != was:
        CN.status_changed(db, m, was, user)
    why = f" — {payload.reason.strip()}" if (payload.reason or "").strip() else ""
    return _done(db, user, m, "master_deal_doc_sign", f"{IS.doc_label(doc)} — «{doc.sign_state}»{why}{moved}")


class DocRef(BaseModel):
    annex_id: Optional[int] = None
    upd_no: Optional[int] = None


class SentIn(BaseModel):
    items: List[DocRef] = []                             # пусто — все документы пакета
    on: bool = True                                      # False — снять ошибочную отметку
    state: Literal["выставлен", "подписан у нас"] = "выставлен"     # бумага: «подписан у нас» для всех разом
    reason: Optional[constr(max_length=500)] = None      # трек отправки бумаги


@router.post("/{code}/sent")
def master_sent(code: str, payload: SentIn, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Отметки отправки клиенту по нескольким документам сразу (реестр v3, 12.11.2026): главная кнопка полосы — «отправил все»,
    «отменить» у документа — снять ошибочную. Отправлено всё — пакет сам уходит в «ждём оплату»."""
    from app.master_deal import doc_sign as DSG
    from app.master_deal import issue as IS
    m = _master_rw(db, code, user)
    if payload.items:
        docs = [IS.find_doc(db, m, x.annex_id, x.upd_no) for x in payload.items]
        if any(d is None for d in docs):
            raise HTTPException(404, "Такого документа в пакете нет (или ДС ещё не подтверждён)")
    else:
        docs = IS.docs(db, m)
    was = m.status
    try:
        IS.send_docs(db, m, docs, payload.on, user, state=payload.state, reason=payload.reason)
    except DSG.SignError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    moved = DST.journal_tail(DST.follow(db, m, was, user), m.status)
    if m.status != was:
        CN.status_changed(db, m, was, user)
    what = ", ".join(IS.doc_label(d) for d in docs)
    verb = f"«{payload.state}»" if payload.on else "отметка отправки снята"
    return _done(db, user, m, "master_deal_doc_sign", f"{what} — {verb}{moved}")


@router.post("/{code}/files")
async def master_file_upload(code: str, file: UploadFile = File(...), annex_id: Optional[int] = Form(None),
                       upd_no: Optional[int] = Form(None), db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Скан подписанного документа — к ОДНОМУ ДС (annex_id) или ОДНОМУ УПД (upd_no); повторная загрузка заменяет скан."""
    from app.files_safe import remove_upload
    content = await file.read()
    m = _master_rw(db, code, user)
    try:
        out = FL.save_scan(db, m, user, filename=file.filename, content=content, annex_id=annex_id, upd_no=upd_no)
        db.commit()
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    except IntegrityError:                              # параллельная загрузка к тому же документу
        db.rollback()
        raise HTTPException(409, "К этому документу скан только что загрузили — обновите страницу")
    if out["old_path"]:
        remove_upload(out["old_path"])                  # прежний файл — только после коммита
    return _done(db, user, m, "master_deal_file",
                 f"скан к «{out['target']['label']}» — «{out['filename']}»" + (" (замена)" if out["replaced"] else ""))


@router.get("/{code}/zip")
def master_zip(code: str, diadoc: bool = False, paper: bool = False, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """«Скачать всё · zip»: ДС пакета (.docx) и сканы; что не собралось — в «не вошло.txt». `diadoc` — «Скачать для Диадока»
    (реестр v3): ДС и файлы из 1С без сканов, недостающее у комплектов — в «не вошло.txt» (владелец 12.11.2026). `paper` —
    «Скачать для печати» бумажного пакета: ДС и PDF счёта и УПД, без XML и сканов (владелец 20.11.2026)."""
    from io import BytesIO
    from urllib.parse import quote
    from fastapi.responses import StreamingResponse
    from app.master_deal import bundle
    name, data = bundle.build(db, _master_ro(db, code, user), diadoc=diadoc, paper=paper and not diadoc)
    return StreamingResponse(BytesIO(data), media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=\"{code}.zip\"; filename*=UTF-8''{quote(name)}"})


@router.get("/{code}/upd/{upd_no}/invoice-xml")
def master_invoice_xml(code: str, upd_no: int, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    """XML счёта комплекта для Диадока (формат ФНС, КНД 1110379, 12.11.2026)."""
    from app.master_deal.models import MasterDealUpd
    from app.onec_desk import invoice_xml as IX
    m = _master_ro(db, code, user)
    k = db.query(MasterDealUpd).filter_by(master_deal_id=m.id, upd_no=upd_no).first()
    if k is None:
        raise HTTPException(404, f"УПД № {upd_no} в пакете нет")
    try:
        return IX.response(*IX.for_kit(db, m, k))
    except IX.InvoiceXmlError as e:
        raise HTTPException(e.status, e.message)


@router.get("/{code}/files/{file_id}")
def master_file_download(code: str, file_id: int, db: Session = Depends(get_db), user: User = Depends(MD_VIEW)):
    from fastapi.responses import FileResponse
    from app.files_safe import existing_upload_path
    try:
        f = FL.get(db, _master_ro(db, code, user), file_id)
    except MS.MasterError as e:
        _err(e)
    from app.onec_desk import names as NM
    m = _master_ro(db, code, user)
    # Имя — с пакетом, контрагентом и периодом (владелец 05.11.2026): скан или PDF из 1С узнаётся на диске сам
    return FileResponse(existing_upload_path(f.path), filename=NM.for_file(db, m, f), media_type=f.content_type or FL.media_type(f.filename))


@router.delete("/{code}/files/{file_id}")
def master_file_delete(code: str, file_id: int, db: Session = Depends(get_db), user: User = Depends(MD_SIGN)):
    """Убрать скан. Без скана хоть одного документа бумажные документы снова открыты."""
    from app.files_safe import remove_upload
    m = _master_rw(db, code, user)
    try:
        name, path = FL.delete(db, m, file_id, user)
        db.commit()
    except MS.MasterError as e:
        db.rollback()
        _err(e)
    remove_upload(path)
    return _done(db, user, m, "master_deal_file_delete", f"скан «{name}» удалён")
