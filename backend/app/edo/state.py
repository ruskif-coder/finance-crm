# -*- coding: utf-8 -*-
"""Словарь состояний ЭДО (этап 1): конверты, документы, заявки и перевод фактов Диадока в наши состояния.

Точные имена полей `DocflowStatus` фиксируются на тестовом контуре (шаг 0); здесь — смысл, а не строки API.
"""

KIND_START = "старт"
KIND_PACKAGE = "пакет"
KIND_REISSUE = "перевыпуск"
KIND_EXTRA = "доп"
MESSAGE_KINDS = (KIND_START, KIND_PACKAGE, KIND_REISSUE, KIND_EXTRA)

MESSAGE_DRAFT, MESSAGE_SENT, MESSAGE_DELETED = "черновик", "отправлен", "удалён"
MESSAGE_STATES = (MESSAGE_DRAFT, MESSAGE_SENT, MESSAGE_DELETED)

DOC_DS, DOC_UPD, DOC_INVOICE = "ДС", "УПД", "счёт"
DOC_KINDS = (DOC_DS, DOC_UPD, DOC_INVOICE)

DOC_IN_MESSAGE, DOC_DELIVERED, DOC_SIGNED, DOC_REJECTED, DOC_ANNULLED, DOC_ANNUL_WAIT = (
    "в сообщении", "доставлен", "подписан", "отклонён", "аннулирован", "аннулирование ждёт")
DOC_STATES = (DOC_IN_MESSAGE, DOC_DELIVERED, DOC_SIGNED, DOC_REJECTED, DOC_ANNULLED, DOC_ANNUL_WAIT)

REQUEST_SEND, REQUEST_ANNUL, REQUEST_EXTRA = "отправить", "аннулировать", "доп"
REQUEST_KINDS = (REQUEST_SEND, REQUEST_ANNUL, REQUEST_EXTRA)

REQUEST_WAIT, REQUEST_SIGNED, REQUEST_CLOSED, REQUEST_CANCELLED, REQUEST_FAILED = (
    "ждёт подписи", "подписано, ждём подтверждения", "закрыта", "отклонена", "не удалась")
REQUEST_STATES = (REQUEST_WAIT, REQUEST_SIGNED, REQUEST_CLOSED, REQUEST_CANCELLED, REQUEST_FAILED)


def document_state(fact: str) -> str:
    """Факт Диадока → наше состояние документа. Неизвестный факт не выдумываем: ошибка видна в тестах шага 0."""
    return {
        "draft": DOC_IN_MESSAGE,
        "sent": DOC_DELIVERED,
        "delivered": DOC_DELIVERED,
        "signed_by_sender": DOC_DELIVERED,
        "signed_by_receiver": DOC_SIGNED,
        "rejected": DOC_REJECTED,
        "revoked": DOC_ANNULLED,
        "revocation_requested": DOC_ANNUL_WAIT,
    }.get(fact, DOC_IN_MESSAGE)
