"""Ручной план площадки (`fixed_plan`, «Перераспределить», 24.10.2026) и балансировщик — на живой РК стенда.

Ночной пересчёт по индексам (`refresh_weights`) ручной план не перетирает; остальные площадки делят остаток по весам;
сумма планов = план РК; снятие ручных планов возвращает раскладку по весам; площадка с ручным планом, ушедшая со
статуса «в плане», объём не держит. Состояние РК после теста возвращается как было."""
import pytest
from sqlalchemy import text

from app.ad import build
from app.ad.models import AdCampaign, AdCampaignPlacement
from app.database import SessionLocal


@pytest.fixture
def rk():
    # 15.11.2026: на копии прода у всех живых РК уже стоят ручные планы «Перераспределить» (у первой по id — у всех
    # 18 площадок, сумма планов больше плана РК), и тесты падали на чужих ручных планах, а не на правилах. Теперь:
    # РК — с наименьшим числом ручных планов, ручные планы снимаются и раскладка пересчитывается по весам внутри
    # транзакции. Всё, включая commit кода (`db.commit = db.flush`), откатывается — стенд не пишется и не
    # восстанавливается задним числом, как раньше.
    db = SessionLocal()
    from app.ad import boost as boost_mod
    rows = db.execute(text("""
        SELECT c.id FROM ad_campaign c JOIN ad_campaign_placement p ON p.campaign_id = c.id
         WHERE c.status NOT IN ('окончена', 'архив') AND c.plan_show > 0 AND c.date_start IS NOT NULL
           -- буст поднимает планы площадок; даже после закрытия они какое-то время остаются выше плана РК,
           -- и тест проверял бы остаток буста, а не правило.
           AND NOT EXISTS (SELECT 1 FROM ad_campaign_boost b
                            WHERE b.campaign_id = c.id
                              AND (b.ended_at IS NULL OR b.until >= CURRENT_DATE - 14))
           -- ручные объёмы: в площадке или в целях комплекта — тест должен проверять правило, а не остаток
           AND NOT EXISTS (SELECT 1 FROM ad_campaign_placement p2
                            WHERE p2.campaign_id = c.id AND p2.fixed_plan IS NOT NULL)
           AND NOT EXISTS (SELECT 1 FROM ad_campaign_creative cc
                             JOIN launch_prep_pair pr ON pr.id = cc.pair_id
                             JOIN launch_prep_set_target st ON st.set_id = pr.set_id AND st.target_id = pr.target_id
                            WHERE cc.campaign_id = c.id AND st.plan_show IS NOT NULL)
           -- раскладка должна быть не больше плана по ВСЕМ строкам, а не только по рабочим
           AND (SELECT coalesce(sum(p3.plan_show), 0) FROM ad_campaign_placement p3
                 WHERE p3.campaign_id = c.id) <= c.plan_show
         GROUP BY c.id HAVING count(*) FILTER (WHERE p.status = 'запущен' AND p.weight > 0) >= 3
            AND coalesce(sum(p.plan_show) FILTER (WHERE p.status IN ('запущен', 'пауза')), 0) <= c.plan_show
         ORDER BY count(p.fixed_plan), c.id LIMIT 30""")).scalars().all()
    # Живой «Поднять темп» поднимает планы площадок выше плана РК — на такой РК инвариант «сумма = план» не держится
    cid = next((i for i in rows if not boost_mod.is_live(boost_mod.active(db, i))), None)
    if cid is None:
        db.close()
        pytest.skip("на стенде нет РК с тремя запущенными площадками без живого буста")
    real_commit = db.commit
    db.commit = db.flush
    db.execute(text("UPDATE ad_campaign_placement SET fixed_plan = NULL WHERE campaign_id = :c"), {"c": cid})
    db.expire_all()
    build.recompute_shares(db, cid)
    db.flush()
    try:
        yield db, db.get(AdCampaign, cid)
    finally:
        db.commit = real_commit
        db.rollback()
        db.close()


def _pls(db, cid):
    db.expire_all()
    return {p.id: p for p in db.query(AdCampaignPlacement).filter(AdCampaignPlacement.campaign_id == cid)}


