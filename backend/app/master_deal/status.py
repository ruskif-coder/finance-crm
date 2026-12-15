# -*- coding: utf-8 -*-
"""Статус мастер-сделки — что сейчас происходит с пакетом (владелец 19.10.2026, 02.11.2026).

черновик → согласование → ждём 1С → выставление → ждём оплату → [ждём сканы] → архив.
Пакет, заведённый на старте ради первичного ДС (`issued_at_start`, 02.11.2026): черновик → согласование → ждём закрытия;
«Отправить в ДО» на итоговой сверке возвращает его в черновик, и дальше он идёт обычным путём. «Ждём закрытия» стоит в
списке ПЕРЕД «ждём 1С»: всё от «ждём 1С» — закрытые сделки (расчёт СК, `agency_terms.calc`), стартовый пакет к ним не относится.
«Ждём сканы» — только у бумаги (оплачено, подписанных ещё нет). Бумагу определяет канал документов, уже ушедших клиенту
(`sign_channel`), до отправки — признак договора: ушедшее бумагой остаётся бумагой, даже если у договора потом поставили ЭДО.
Системные переходы (черновик, согласование, ждём закрытия, ждём 1С) ставят кнопки «В конструктор ДС», «Подтвердить ДС»,
«Отправить в ДО»; их откат — свои кнопки, потому что за ними стоят документы, а не только надпись. Дальше пакет двигают
руками: вперёд на шаг — у кого есть редактирование мастер-сделок, назад на шаг — мастер или админ. Условия шагов — по
документам (`issue`): «ждём оплату» — все выставлены, архив — все подписаны; это блокировка, не предупреждение."""
from datetime import datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

DRAFT, AGREE, WAIT_CLOSE, WAIT_1C, ISSUE, WAIT_CONTRACTOR, WAIT_REDO, WAIT_SCANS, WAIT_PAY, ARCHIVE = STATUSES = (
    "черновик", "согласование", "ждём закрытия", "ждём 1С", "выставление", "ждём контрагента",
    "ждём перевыпуска", "ждём сканы", "ждём оплату", "архив")
# В эти статусы двигает только система: подпись/оплата пришли сами, кнопки «перевести» нет (04.12.2026).
SYSTEM = (DRAFT, AGREE, WAIT_CLOSE, WAIT_1C, WAIT_CONTRACTOR, WAIT_REDO, WAIT_SCANS, WAIT_PAY, ARCHIVE)
HIDDEN = (ARCHIVE,)                     # реестр по умолчанию не показывает
PAPER = "бумага"


class StatusError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def channel_of(db: Session, m) -> Optional[str]:
    from app import read_memo as RM
    return RM.once(db, ("contract_channel", m.contract_id),
                   lambda: db.execute(text("SELECT issue_channel FROM contracts WHERE id = :c"), {"c": m.contract_id}).scalar())


def is_paper(db: Session, m) -> bool:
    """Бумага ли этот пакет: документы, уже ушедшие клиенту, держат свой канал (хоть один бумажный — бумага); ничего не ушло —
    по признаку договора (ревью 21.10.2026: ушедшее по ЭДО не становится бумагой от смены признака)."""
    from app import read_memo as RM
    return RM.once(db, ("is_paper", getattr(m, "id", None)), lambda: _is_paper(db, m))


def _is_paper(db: Session, m) -> bool:
    from app.master_deal import issue as IS
    gone = {getattr(d, "sign_channel", None) for d in IS.docs(db, m)} - {None}
    if gone:
        return PAPER in gone
    return channel_of(db, m) == PAPER


def sequence(db: Session, m) -> tuple:
    """Стадии ЭТОГО пакета: у ЭДО нет «ждём сканы», у бумаги — «ждём контрагента»; «ждём закрытия» — только стартовый."""
    skip = set()
    if is_paper(db, m):
        skip.add(WAIT_CONTRACTOR)
    else:
        skip.add(WAIT_SCANS)
    if not getattr(m, "issued_at_start", False):
        skip.add(WAIT_CLOSE)
    return tuple(s for s in STATUSES if s not in skip)


def label(db: Session, m) -> str:
    if m.status == ISSUE:
        ch = channel_of(db, m)
        return f"{ISSUE} · {ch}" if ch else ISSUE
    return m.status


def _step(db: Session, m, d: int) -> Optional[str]:
    seq = sequence(db, m)
    i = seq.index(m.status) if m.status in seq else -1
    j = i + d
    return seq[j] if 0 <= i and 0 <= j < len(seq) else None


def _issue():
    from app.master_deal import issue as IS
    return IS


