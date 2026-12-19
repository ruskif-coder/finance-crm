# -*- coding: utf-8 -*-
"""Сезонный коэффициент месяца в годовом плане (владелец 29.10.2026): частота на уника задаётся ОДНА на все месяцы
и коэффициентом не множится; CTR, CR и SOV — множатся, цена — нет. Числа руками: k = 1,5 → CTR 0,5 → 0,75, CR 2 → 3,
SOV 10 → 15, частота 3 остаётся 3. Сломать: вернуть "freq" в SEASON_FIELDS — частота станет 4,5.

19.12.2026: в брифе значения лежат тем, что набрал человек, — «0,5», «8%», «1,5». Считаем их
через mp_row.num (запятая/проценты), иначе нецелый CR молча не масштабировался."""
from types import SimpleNamespace

from app.routers.year_plan import _apply_season, mp_parts

FC = {"freq": 3, "ctr": 0.5, "cr": 2, "sov": 10, "price": 100}


def test_frequency_is_one_for_all_months_whatever_the_coefficient():
    out = _apply_season(FC, 1.5)
    assert out["freq"] == 3
    assert (out["ctr"], out["cr"], out["sov"], out["price"]) == (0.75, 3.0, 15.0, 100)


def test_reach_follows_impressions_not_the_season():
    """Охват = показы ÷ частота: при одной частоте месяц с k = 2 и тем же бюджетом даёт тот же охват, а не вдвое меньший."""
    imp = 1_000_000
    assert imp / _apply_season(FC, 2.0)["freq"] == imp / _apply_season(FC, 1.0)["freq"] == 1_000_000 / 3


def test_no_coefficient_leaves_the_forecast_as_is():
    assert _apply_season(FC, 1.0) == FC and _apply_season(FC, 1.0) is not FC


def test_fractional_comma_values_are_scaled():
    """«0,5» — обычный нецелый CR из брифа; раньше float() падал и CR оставался прежним."""
    fc = {"freq": "5", "ctr": "0,8", "cr": "0,5", "sov": "10,5", "price": "100"}
    out = _apply_season(fc, 1.2)
    assert out["cr"] == 0.6
    assert out["ctr"] == 0.96
    assert out["sov"] == 12.6
    assert out["freq"] == "5" and out["price"] == "100"


def test_percent_values_are_scaled_and_dash_is_not_zeroed():
    out = _apply_season({"ctr": "1,5", "cr": "0,75%", "sov": "10%"}, 2.0)
    assert out["ctr"] == 3.0
    assert out["cr"] == 1.5
    assert out["sov"] == 20.0
    assert _apply_season({"cr": "-", "ctr": "0,5"}, 2.0)["cr"] == "-"
    assert _apply_season({"cr": "—"}, 2.0)["cr"] == "—"


def test_mp_parts_scales_fractional_cr_with_comma():
    """Сквозь mp_parts (его едят конвейер и Excel): CR 0,5 × 1,2 = 0,6, а не 0,5."""
    svc = {1: SimpleNamespace(name="Тест-сервис", placement_type="Баннер", calc_form="CPM",
                              separate_price=False, unit_price=300)}
    line = SimpleNamespace(
        year=2098,
        products={"0": [{"ref_id": 1, "type": "service", "amount": 300000, "units": 0}]},
        brief={"seasonality": [1.2] + [None] * 11},
        service_forecast={"service:1": {"ctr": "0,8", "cr": "0,5", "sov": "10", "freq": "5", "price": "100"}},
    )
    rows, _extras = mp_parts(line, 0, svc, {})
    assert len(rows) == 1
    assert rows[0]["forecast"]["cr"] == 0.6
    assert rows[0]["forecast"]["ctr"] == 0.96
    assert rows[0]["forecast"]["sov"] == 12.0
    assert rows[0]["forecast"]["freq"] == "5"