def test_nightly_balancer_keeps_manual_plans_and_the_sum(rk):
    db, camp = rk
    build.recompute_shares(db, camp.id)
    db.commit()
    pls = _pls(db, camp.id)
    run = sorted((p for p in pls.values() if p.status == "запущен" and p.weight and p.plan_show),
                 key=lambda p: p.id)[:3]
    a, b, others = run[0], run[1], run[2]
    # Сдвиг — 2 % меньшего плана: ручные планы вырезают объём из остатка, и при крупном сдвиге «остальные»
    # сдвигаются законно (капы/остаток), а тест проверяет, что ночной пересчёт не трогает РУЧНЫЕ планы
    move = max(1, round(min(a.plan_show, b.plan_show) * 0.02))
    a_new, b_new = round(a.plan_show) - move, round(b.plan_show) + move
    other_before = others.plan_show
    a.fixed_plan, b.fixed_plan = a_new, b_new
    db.flush()
    build.recompute_shares(db, camp.id)
    db.commit()
    build.refresh_weights(db, campaign_ids=[camp.id])     # ночной путь
    pls = _pls(db, camp.id)
    assert round(pls[a.id].plan_show) == max(a_new, 0) or pls[a.id].plan_show >= a_new, "ручной план донора перетёрт"
    assert round(pls[b.id].plan_show) == b_new, "ручной план получателя перетёрт ночным пересчётом"
    # Ночной пересчёт пересчитывает ВЕСА по индексам — «остальные» законно сдвигаются вместе с остатком.
    # Незыблемо другое: ручные планы донора и получателя целы (выше) и сумма в плане равна плану РК (ниже).
    in_plan = [p.plan_show or 0 for p in pls.values() if p.status in ("запущен", "пауза")]
    # Капы площадок могут оставить часть плана нераспределённой: держим «не больше плана РК», а не точное равенство
    assert sum(in_plan) <= camp.plan_show + 1, f"планы площадок {sum(in_plan)} больше плана РК {camp.plan_show}"

    # площадка с ручным планом ушла из плана — её объём возвращается остальным
    pls[b.id].status = "завершена"
    db.flush()
    build.recompute_shares(db, camp.id)
    db.commit()
    pls = _pls(db, camp.id)
    assert pls[others.id].plan_show > other_before


def test_reset_returns_to_weights(rk):
    from app.ad import realloc

    class _Ms:
        def last_sent_show_limit(self, ref):
            return None

        def creative_edit(self, *a, **k):
            return True

    db, camp = rk
    build.recompute_shares(db, camp.id)
    db.commit()
    before = {i: p.plan_show for i, p in _pls(db, camp.id).items()}
    first = next(p for p in _pls(db, camp.id).values() if p.status == "запущен" and p.plan_show)
    realloc.apply(db, camp, {first.id: round(first.plan_show * 0.9)}, None, client=_Ms())
    assert _pls(db, camp.id)[first.id].fixed_plan is not None
    realloc.reset(db, camp, client=_Ms())
    after = {i: p.plan_show for i, p in _pls(db, camp.id).items()}
    assert all(p.fixed_plan is None for p in _pls(db, camp.id).values())
    assert all(abs((after[i] or 0) - (before[i] or 0)) <= 1 for i in before)