def actions(db: Session, m, user) -> dict:
    """Что показать в карточке: куда можно руками вперёд и назад (None — кнопки нет)."""
    nxt = _step(db, m, 1)
    return {"next": nxt if nxt and nxt not in SYSTEM else None,
            "prev": None,      # назад — «Вернуть стадию» с причиной (revert.py, 12.11.2026), не шагом статуса
            "channel": channel_of(db, m) if m.status in (WAIT_1C, ISSUE) else None}


def _check_forward(db: Session, m, to: str) -> None:
    IS = _issue()
    if to in SYSTEM:
        raise StatusError(409, "Этот шаг ставит система: «ждём контрагента», «ждём сканы», «ждём оплату» и архив — "
                               "по документам и оплате, а не кнопкой")
    if m.status in (DRAFT, AGREE, WAIT_CLOSE):
        raise StatusError(409, "Этот шаг ставит система: ДС создаются «В конструктор ДС», подтверждаются «Подтвердить ДС», "
                               "стартовый пакет возвращает в работу «Отправить в ДО»")
    if to == ISSUE and not channel_of(db, m):
        raise StatusError(409, "У договора не задано «Выставление» — ЭДО или бумага. Проставьте его в реестре договоров")
    if to == ISSUE and m.status == WAIT_1C:
        left = _desk_pending(db, m)
        if left:     # 05.11.2026: ручная отметка «УПД из 1С получены» заменена «Документами для 1С»
            raise StatusError(409, "Счёт и УПД вносит бухгалтер в «Документах для 1С». Не внесены: " + ", ".join(left))
    st = IS.state(db, m)
    if to == WAIT_CONTRACTOR:
        if is_paper(db, m):
            raise StatusError(409, "У бумаги своя стадия — «ждём сканы»")
        if not st["all_sent"]:
            raise StatusError(409, "В «ждём контрагента» — когда документы ушли клиенту: " + ", ".join(IS.not_sent(db, m)))
        if st["all_signed"]:
            raise StatusError(409, "Все документы уже подписаны — пакет идёт в «ждём оплату» или архив")
    if to == WAIT_SCANS:
        if not is_paper(db, m):
            raise StatusError(409, "Сканы — только у бумажного пакета: у ЭДО подпись приходит из Диадока")
        if not st["all_sent"]:
            raise StatusError(409, "В «ждём сканы» — когда документы ушли клиенту: " + ", ".join(IS.not_sent(db, m)))
        if st["all_signed"]:
            raise StatusError(409, "Все документы уже подписаны — пакет идёт в «ждём оплату» или архив")
    if to == WAIT_PAY:
        if not st["all_signed"]:
            raise StatusError(409, "В «ждём оплату» — когда подписаны все документы. Не подписаны: "
                              + ", ".join(IS.unsigned(db, m)))
        if all_paid(db, m):
            raise StatusError(409, "Всё подписано и оплачено — пакет идёт в архив")
    if to == ARCHIVE:
        left = IS.unsigned(db, m)
        if left or not st["total"]:
            raise StatusError(409, "В архив — когда подписаны все документы пакета. Не подписаны: " + (", ".join(left) or "документов нет"))
        if not all_paid(db, m):
            raise StatusError(409, "В архив — когда подписаны все документы и оплачены все комплекты")


def archive_for_kit(db: Session, kit_id: int, user=None) -> bool:
    """Оплата по комплекту изменилась — проверить архив пакета (из ручек операций)."""
    from app.master_deal.models import MasterDeal, MasterDealUpd
    k = db.get(MasterDealUpd, kit_id)
    if k is None:
        return False
    m = db.get(MasterDeal, k.master_deal_id)
    return bool(m and archive_if_ready(db, m, user))


def _desk_pending(db: Session, m) -> list:
    from app.onec_desk.service import pending
    return pending(db, m)


def _paid_of_kit(db: Session, kit_id: int) -> float:
    """Сколько денег по комплекту пришло: оплаченные операции комплекта и части его цепочек (частичные — суммой)."""
    return float(db.execute(text("""
        SELECT coalesce(sum(CASE WHEN o.income > 0 THEN o.income ELSE o.expense END), 0)
          FROM operations o
         WHERE o.status = 'ОПЛАЧЕНО'
           AND (o.master_deal_upd_id = :k
                OR o.parent_operation_id IN (SELECT id FROM operations WHERE master_deal_upd_id = :k))"""),
        {"k": kit_id}).scalar() or 0)


def all_paid(db: Session, m) -> bool:
    """Все комплекты пакета оплачены: по каждому сумма оплаченных операций покрывает сумму комплекта."""
    total, paid = paid_count(db, m)
    return bool(total) and paid == total


