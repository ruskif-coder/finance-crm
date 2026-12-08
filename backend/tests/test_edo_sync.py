# -*- coding: utf-8 -*-
"""Синхронизация ЭДО: перевод фактов Диадока в наши состояния (план, шаг 5)."""
import pytest

from app.edo import state as S
from app.edo.sync import rejection_reason, state_for


@pytest.mark.parametrize("text,expected", [
    ("Требуется подписать и отправить", S.DOC_IN_MESSAGE),
    ("Отправлен", S.DOC_DELIVERED),
    ("Доставлен", S.DOC_DELIVERED),
    ("Ожидается подпись контрагента", S.DOC_DELIVERED),
    ("Подписан контрагентом", S.DOC_SIGNED),
    ("Документооборот завершен", S.DOC_SIGNED),
    ("Контрагент отказал в подписи", S.DOC_REJECTED),
    ("Ожидается аннулирование", S.DOC_ANNUL_WAIT),
    ("Аннулирован", S.DOC_ANNULLED),
])
def test_state_for(text, expected):
    assert state_for(text) == expected


def test_unknown_fact_does_not_invent_signed():
    assert state_for("Неизвестный статус") == S.DOC_IN_MESSAGE


def test_rejection_reason_is_taken_from_diadoc_or_named_missing():
    assert rejection_reason({"SignatureRejectionInfo": {"ErrorMessage": "неверная дата"}}) == "неверная дата"
    assert rejection_reason({}) == "причина не указана"