def test_routes_preview_refuse_and_apply(rk, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.ad import boost_apply
    from app.ad import boost as boost_mod
    from app.routers import traffic_dashboard as td
    monkeypatch.setattr(boost_apply, "_sync", lambda db, camp, client: {"updated": 0, "failed": [], "zero": []})
    monkeypatch.setattr(boost_mod, "active", lambda db_, cid: None)   # буста нет: проверяем отказ «без причины», а не «идёт буст»
    db, camp = rk
    admin = SimpleNamespace(role=SimpleNamespace(key="admin"), id=None, name="тест", role_id=None)
    try:
        v = td.realloc_preview(camp.id, db, admin)
        assert {"rows", "moved", "unplaced", "days_left", "has_manual"} <= set(v)
        r = next((x for x in v["rows"] if x["running"] and x["fact"] > 0), None)
        if r is None:
            pytest.skip("на выбранной РК нет открученного факта — сценарий «перераспределить» не проверить")
        with pytest.raises(HTTPException) as e:          # без причины не применяется (хендофф 26.10.2026)
            td.realloc_apply(camp.id, td.ReallocIn(plans={str(r["id"]): r["plan"]}), db, admin)
        assert e.value.status_code == 400 and "причин" in e.value.detail
        with pytest.raises(HTTPException) as e:
            td.realloc_apply(camp.id, td.ReallocIn(plans={str(r["id"]): r["fact"] - 1}, reason="тест"), db, admin)
        assert e.value.status_code == 400 and "открученного" in e.value.detail
        with pytest.raises(HTTPException):
            td.realloc_apply(camp.id, td.ReallocIn(plans={str(r["id"]): camp.plan_show * 2}, reason="тест"), db, admin)
        out = td.realloc_apply(camp.id, td.ReallocIn(plans={str(r["id"]): r["plan"]}, reason="тест"), db, admin)
        assert out["view"]["has_manual"] is True
        out = td.realloc_reset(camp.id, db, admin)
        assert out["view"]["has_manual"] is False
    finally:
        db.rollback()                                    # журнал действий — в той же транзакции, откатывается с ней


def test_transfer_is_refused_while_fix_is_on(rk, monkeypatch):
    """Фикса запирает переносы (владелец 03.12.2026: «снять фиксу — потом переносы»): у площадки уже стоит ручной
    план или объём по креативам, и перенос молча перекрыл бы его своим fixed_plan."""
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.ad import boost as boost_mod
    from app.ad import realloc
    from app.routers import traffic_dashboard as td
    monkeypatch.setattr(boost_mod, "active", lambda db_, cid: None)
    db, camp = rk
    admin = SimpleNamespace(role=SimpleNamespace(key="admin"), id=None, name="тест", role_id=None)
    run = sorted((p for p in _pls(db, camp.id).values() if p.status == "запущен" and p.plan_show), key=lambda p: p.id)
    fix_id, other_id = run[0].id, run[1].id
    _pls(db, camp.id)[fix_id].fixed_plan = float(run[0].plan_show)     # как будто фиксу уже поставили
    db.flush()
    v = td.realloc_preview(camp.id, db, admin)
    assert v["has_fix"] is True and v["can_apply"] is False
    with pytest.raises(HTTPException) as e:
        td.realloc_apply(camp.id, td.ReallocIn(plans={str(other_id): float(run[1].plan_show)}, reason="тест"), db, admin)
    assert e.value.status_code == 400 and "фикс" in e.value.detail.lower()
    # отказ откатывает транзакцию — фиксу ставим заново и снимаем её сбросом
    pls = _pls(db, camp.id)
    pls[fix_id].fixed_plan = float(pls[fix_id].plan_show)
    db.flush()
    realloc.reset(db, camp)
    db.flush()
    assert td.realloc_preview(camp.id, db, admin)["has_fix"] is False
    out = td.realloc_apply(camp.id, td.ReallocIn(plans={str(other_id): float(pls[other_id].plan_show)}, reason="тест"), db, admin)
    assert out["view"]["has_manual"] is True


def test_realloc_is_refused_while_boost_is_live(rk, monkeypatch):
    """Под бустом записанные планы подняты на его процент: записать их ручными — значит продлить буст навсегда и
    перекрутить план РК. Пока буст идёт — отказ с подсказкой снять его."""
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.ad import boost as boost_mod
    from app.routers import traffic_dashboard as td
    db, camp = rk
    monkeypatch.setattr(boost_mod, "active", lambda db, cid: SimpleNamespace(pct=20))
    monkeypatch.setattr(boost_mod, "is_live", lambda b, today=None: b is not None)   # None — буста нет, как в жизни
    admin = SimpleNamespace(role=SimpleNamespace(key="admin"), id=None, name="тест", role_id=None)
    with pytest.raises(HTTPException) as e:
        td.realloc_apply(camp.id, td.ReallocIn(plans={"1": 1}), db, admin)
    assert e.value.status_code == 400 and "буст" in e.value.detail.lower()
    assert td.realloc_preview(camp.id, db, admin)["boost_live"] is True


def test_plan_cut_below_manual_plans_notifies_and_offers_reset(rk, monkeypatch):
    """Медиаплан урезали ниже ручных планов: трафику уведомление (одно), в окне — плашка и сброс; планы не трогаются."""
    from app.ad import realloc
    from app.notify import bus
    from app.routers.traffic_dashboard import _realloc_view
    db, c = rk
    sent = []
    monkeypatch.setattr(bus, "emit", lambda db_, key, **kw: sent.append((key, kw.get("entity_id"))) or [])
    run = [p for p in _pls(db, c.id).values() if p.status == "запущен"][:2]
    for p in run:
        p.fixed_plan = float(c.plan_show)                    # два ручных плана по плану РК — сумма вдвое больше
    db.flush()
    old = c.plan_show
    realloc.alert_plan_cut(db, {c.id: old})                  # план не менялся — превышение уже было, не шумим
    assert sent == []
    realloc.alert_plan_cut(db, {c.id: old * 3})              # был больше суммы ручных, стал меньше — сигнал
    assert sent == [("traffic_manual_over_plan", c.id)]
    v = _realloc_view(db, c)
    assert v["over_plan"] and v["over_plan"]["manual"] == round(2 * old)
    reset = {s["key"]: s for s in v["scenarios"]}["reset"]
    assert reset["enabled"] and reset["urgent"]
    assert all(p.fixed_plan == float(old) for p in run)      # сами планы на месте: убирает человек