def paid_count(db: Session, m) -> tuple:
    """(всего комплектов, оплачено) — для чипа «оплачено N из M», одним запросом."""
    row = db.execute(text("""
        SELECT count(*), count(*) FILTER (WHERE coalesce(p.paid, 0) + 0.01 >= coalesce(k.gross, 0))
          FROM master_deal_upds k
          LEFT JOIN LATERAL (
              SELECT sum(CASE WHEN o.income > 0 THEN o.income ELSE o.expense END) AS paid
                FROM operations o
               WHERE o.status = 'ОПЛАЧЕНО'
                 AND (o.master_deal_upd_id = k.id
                      OR o.parent_operation_id IN (SELECT id FROM operations WHERE master_deal_upd_id = k.id))
          ) p ON true
         WHERE k.master_deal_id = :m"""), {"m": m.id}).first()
    return int(row[0] or 0), int(row[1] or 0)


def archive_if_ready(db: Session, m, user=None) -> bool:
    """Обе проверки закрыты — пакет уходит в архив сам (04.12.2026). Порядок не важен: оплата могла прийти раньше подписи.
    Сделки идут за пакетом: без этого статус «архив» оставлял их на «Оплате» (найдено 04.12.2026)."""
    if m.status in (DRAFT, AGREE, WAIT_CLOSE, WAIT_1C, ISSUE, WAIT_REDO, ARCHIVE):
        return False
    st = _issue().state(db, m)
    if not st["all_signed"] or not st["total"] or not all_paid(db, m):
        return False
    m.status, m.updated_at = ARCHIVE, datetime.utcnow()
    if db is not None:
        from app.master_deal import deal_stages as DST
        DST.align(db, m, user)
    return True


def move(db: Session, m, to: str, user) -> None:
    if to not in STATUSES:
        raise StatusError(400, "Статус: " + " / ".join(STATUSES))
    if to == _step(db, m, 1):
        _check_forward(db, m, to)
    elif to == _step(db, m, -1):
        # 12.11.2026: шаг назад без причины не снимал ответ 1С и отметки — пакет терялся у бухгалтера. Назад — только так:
        raise StatusError(409, "Назад — кнопкой «← Вернуть стадию» в карточке: с причиной, сбросом документов и уведомлением")
    else:
        raise StatusError(409, f"Двигаем на один шаг: из «{m.status}» — в соседний статус")
    m.status, m.updated_at = to, datetime.utcnow()


# ── «Что нужно сейчас» ────────────────────────────────────────────────────────────────────────────
# Одна строка: что требуется пакету и от кого (аккаунт / юрист / 1С / финансы), тон — как срочно. Считается от статуса и тех
# же проверок, что держат кнопки карточки (`to_annex.ready`, заявки юристу), — второго набора правил нет.

_WHY = (("сверка не завершена", "дождаться сверки сделок"), ("номер ДС", "задать стартовый № ДС"),
        ("не сходится", "свести раскладку с суммой сделок"), ("нет позиций", "разложить позиции"))


def _ready(db: Session, m) -> list:
    from app.master_deal import to_annex as TA
    return TA.ready(db, m)


def _open_legal(db: Session, m) -> int:
    return db.execute(text("""SELECT count(*) FROM legal_requests l JOIN sales_annexes a ON a.id = l.annex_id
                               WHERE a.master_deal_id = :m AND l.status IN ('открыта', 'в работе')"""), {"m": m.id}).scalar() or 0


def _drafts(db: Session, m) -> int:
    return db.execute(text("SELECT count(*) FROM sales_annexes WHERE master_deal_id = :m AND no IS NULL"), {"m": m.id}).scalar() or 0


def _desk(db: Session, m) -> tuple:
    """«Документы для 1С»: (неисправленный возврат | None, сколько комплектов не внесено, сколько всего)."""
    from app.onec_desk import service as SV
    return SV.last_return(db, m), len(SV.pending(db, m)), len(SV.kits(db, m))


def _t(text_: str, who: str, tone: str = "info") -> dict:
    return {"text": text_, "who": who, "tone": tone}


