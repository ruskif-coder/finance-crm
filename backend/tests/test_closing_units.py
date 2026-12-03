# -*- coding: utf-8 -*-
"""Сверка в единицах строки (владелец 03.12.2026, U5VYYQ): у CPC деньги идут по кликам, у фикса — по пакетам.

Поломка, которую ловит набор: блок брал план и факт из ПОКАЗОВ у всех моделей и подписывал их единицами строки —
у U5VYYQ (CPC, план МП 8 412 клика) сверка показывала «план 1 051 500 кликов», факт 97 267 «кликов» и считала сумму
по доле показов (66 141,56) вместо кликов (808 × 85 = 68 680,00). Сделки — со стенда, транзакция откатывается."""
import pytest
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.final_recon import closing as CL


class _U:
    id = None
    name = "тест"


@pytest.fixture
def db():
    from app.database import SessionLocal
    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


def _cpc_deal(db):
    """Сделка, у которой ВСЕ базовые строки МП — CPC, есть РК с кликами и нет отправленной сверки."""
    from app.sales.models import SalesDeal
    row = db.execute(text("""
        WITH latest AS (
          SELECT p.deal_id, r.model, row_number() OVER (PARTITION BY p.deal_id, p.group_id ORDER BY p.version DESC) rn
            FROM sales_media_plan_rows r JOIN sales_media_plans p ON p.id = r.plan_id)
        SELECT d.id FROM sales_deals d
         WHERE NOT EXISTS (SELECT 1 FROM final_recon_deals f WHERE f.deal_id = d.id AND f.sent_at IS NOT NULL)
           AND (SELECT count(*) FROM latest l WHERE l.deal_id = d.id AND l.rn = 1) > 0
           AND (SELECT bool_and(upper(l.model) = 'CPC') FROM latest l WHERE l.deal_id = d.id AND l.rn = 1)
           AND EXISTS (SELECT 1 FROM ad_campaign_stat s JOIN ad_campaign c ON c.id = s.campaign_id
                        WHERE c.deal_id = d.id AND s.source IN ('adfox', 'dsp') AND s.clicks > 0)
         ORDER BY d.id LIMIT 1""")).first()
    if not row:
        pytest.skip("на стенде нет CPC-сделки с кликами в статистике")
    return db.get(SalesDeal, row[0])


def test_unit_of_row_model():
    assert CL._unit_of([{"model": "CPC"}]) == "clicks"
    assert CL._unit_of([{"model": "cpc"}, {"model": " CPC "}]) == "clicks"
    assert CL._unit_of([{"model": "ФИКС"}]) == "fix"
    assert CL._unit_of([{"model": "Пакет"}]) == "fix"
    assert CL._unit_of([{"model": "CPM"}]) is None
    assert CL._unit_of([{"model": "CPM"}, {"model": "CPC"}]) is None, "смешанный состав остаётся в показах"
    assert CL._unit_of([{"model": None}]) is None


def test_cpc_closing_counts_clicks_not_shows(db):
    """План и факт — клики: план из объёма МП, факт из статистики; сумма «по факту» — по доле кликов, а не показов."""
    d = _cpc_deal(db)
    st = CL.compute(db, d)
    base = [ln for ln in st["lines"] if ln["kind"] == "base"]
    plan = sum(float(x["volume"] or 0) for x in base)
    assert st["plan_shows"] == round(plan), "план в кликах = объём строк МП"
    assert st["fact_shows"] is not None
    # Факт — клики из статистики, а не показы: у CPC-сделок показов на порядок больше, чем кликов.
    clicks = db.execute(text("""SELECT coalesce(sum(s.clicks), 0) FROM ad_campaign_stat s
                                  JOIN ad_campaign c ON c.id = s.campaign_id
                                 WHERE c.deal_id = :d AND s.source IN ('adfox', 'dsp')"""), {"d": d.id}).scalar()
    assert st["fact_shows"] == round(float(clicks))
    assert st["fact_pct"] == pytest.approx(float(clicks) / plan * 100, abs=0.1)
    assert base[0]["fact"] == round(float(clicks)), "строка МП показывает клики"
    out = CL.set_mode(db, d, "fact", None, _U(), privileged=False)
    assert out["base_ds_net"] == pytest.approx(round(min(float(clicks), plan) / plan * out["base_plan_net"], 2), abs=0.01)
    assert out["ds_volume"] == round(min(float(clicks), plan))


def test_freeze_stores_units_and_reopen_lets_recount(db):
    """«Отправить в ДО» фиксирует числа в тех же единицах; «вернуть в раскладку» (CL.reopen) снимает заморозку —
    цифры считаются заново, подтверждение снимается, пин режима остаётся."""
    d = _cpc_deal(db)
    CL.set_mode(db, d, "plan", None, _U(), privileged=False)
    CL.confirm(db, d, True, _U())
    before = CL.compute(db, d)
    frozen = CL.freeze(db, d, _U())
    assert frozen["frozen"] and frozen["sent_at"] is not None
    assert (frozen["plan_shows"], frozen["fact_shows"], frozen["base_ds_net"]) == \
        (before["plan_shows"], before["fact_shows"], before["base_ds_net"]), "снимок — в единицах строки"
    with pytest.raises(CL.ClosingError):
        CL.confirm(db, d, True, _U())                     # после отправки сверка не подтверждается
    assert CL.reopen(db, d) is True
    st = CL.compute(db, d)
    assert not st["frozen"] and st["sent_at"] is None
    assert not st["confirmed"], "цифры могут измениться — подтверждать заново"
    assert st["mode"] == "plan", "пин режима — выбор аккаунта, а не состояние отправки"
    assert CL.reopen(db, d) is False, "повтор размораживать нечего"
    CL.confirm(db, d, True, _U())                         # после разморозки подтверждение снова доступно
    assert CL.compute(db, d)["confirmed"]
