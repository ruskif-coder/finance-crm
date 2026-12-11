# -*- coding: utf-8 -*-
"""Схема ЭДО, этап 1 (миграция `2026-12-04_edo_stage1.sql`).

Шесть таблиц: конверт, документы конверта, сырые события, курсор, заявки, доп. документы. Здесь только колонки —
правила сборки и переходов живут в `service.py` / `state.py`, чтобы модель не решала за бизнес.
"""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base
# Регистрируем users/справочники до первой записи: FK `created_by` иначе не разрешается в сценариях без app.main.
from app import models as _core_models  # noqa: F401


class EdoMessage(Base):
    __tablename__ = "edo_messages"
    id = Column(Integer, primary_key=True)
    master_deal_id = Column(Integer, ForeignKey("master_deals.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(16), nullable=False)          # старт | пакет | перевыпуск | доп
    message_id = Column(String(80))                    # id сообщения в Диадоке
    state = Column(String(16), nullable=False, default="черновик")   # черновик | отправлен | удалён
    meta = Column(JSONB, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    sent_at = Column(DateTime)


class EdoDocument(Base):
    __tablename__ = "edo_documents"
    id = Column(Integer, primary_key=True)
    message_id = Column(Integer, ForeignKey("edo_messages.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(8), nullable=False)           # ДС | УПД | счёт | доп
    annex_id = Column(Integer, ForeignKey("sales_annexes.id", ondelete="CASCADE"))
    upd_id = Column(Integer, ForeignKey("master_deal_upds.id", ondelete="CASCADE"))
    content_hash = Column(String(64))
    markup = Column(JSONB, nullable=False, default=dict)   # тип/номер/дата/сумма/договор для Диадока
    custom_id = Column(String(200))                        # CustomDocumentId, который мы послали
    entity_id = Column(String(80))                         # EntityId Диадока после PostMessage
    web_link = Column(Text)                                # прямая ссылка на документ в кабинете Диадока
    state = Column(String(24), nullable=False, default="в сообщении")
    sent_at = Column(DateTime)
    signed_at = Column(DateTime)
    reject_reason = Column(Text)
    reject_at = Column(DateTime)
    reject_signer = Column(String(200))
    annul_state = Column(String(24))
    annul_initiator = Column(String(16))                   # мы | контрагент
    annulled_at = Column(DateTime)
    source = Column(String(16), nullable=False, default="поллер")   # поллер | вручную | история
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class EdoAnnulment(Base):
    """Заявка на аннулирование выбранных ДС/УПД; mode=return_1c сразу готовит возврат в работу."""
    __tablename__ = "edo_annulments"
    id = Column(Integer, primary_key=True)
    master_deal_id = Column(Integer, ForeignKey("master_deals.id", ondelete="CASCADE"), nullable=False)
    message_id = Column(Integer, ForeignKey("edo_messages.id", ondelete="SET NULL"))
    document_ids = Column(JSONB, nullable=False, default=list)
    mode = Column(String(16), nullable=False, default="only")
    state = Column(String(24), nullable=False, default="ждёт подписи")
    reason = Column(Text)
    agreement = Column(Boolean, nullable=False, default=False)
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
    confirmed_at = Column(DateTime)
    confirmed_by = Column(Integer, ForeignKey("users.id"))
    closed_at = Column(DateTime)
    error = Column(Text)


class EdoEvent(Base):
    __tablename__ = "edo_events"
    id = Column(Integer, primary_key=True)
    event_id = Column(String(80), nullable=False, unique=True)
    type = Column(String(40), nullable=False)
    message_id = Column(String(80))
    document_id = Column(Integer, ForeignKey("edo_documents.id", ondelete="SET NULL"))
    payload = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class EdoSyncState(Base):
    __tablename__ = "edo_sync_state"
    id = Column(Integer, primary_key=True)
    box_id = Column(String(80), nullable=False, unique=True)
    after_index_key = Column(String(200))
    last_run_at = Column(DateTime)
    last_error = Column(Text)
    pages = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, server_default=func.now())


class EdoRequest(Base):
    __tablename__ = "edo_requests"
    id = Column(Integer, primary_key=True)
    kind = Column(String(16), nullable=False)          # отправить | аннулировать | доп
    master_deal_id = Column(Integer, ForeignKey("master_deals.id", ondelete="CASCADE"), nullable=False)
    message_id = Column(Integer, ForeignKey("edo_messages.id", ondelete="CASCADE"))
    document_id = Column(Integer, ForeignKey("edo_documents.id", ondelete="CASCADE"))
    annulment_id = Column(Integer, ForeignKey("edo_annulments.id", ondelete="SET NULL"))
    reason = Column(Text)
    state = Column(String(40), nullable=False, default="ждёт подписи")
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    closed_at = Column(DateTime)
    closed_by = Column(Integer, ForeignKey("users.id"))


class EdoAttachment(Base):
    __tablename__ = "edo_attachments"
    id = Column(Integer, primary_key=True)
    master_deal_id = Column(Integer, ForeignKey("master_deals.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(32), nullable=False, default="отчёт по РК")
    filename = Column(String(300), nullable=False)
    path = Column(String(500), nullable=False)
    size = Column(Integer)
    content_type = Column(String(120))
    message_id = Column(Integer, ForeignKey("edo_messages.id", ondelete="SET NULL"))
    state = Column(String(16), nullable=False, default="ждёт")   # ждёт | в пакете | отправлен
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())



class EdoApiLog(Base):
    """Сырой журнал HTTP-обмена с Диадоком: каждый запрос, включая 4xx/5xx.

    Пишется из `client._call`; секреты и base64-содержимое вырезаются до записи.
    """
    __tablename__ = "edo_api_log"
    id = Column(Integer, primary_key=True)
    at = Column(DateTime, nullable=False, server_default=func.now())
    method = Column(String(8), nullable=False)
    path = Column(String(200), nullable=False)
    status = Column(Integer)
    ok = Column(Boolean, nullable=False, default=True)
    duration_ms = Column(Integer)
    message_id = Column(String(80))
    deal_code = Column(String(40))
    request = Column(Text)
    response = Column(Text)
    error = Column(Text)