def todo(db: Session, m) -> Optional[dict]:
    if m.status == DRAFT:
        why = _ready(db, m)
        for key, act in _WHY:
            if any(key in w for w in why):
                return _t(act, "аккаунт", "warn")
        return _t(why[0], "аккаунт", "warn") if why else _t("создать ДС", "аккаунт")
    if m.status == AGREE:
        n = _open_legal(db, m)
        if n:
            return _t(f"заявка юристу по ДС ({n})", "юрист", "warn")
        return _t(f"подтвердить ДС ({_drafts(db, m)})", "аккаунт")
    if m.status == WAIT_CLOSE:
        return _t("ДС на старте выпущен — закрытие после итоговой сверки", "аккаунт")
    if m.status == WAIT_1C:
        if not channel_of(db, m):
            return _t("в договоре не задано ЭДО или бумага", "аккаунт", "bad")
        back, left, total = _desk(db, m)
        if back:
            return _t(f"бухгалтер вернул УПД № {back['upd_no']}: {back['text']}", "аккаунт", "bad")
        if total and not left:     # всё внесено, а пакет стоит: канал проставили позже или пакет вернули на шаг (ревью 05.11.2026)
            return _t("счёт и УПД внесены — переведите в «выставление»", "аккаунт", "warn")
        return _t(f"бухгалтерия: внесено {total - left} из {total}" if total - left else "ждём счёт и УПД от бухгалтерии",
                  "бухгалтерия")
    return _todo_issue(db, m)


def _todo_issue(db: Session, m) -> Optional[dict]:
    """Выставление и дальше — по документам: отклонённый клиентом документ важнее всего остального."""
    if m.status not in (ISSUE, WAIT_CONTRACTOR, WAIT_SCANS, WAIT_PAY):
        return None
    IS = _issue()
    bad = IS.rejected(db, m)
    if bad:
        return _t("клиент отклонил: " + ", ".join(bad), "аккаунт", "bad")
    if m.status == ISSUE:
        if not channel_of(db, m):
            return _t("в договоре не задано ЭДО или бумага", "аккаунт", "bad")
        left = IS.not_sent(db, m)
        if not left:
            return _t("всё отправлено — ждём сканы" if is_paper(db, m) else "всё отправлено — ждём подпись", "финансы")
        if is_paper(db, m):
            return _t(f"выставить клиенту · осталось {len(left)}", "аккаунт")
        total = IS.state(db, m)["total"]       # реестр v3: «отправить клиенту в Диадок · 3 документа» → «осталось 2 из 3»
        tail = f"{total} {_docs_word(total)}" if len(left) == total else f"осталось {len(left)} из {total}"
        return _t(f"отправить клиенту в Диадок · {tail}", "аккаунт")
    if m.status == WAIT_PAY:
        return _t("ждём оплату", "финансы")
    if m.status == WAIT_REDO:
        return _t("часть документов аннулирована — нужен перевыпуск", "финансы", "bad")
    left = IS.unsigned(db, m)
    if not left:
        return _t("всё подписано — ждём оплату", "финансы")
    sent = IS.last_sent_at(db, m)
    late = bool(sent and (datetime.utcnow() - sent).days >= _due_days(db))
    who = "бухгалтерия" if is_paper(db, m) else "финансы"
    return _t(f"ждём {'сканы' if is_paper(db, m) else 'подпись клиента'} · не хватает {len(left)}", who,
              "bad" if late else "warn")


def _due_days(db: Session) -> int:
    from app.master_deal.issue import due_days
    return due_days(db)


def send_count(db: Session, m) -> Optional[dict]:
    """Сколько документов пакета ещё не ушло клиенту — кнопка строки «Отправить · 3» / «Отправить · ещё 2» (реестр v3)."""
    if m.status != ISSUE:
        return None
    st = _issue().state(db, m)
    return {"left": st["total"] - st["sent"], "total": st["total"]}


def _docs_word(n: int) -> str:
    from app.sales.rubles import plural
    return plural(n, ("документ", "документа", "документов"))


def row_step(db: Session, m) -> Optional[str]:
    """Действие прямо из строки реестра (хендофф 19.10.2026): шаги-отметки без ввода данных; остальное — «открыть».
    docs_1c / docs / paid / archive; contract — красная ссылка в договор; None — «открыть».
    `docs` не открывает окно, а раскрывает строку: с 02.11.2026 у каждого документа своя отметка подписи."""
    if m.status == WAIT_1C:                      # счёт и УПД вносит бухгалтер в «Документах для 1С» (05.11.2026), пакет уходит сам;
        if not channel_of(db, m):                # шаг руками — только если всё внесено, а пакет остался стоять
            return "contract"
        return None if _desk_pending(db, m) else "docs_1c"
    if m.status == ISSUE:
        if not channel_of(db, m):
            return "contract"
        return "docs" if is_paper(db, m) else "send"       # ЭДО — «Отправить · N» раскрывает строку (реестр v3)
    if m.status in (WAIT_CONTRACTOR, WAIT_SCANS, WAIT_PAY):
        return "docs"        # раскрыть документы: подпись/сканы/оплата — на них, не кнопкой статуса
    return None
