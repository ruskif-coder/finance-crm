# -*- coding: utf-8 -*-
"""Сверка паблишера за месяц (26.10.2026): статусы, срок, разнесение итога, полный проход, права.

Проход по базе идёт в одной транзакции и откатывается — на стенде не остаётся ни сверок, ни сообщений."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.final_recon import flow as FL
from app.main import app
from app.publisher_recon import board as B
from app.publisher_recon import service as S
from app.publisher_requests import PublisherRequest
from app.routers.auth import get_current_user

MON = date(2026, 10, 26)


# ── чистые правила ──────────────────────────────────────────────────────────────────────────────────

def test_ready_only_when_every_placement_of_the_month_is_over():
    assert B.status_of(5, 5, None, MON) == (B.READY, False)
    assert B.status_of(5, 4, None, MON) == (B.WAIT, False)
    assert B.status_of(0, 0, None, MON) == (B.WAIT, False)          # нечего сверять — не «готово»


def test_turn_follows_the_last_non_system_message():
    assert B.status_of(1, 1, {"last_side": None, "due_at": MON}, MON) == (B.OUT, False)
    assert B.status_of(1, 1, {"last_side": "мы", "due_at": MON}, MON) == (B.OUT, False)
    assert B.status_of(1, 1, {"last_side": "площадка", "due_at": date(2026, 10, 1)}, MON) == (B.ANSWER, False)
    assert B.status_of(1, 1, {"last_side": "мы", "due_at": date(2026, 10, 23)}, MON) == (B.OUT, True)
    assert B.status_of(1, 1, {"verdict": "согласовано", "last_side": "площадка"}, MON) == (B.DONE, False)


def test_answer_term_is_two_working_days():
    assert S.add_workdays(date(2026, 10, 26), 2) == date(2026, 10, 28)   # пн → ср
    assert S.add_workdays(date(2026, 10, 30), 2) == date(2026, 11, 3)    # пт → вт, выходные не в счёт


def test_spread_keeps_the_total_and_follows_the_shares():
    out = S.spread(1000, {1: 1, 2: 1, 3: 1})
    assert sum(out.values()) == 1000 and sorted(out.values()) == [333, 333, 334]
    assert S.spread(150, {1: 100, 2: 200}) == {1: 50, 2: 100}
    assert sum(S.spread(7, {1: 0, 2: 0}).values()) == 7               # без факта — поровну
    assert S.spread(10, {}) == {}


def test_cabinet_and_manager_read_one_fact_view():
    """Факт площадки — одно представление: кабинет его только фильтрует (вторая копия формулы разошлась бы)."""
    db = SessionLocal()
    try:
        body = db.execute(text("SELECT pg_get_viewdef('pub.campaign_v1', true)")).scalar()
    finally:
        db.close()
    assert "publisher_placement_v" in body and "ad_campaign_stat" not in body


# ── проход в базе (откатывается) ────────────────────────────────────────────────────────────────────

class _U:
    def __init__(self, name="Менеджер тест", email="m@test"):
        self.name, self.email, self.id = name, email, None


@pytest.fixture
def ready():
    db = SessionLocal()
    rows = [r for r in B.month_rows(db, "2026-10") if r["status"] == B.READY and r["ours"] > 0]
    if not rows:
        db.close()
        pytest.skip("на стенде нет площадки, готовой к сверке за октябрь")
    yield db, rows[0]
    db.rollback()
    db.close()


def test_full_cycle_writes_three_numbers_and_spreads_the_total(ready):
    db, row = ready
    pid, today = row["publisher_id"], date(2026, 10, 26)
    req = S.send(db, pid, "2026-10", _U(), today)
    assert req.due_at == date(2026, 10, 28) and req.recon.our_volume == row["ours"]
    with pytest.raises(S.ReconError) as e:
        S.send(db, pid, "2026-10", _U(), today)
    assert e.value.status == 409                                       # одна сверка на площадку и месяц

    with pytest.raises(S.ReconError):
        S.publisher_answer(db, req, "Площадка", None, agree=False)     # расхождение без цифры не уходит
    S.publisher_answer(db, req, "Площадка", None, agree=False, volume=row["ours"] + 1000, body="у нас больше")
    st = next(r for r in B.month_rows(db, "2026-10", today) if r["publisher_id"] == pid)
    assert st["status"] == B.ANSWER and st["theirs"] == row["ours"] + 1000 and st["delta"] == 1000

    S.reply(db, req, _U(), "предлагаем", row["ours"] + 400, today=date(2026, 10, 27))
    assert req.due_at == date(2026, 10, 29)                            # наш ответ продлевает срок
    S.publisher_answer(db, req, "Площадка", None, agree=True)          # «Согласен» — с нашей цифрой
    assert req.recon.their_volume == row["ours"] + 400
    assert req.verdict is None                                         # дельта есть — раскладку выбирает менеджер (14.11)
    S.agree(db, req, _U(), row["ours"] + 400)

    lines = db.execute(text("SELECT sum(agreed_volume), sum(our_volume) FROM publisher_recon_line WHERE request_id = :r"),
                       {"r": req.id}).first()
    assert lines[0] == row["ours"] + 400 and lines[1] == req.recon.our_volume
    assert req.verdict == "согласовано" and req.recon.cpm is not None
    with pytest.raises(S.ReconError) as e:
        S.agree(db, req, _U(), 1)
    assert e.value.status == 409                                       # без возврата


def test_cannot_send_before_october_or_while_placements_run(ready):
    db, _row = ready
    with pytest.raises(S.ReconError):
        S.send(db, _row["publisher_id"], "2026-09", _U())
    waiting = [r for r in B.month_rows(db, "2026-10") if r["status"] == B.WAIT]
    if waiting:
        with pytest.raises(S.ReconError) as e:
            S.send(db, waiting[0]["publisher_id"], "2026-10", _U())
        assert e.value.status == 409


def test_remind_once_a_day(ready):
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U())
    S.remind(db, req)                                                  # «сегодня» — по времени записи строки
    with pytest.raises(S.ReconError):
        S.remind(db, req)


# ── права и ввод ────────────────────────────────────────────────────────────────────────────────────

class _Role:
    def __init__(self, key):
        self.key, self.id = key, None


class _User:
    def __init__(self, key):
        self.id, self.name, self.email = None, "test", "t@t"
        self.role, self.role_id, self.consent_accepted_at = _Role(key), None, True


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_screen_is_closed_without_the_right(client):
    app.dependency_overrides[get_current_user] = lambda: _User("role_13")      # трафик — права нет
    assert client.get("/api/publisher-recon/board?period=2026-10").status_code == 403
    assert client.post("/api/publisher-recon/send", json={"publisher_id": 1, "period": "2026-10"}).status_code == 403


def test_bad_period_is_4xx(client):
    app.dependency_overrides[get_current_user] = lambda: _User("admin")
    assert client.get("/api/publisher-recon/board?period=октябрь").status_code == 400
    assert client.get("/api/publisher-recon/board?period=2026-10").status_code == 200


def test_gateway_does_not_open_someone_elses_recon():
    from app.routers.cabinet_gateway_recon import _recon
    from fastapi import HTTPException
    db = SessionLocal()
    try:
        req = PublisherRequest(kind="сверка", publisher_id=1, period="2026-10")
        db.add(req)
        db.flush()
        with pytest.raises(HTTPException) as e:
            _recon(db, req.id, 2)
        assert e.value.status_code == 404
    finally:
        db.rollback()
        db.close()


# ── сценарии закрытия: любая комбинация услуг и РК (26.10.2026) ─────────────────────────────────────

def _pl(pid, tid, status="завершён", fact=100, service="еФарм", cpm=100):
    return {"publisher_id": pid, "placement_id": tid, "site": f"s{pid}", "status": status, "fact": fact,
            "cpm": cpm, "service": service}


def _rq(pid, rid=1, last=None, verdict=None, our=None, lines=None, due=date(2026, 10, 28)):
    return {"id": rid, "publisher_id": pid, "site": f"s{pid}", "cpm": 100, "due_at": due, "verdict": verdict,
            "last_side": last, "our_volume": our, "their_volume": None, "agreed_volume": our, "agreed_cpm": 100,
            "messages": 0, "unread": 0, "decided_at": None, "decided_by": None, "line_targets": lines}


def _row(rows, pid):
    return next(r for r in rows if r["publisher_id"] == pid)


def test_mixed_services_of_one_publisher_are_one_recon():
    """еФарм + Polza у одной площадки — одна сверка месяца: готова, только когда окончены ОБЕ."""
    ready = B.assemble("2026-10", [_pl(1, 10), _pl(1, 11, service="Polza", fact=0)], {}, MON)
    assert _row(ready, 1)["status"] == B.READY and _row(ready, 1)["total"] == 2 and _row(ready, 1)["ours"] == 100
    waiting = B.assemble("2026-10", [_pl(1, 10), _pl(1, 11, status="в размещении", service="Polza")], {}, MON)
    assert _row(waiting, 1)["status"] == B.WAIT


def test_not_started_and_paused_placements_keep_the_month_open():
    for st in ("ждёт старта", "ждёт согласования", "пауза", "в размещении"):
        rows = B.assemble("2026-10", [_pl(1, 10), _pl(1, 11, status=st, fact=0)], {}, MON)
        assert _row(rows, 1)["status"] == B.WAIT, st


def test_placement_closed_by_the_deal_not_by_dates():
    """Не основной контур: «Завершить» двигает СДЕЛКУ, а статус площадки остаётся «в размещении» (Полисорб, 04.12.2026).
    Сверка готова, когда сделка прошла «Итоговую сверку», и ждёт, пока кнопку не нажали, — даты сами не закрывают."""
    done = _pl(1, 10, status="в размещении")
    done["deal_finished"] = True
    assert _row(B.assemble("2026-10", [done], {}, MON), 1)["status"] == B.READY
    open_ = _pl(1, 10, status="в размещении", fact=0)
    open_["deal_finished"] = False
    rows = B.assemble("2026-10", [open_], {}, MON)
    assert _row(rows, 1)["status"] == B.WAIT and _row(rows, 1)["open_status"] == {"в размещении": 1}


def test_date_does_not_close_a_non_traffic_placement():
    """ADR 004: у не-трафиковой услуги витрина закрывает размещение датой, но месяц ждёт «Завершить», а не календаря.
    Сделка прошла «Итоговую сверку» — месяц готов; не прошла — висит с понятной причиной."""
    pl = _pl(1, 10, status="завершён")
    pl.update(explicit=False, deal_finished=False)
    rows = B.assemble("2026-10", [pl], {}, MON)
    assert _row(rows, 1)["status"] == B.WAIT
    assert _row(rows, 1)["open_status"] == {"ждёт «Завершить»": 1}
    pl["deal_finished"] = True
    assert _row(B.assemble("2026-10", [pl], {}, MON), 1)["status"] == B.READY


def test_non_traffic_campaign_points_at_the_finish_button():
    """В таблице кампаний не-трафиковое размещение, закрытое датой, говорит о ходе: ждёт «Завершить», а не «РК идёт»."""
    db = SessionLocal()
    try:
        pl = _pl(1, 10, status="завершён")
        pl.update(kind="рк", deal_id=None, explicit=False, deal_finished=False, brand="Бренд", surface="web", erid="",
                  date_from=None, date_to=None, plan=0)
        camp = B.campaigns(db, [pl])[0]
    finally:
        db.close()
    assert camp["open"] is True and camp["recon"] == "окончена"
    assert "Завершить" in camp["recon_label"]


@pytest.mark.parametrize("status, flow, kind, finished, done, reason", [
    # трафик: закрывает свой статус витрины (в том числе по окончании периода)
    ("завершён", FL.FULL, "рк", False, True, None),
    ("в размещении", FL.FULL, "рк", False, False, "в размещении"),
    ("в размещении", FL.FULL, "рк", True, True, None),
    ("отказ", FL.FULL, "рк", False, True, None),
    # контур аккаунта: дата (статус «завершён») не закрывает, закрывает сделка
    ("завершён", FL.ACCOUNT, "рк", False, False, "ждёт «Завершить»"),
    ("завершён", FL.ACCOUNT, "рк", True, True, None),
    ("в размещении", FL.ACCOUNT, "рк", False, False, "в размещении"),
    ("в размещении", FL.ACCOUNT, "рк", True, True, None),
    ("отказ", FL.ACCOUNT, "рк", False, True, None),
    # приоритезация: закрывает свой ход, как трафик
    ("завершён", FL.PRIO, "приоритезация", False, True, None),
    ("в размещении", FL.PRIO, "приоритезация", False, False, "в размещении"),
    # неизвестный контур: безопаснее ждать «Завершить», чем закрыть календарём
    ("завершён", "новый контур", "рк", False, False, "ждёт «Завершить»"),
])
def test_close_rule_matrix_covers_every_contour(status, flow, kind, finished, done, reason):
    """ADR 004 одной таблицей: кто закрывает размещение — статус витрины, сделка или никак (ждёт кнопку)."""
    p = {"status": status, "flow": flow, "kind": kind, "deal_finished": finished}
    assert B._done(p) is done
    if not done:
        assert B._open_reason(p) == reason


def test_every_placement_of_the_month_resolves_to_a_known_contour():
    """Каждая строка сверки попадает ровно в один контур: трафик / контур аккаунта / приоритезация. Ни «прочих»,
    ни строк без сделки или стадии — иначе закрытие нечем определить."""
    db = SessionLocal()
    try:
        months = [r[0] for r in db.execute(text(
            "SELECT DISTINCT to_char(date_from, 'YYYY-MM') FROM publisher_placement_v ORDER BY 1")).all()]
        assert months, "в базе нет размещений"
        for m in months:
            places = B._placements(db, m)
            assert places
            assert all(p["flow"] in (FL.FULL, FL.ACCOUNT, FL.PRIO) for p in places), m
            assert all(p["explicit"] == (p["flow"] == FL.FULL or p["kind"] == FL.PRIO) for p in places), m
            assert all(p["deal_id"] and p["stage_id"] for p in places), m
    finally:
        db.close()


def test_deal_that_left_the_funnel_does_not_hold_the_month():
    """Терминальная стадия — сделка позади сверки или её не будет («Сделка сорвалась», «Архив успешных»): размещение
    закрыто, иначе месяц висел бы вечно — кнопки «Завершить» на терминальной стадии нет (декабрь, GW3K5F — 14 строк)."""
    db = SessionLocal()
    try:
        ids = db.execute(text("""
            SELECT v.placement_id
              FROM publisher_placement_v v
              JOIN launch_prep_target t ON t.id = v.placement_id
              JOIN sales_deals d ON d.id = t.deal_id
              JOIN sales_stages s ON s.id = d.our_stage_id
             WHERE s.is_terminal""")).scalars().all()
        assert ids, "в базе нет размещений у терминальных сделок"
        months = [r[0] for r in db.execute(text(
            "SELECT DISTINCT to_char(date_from, 'YYYY-MM') FROM publisher_placement_v ORDER BY 1")).all()]
        seen = 0
        for m in months:
            for p in B._placements(db, m):
                if p["id"] in ids:
                    seen += 1
                    assert p["deal_finished"] is True, (m, p["placement_id"])
    finally:
        db.close()
    # Часть строк в сверку не попадает по своим правилам (архив, «отказ» без показов) — важно, что попавшие закрыты.
    assert 0 < seen <= len(ids)


def test_every_service_that_reaches_recon_knows_its_contour():
    """Услуга, у которой есть размещения в сверке, обязана разрешаться в известный контур — иначе правило закрытия
    не определить (услуга без воронки по умолчанию считается трафиком, `flow.of_deal`)."""
    db = SessionLocal()
    try:
        rows = db.execute(text("""
            SELECT s.name, COALESCE(p.closing_flow, :full) AS flow, COUNT(t.id) AS targets
              FROM sales_services s
              LEFT JOIN sales_pipelines p ON p.id = s.realization_pipeline_id
              JOIN sales_deals d ON d.service_id = s.id
              JOIN launch_prep_target t ON t.deal_id = d.id
             GROUP BY s.name, COALESCE(p.closing_flow, :full)"""), {"full": FL.FULL}).all()
    finally:
        db.close()
    assert rows, "в базе нет услуг с размещениями"
    unknown = [(n, f) for n, f, _ in rows if f not in (FL.FULL, FL.ACCOUNT, FL.PRIO)]
    assert not unknown, f"услуги без контура: {unknown}"


def test_every_pipeline_with_deals_names_its_contour():
    """Воронка, в которой есть сделки, обязана иметь `closing_flow`: NULL сейчас читается как «полный цикл», и сделка
    в «ДО»/«Песочнице» молча закрывалась бы календарём (там 0 сделок — проверка проходит, но ловит появление первой)."""
    db = SessionLocal()
    try:
        rows = db.execute(text("""
            SELECT p.name, p.closing_flow, COUNT(d.id) AS deals
              FROM sales_pipelines p JOIN sales_deals d ON d.realization_pipeline_id = p.id
             GROUP BY 1, 2""")).all()
    finally:
        db.close()
    unknown = [(n, f, c) for n, f, c in rows if f not in (FL.FULL, FL.ACCOUNT, FL.PRIO)]
    assert not unknown, f"воронки без контура: {unknown}"


def test_refusal_with_shows_is_paid_and_closed():
    """Открутила до отказа — показы оплачиваются и размещение окончено; отказ без показов в выборку не попадает."""
    rows = B.assemble("2026-10", [_pl(1, 10), _pl(1, 11, status="отказ", fact=40)], {}, MON)
    assert _row(rows, 1)["status"] == B.READY and _row(rows, 1)["ours"] == 140


def test_recon_without_placements_does_not_disappear():
    """Сделку перенесли в другой месяц после отправки — сверка остаётся на экране, а не теряется."""
    rows = B.assemble("2026-10", [], {7: _rq(7, last="мы")}, MON)
    r = _row(rows, 7)
    assert r["orphan"] and r["status"] == B.OUT and r["total"] == 0


def test_change_after_agreement_is_flagged():
    agreed = {1: _rq(1, verdict="согласовано", our=100, lines=[10])}
    same = B.assemble("2026-10", [_pl(1, 10)], agreed, MON)
    assert _row(same, 1)["status"] == B.DONE and not _row(same, 1)["changed"]
    late_stats = B.assemble("2026-10", [_pl(1, 10, fact=120)], agreed, MON)
    assert _row(late_stats, 1)["changed"] and _row(late_stats, 1)["ours"] == 100   # итог прежний, флаг — да
    new_deal = B.assemble("2026-10", [_pl(1, 10), _pl(1, 12, fact=0)], agreed, MON)
    assert _row(new_deal, 1)["changed"]


def test_turn_and_lateness_per_scenario():
    rows = B.assemble("2026-10", [_pl(1, 10), _pl(2, 20), _pl(3, 30)],
                      {1: _rq(1, 1, last="площадка"), 2: _rq(2, 2, last="мы", due=date(2026, 10, 23)), 3: _rq(3, 3)}, MON)
    assert (_row(rows, 1)["status"], _row(rows, 2)["late"], _row(rows, 3)["status"]) == (B.ANSWER, True, B.OUT)
    assert [r["publisher_id"] for r in rows][:2] == [1, 2]            # сначала «есть ответ», потом просроченные


# ── ревью безопасности перед v2.7.12 ────────────────────────────────────────────────────────────────

def test_no_file_after_agreement_and_files_do_not_overwrite(ready, tmp_path):
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=False, volume=row["ours"] + 10, body="у нас больше")
    msg = db.execute(text("SELECT id FROM publisher_request_message WHERE request_id = :r AND side = 'площадка'"),
                     {"r": req.id}).scalar()
    from app.publisher_requests import PublisherRequestMessage
    m = db.get(PublisherRequestMessage, msg)
    a = S.save_file(db, m, "stat.xlsx", None, b"one", root=str(tmp_path))
    b = S.save_file(db, m, "stat.xlsx", None, b"two", root=str(tmp_path))
    assert a.path != b.path                                            # тот же файл дважды — две копии, не перезапись
    assert (tmp_path / a.path).read_bytes() == b"one"
    S.agree(db, req, _U(), row["ours"])
    with pytest.raises(S.ReconError) as e:
        S.save_file(db, m, "late.xlsx", None, b"x", root=str(tmp_path))
    assert e.value.status == 409                                       # после итога файлы не добавляются


def test_absurd_volume_is_4xx_not_500(ready):
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    with pytest.raises(S.ReconError) as e:
        S.publisher_answer(db, req, "Площадка", None, agree=False, volume=10 ** 30, body="опечатка")
    assert e.value.status == 400


def test_amount_after_agreement_is_agreed_times_cpm():
    """Ревью 26.10.2026: «Сумма, ₽» доски после итога считалась от НАШЕЙ цифры, а «Сводная» — от согласованной."""
    agreed = {1: {**_rq(1, verdict="согласовано", our=100, lines=[10]), "agreed_volume": 150}}
    r = _row(B.assemble("2026-10", [_pl(1, 10)], agreed, MON), 1)
    assert r["agreed"] == 150 and r["amount"] == 15.0                 # 150 × 100 ₽ CPM / 1000


def test_stale_open_request_cannot_change_an_agreed_recon(ready):
    """Ревью 27.10.2026 (v2.7.0..): ответ площадки и наш ответ проверяли «сверка открыта» по устаревшей копии строки — ответ,
    начатый до «Согласовать», после него перезаписывал цифру площадки и двигал срок. Должны брать строку на замок и видеть итог."""
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    db.flush()
    db.execute(text("UPDATE publisher_request SET verdict = 'согласовано' WHERE id = :r"), {"r": req.id})   # итог из другой сессии
    with pytest.raises(S.ReconError) as e:
        S.publisher_answer(db, req, "Площадка", None, agree=False, volume=5, body="поздно")
    assert e.value.status == 409
    with pytest.raises(S.ReconError):
        S.reply(db, req, _U(), "ещё", None, today=date(2026, 10, 27))


def test_agree_takes_our_last_offered_figure_not_a_text_reply(ready):
    """Ревью 27.10.2026: «Согласен» брал объём ПОСЛЕДНЕГО нашего сообщения, даже если в нём только текст — тогда согласие
    записывалось не с той цифрой, что мы предлагали. Берётся последнее наше сообщение С ЦИФРОЙ."""
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    S.reply(db, req, _U(), "предлагаем", row["ours"] + 400, today=date(2026, 10, 27))
    S.reply(db, req, _U(), "и ещё вопрос по датам", None, today=date(2026, 10, 27))
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    assert req.recon.their_volume == row["ours"] + 400


def test_publisher_agreeing_without_dispute_fixes_the_total(ready):
    """Владелец 29.10.2026: «если у площадки не возникло разногласий, то они последние, кто утверждает сверку». «Согласен»
    с нашей цифрой сразу фиксирует итог — разаллокация доступна площадке без ожидания менеджера. Сломать: убрать
    вызов `agree` из `publisher_answer` — сверка останется открытой, verdict пустой."""
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Иванова", "i@pub.test", agree=True)
    assert req.verdict == "согласовано" and req.decided_by == "Иванова" and req.decided_email == "i@pub.test"
    assert req.recon.agreed_volume == row["ours"] and req.recon.cpm is not None
    total = db.execute(text("SELECT sum(agreed_volume) FROM publisher_recon_line WHERE request_id = :r"), {"r": req.id}).scalar()
    assert total == row["ours"]
    with pytest.raises(S.ReconError) as e:
        S.publisher_answer(db, req, "Иванова", None, agree=True)
    assert e.value.status == 409


def test_dispute_still_waits_for_our_manager(ready):
    db, row = ready
    req = S.send(db, row["publisher_id"], "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=False, volume=row["ours"] + 1000, body="у нас больше")
    assert req.verdict is None


def test_cabinet_shows_the_same_figure_that_agreement_locks(ready):
    """Ревью 29.10.2026: мы предложили N, потом ответили текстом без цифры — бэкенд при «Согласен» берёт N (последнее
    наше сообщение С ЦИФРОЙ), а витрина кабинета брала последнее сообщение целиком и показывала нашу цифру вместо N.
    Кнопка обязана показывать ровно ту цифру, что ляжет в итог (с 14.11 итог по дельте подтверждает менеджер)."""
    db, row = ready
    pid, offer = row["publisher_id"], row["ours"] + 400
    req = S.send(db, pid, "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=False, volume=row["ours"] + 1000, body="у нас больше")
    S.reply(db, req, _U(), "предлагаем", offer, today=date(2026, 10, 27))
    S.reply(db, req, _U(), "смотрим ещё", None, today=date(2026, 10, 27))
    db.execute(text("SELECT set_config('app.publisher_ids', :p, true)"), {"p": str(pid)})
    shown = db.execute(text("SELECT offer FROM pub.recon_v1 WHERE request_id = :r"), {"r": req.id}).scalar()
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    assert req.recon.their_volume == offer                             # с 14.11 итог по дельте подтверждает менеджер
    S.agree(db, req, _U(), req.recon.their_volume)
    assert shown == offer == req.recon.agreed_volume


def test_agreed_month_numbers_in_the_cabinet_no_longer_change(ready):
    """Владелец 29.10.2026: «после сверки с площадкой цифры должны фиксироваться и больше не меняться». Кабинет брал
    показы живыми из статистики и CPM — текущий из реестра: досчиталась статистика или поменяли CPM — у площадки
    поменялись цифры согласованного месяца. Теперь у согласованного месяца показы — из разнесения итога по
    размещениям, CPM — зафиксированный при согласовании. Сломать: вернуть `fact`/`cpm` из publisher_placement_v."""
    db, row = ready
    pid = row["publisher_id"]
    req = S.send(db, pid, "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    tid, frozen_cpm = db.execute(text("""SELECT l.target_id, r.cpm FROM publisher_recon_line l
                                         JOIN publisher_recon r ON r.request_id = l.request_id
                                         WHERE l.request_id = :r ORDER BY l.target_id LIMIT 1"""), {"r": req.id}).first()
    # «Потом»: статистика досчиталась иначе, чем разнесено, и CPM площадки в реестре поменяли.
    db.execute(text("UPDATE publisher_recon_line SET agreed_volume = 777 WHERE request_id = :r AND target_id = :t"),
               {"r": req.id, "t": tid})
    db.execute(text("UPDATE sales_publishers SET cpm_contract = coalesce(cpm_contract, 0) + 999 WHERE id = :p"), {"p": pid})
    db.execute(text("SELECT set_config('app.publisher_ids', :p, true)"), {"p": str(pid)})
    fact, cpm = db.execute(text("SELECT fact, cpm FROM pub.campaign_v1 WHERE placement_id = :t"), {"t": tid}).first()
    assert fact == 777 and cpm == frozen_cpm


def test_vat_is_fixed_at_agreement_and_razaloc_keeps_it(ready):
    """Владелец 29.10.2026: цифры сверки после согласования не меняются — и НДС разаллокации тоже. Ставка записывается в
    итог при согласовании; поменяли ставку у юрлица площадки потом — файл считается по прежней. Сломать: читать ставку
    в `razaloc.of_request` живой (`publisher_vat`), а не из `publisher_recon.vat_rate`."""
    from app.publisher_recon import razaloc as R
    db, row = ready
    pid = row["publisher_id"]
    db.execute(text("""UPDATE counterparties SET vat_rate_expense = 5 WHERE id IN (
        SELECT k.counterparty_id FROM sales_publisher_contracts pc JOIN contracts k ON k.id = pc.contract_id
         WHERE pc.publisher_id = :p AND pc.role = 'с площадкой' AND NOT pc.is_archived)"""), {"p": pid})
    if R.publisher_vat(db, pid) is None:
        pytest.skip("у готовой площадки нет договора «с площадкой»")
    req = S.send(db, pid, "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    stored = db.execute(text("SELECT vat_rate FROM publisher_recon WHERE request_id = :r"), {"r": req.id}).scalar()
    assert stored == 5
    db.execute(text("""UPDATE counterparties SET vat_rate_expense = 22 WHERE id IN (
        SELECT k.counterparty_id FROM sales_publisher_contracts pc JOIN contracts k ON k.id = pc.contract_id
         WHERE pc.publisher_id = :p AND pc.role = 'с площадкой')"""), {"p": pid})
    rows = R.of_request(db, req)["rows"]
    assert rows and {r["НДС,%"] for r in rows} == {0.05}


def test_placement_outside_the_agreed_total_does_not_add_shows_to_a_closed_month(ready):
    """Ревью 29.10.2026: размещение, которого не было в разнесении итога (отказ с нулём на момент согласования, позже
    согласованное новым креативом; добавленное задним числом), оставалось живым — и его показы ложились поверх
    зафиксированного итога месяца. Согласованный месяц закрыт целиком: такое размещение показывает 0. Сломать: брать
    живой факт, когда строки разнесения нет."""
    db, row = ready
    pid = row["publisher_id"]
    req = S.send(db, pid, "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    tid = db.execute(text("""SELECT l.target_id FROM publisher_recon_line l JOIN launch_prep_target t ON t.id = l.target_id
                              WHERE l.request_id = :r ORDER BY l.our_volume DESC LIMIT 1"""), {"r": req.id}).scalar()
    db.execute(text("DELETE FROM publisher_recon_line WHERE request_id = :r AND target_id = :t"), {"r": req.id, "t": tid})
    db.execute(text("SELECT set_config('app.publisher_ids', :p, true)"), {"p": str(pid)})
    assert db.execute(text("SELECT fact FROM pub.campaign_v1 WHERE placement_id = :t"), {"t": tid}).scalar() == 0


def test_archived_placement_of_an_agreed_month_stays_in_the_cabinet(ready):
    """Владелец 29.10.2026: кампания согласованного месяца не пропадает из кабинета, когда уходит в архив. Архив
    наступает после сдачи в ОРД (`launch_prep_target.archived_at`) — то есть ровно после закрытия месяца, и витрина,
    отбрасывавшая архивные, разом убрала бы закрытые месяцы, а сумма месяца перестала бы равняться итогу."""
    db, row = ready
    pid = row["publisher_id"]
    req = S.send(db, pid, "2026-10", _U(), date(2026, 10, 26))
    S.publisher_answer(db, req, "Площадка", None, agree=True)
    tid, vol = db.execute(text("""SELECT target_id, agreed_volume FROM publisher_recon_line WHERE request_id = :r
                                  ORDER BY agreed_volume DESC LIMIT 1"""), {"r": req.id}).first()
    db.execute(text("UPDATE launch_prep_target SET archived_at = now() WHERE id = :t"), {"t": tid})
    db.execute(text("SELECT set_config('app.publisher_ids', :p, true)"), {"p": str(pid)})
    assert db.execute(text("SELECT fact FROM pub.campaign_v1 WHERE placement_id = :t"), {"t": tid}).scalar() == vol
    total = db.execute(text("""SELECT sum(fact) FROM pub.campaign_v1
                               WHERE publisher_id = :p AND to_char(date_from, 'YYYY-MM') = '2026-10'"""), {"p": pid}).scalar()
    assert total == req.recon.agreed_volume


def test_last_recon_period_is_the_latest_month_with_a_sent_recon():
    """Вкладка «Сверки» открывается на последнем месяце, где сверки есть (владелец 05.11.2026), а не на текущем:
    в начале месяца текущий пуст, а работа — в прошлом. Нет ни одной сверки — None, экран остаётся на текущем."""
    db = SessionLocal()
    try:
        pid = db.execute(text("SELECT id FROM sales_publishers ORDER BY id LIMIT 1")).scalar()
        before = B.last_period(db)
        db.add(PublisherRequest(kind="сверка", publisher_id=pid, period="2099-01"))
        db.add(PublisherRequest(kind="вопрос", publisher_id=pid, period="2099-05"))   # не сверка — не в счёт
        db.flush()
        assert B.last_period(db) == "2099-01"
        assert before is None or before < "2099-01"
    finally:
        db.rollback()
        db.close()


def test_campaign_recon_state_names_the_next_step():
    """Строка кампании называет, чей ход: размещение идёт / окончено без сверки / сверка не подтверждена / ок.
    Признаки те же, что у `master_deal.service.deal_status` (`sent_at` — «Отправить в ДО», `confirmed_at` — сверка)."""
    from datetime import datetime
    sent, confirmed = datetime(2026, 12, 1, 12, 0), datetime(2026, 12, 2, 12, 0)
    assert B.recon_state(True, False, None, sent) == ("ок", "в ДО")
    assert B.recon_state(False, False, confirmed, None) == ("ок", "сверка готова — можно отправлять в ДО")
    assert B.recon_state(True, True, None, None) == ("сверка", "сверка идёт: итог не подтверждён")
    assert B.recon_state(True, False, None, None) == ("окончена", "РК окончена, сверки ещё нет")
    assert B.recon_state(False, False, None, None) == ("идёт", "РК идёт")


def test_detail_campaigns_carry_deal_code_and_recon_state():
    """Модалка получает id/код РК и статус сверки по строке — на боевых размещениях месяца, без своих данных."""
    db = SessionLocal()
    try:
        row = next((r for r in B.month_rows(db, "2026-10") if r.get("total")), None)
        if row is None:
            pytest.skip("в базе нет размещений за октябрь 2026")
        d = B.detail(db, row["publisher_id"], "2026-10")
    finally:
        db.close()
    assert d and d["campaigns"]
    camp = d["campaigns"][0]
    assert {"deal_id", "deal_code", "recon", "recon_label"} <= set(camp)
    assert all(c["recon"] in ("ок", "сверка", "окончена", "идёт") for c in d["campaigns"])
    assert any(c["deal_code"] for c in d["campaigns"])
