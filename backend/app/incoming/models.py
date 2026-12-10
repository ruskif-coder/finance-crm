# -*- coding: utf-8 -*-
"""Входящие ЭДО: пакет сообщения и строки таблицы документа."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship

from app.database import Base


class IncomingPackage(Base):
    __tablename__ = "incoming_packages"

    id = Column(Integer, primary_key=True)
    message_id = Column(String(80), unique=True)
    letter_id = Column(String(80))
    box_id = Column(String(200))
    source = Column(String(16), nullable=False, default="diadoc")
    supplier_inn = Column(String(12))
    supplier_kpp = Column(String(9))
    supplier_name = Column(String(500))
    supplier_id = Column(Integer, ForeignKey("counterparties.id", ondelete="SET NULL"))
    service_month = Column(String(7))
    service_month_source = Column(String(24))
    group_evidence = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    status = Column(String(24), nullable=False, default="получен")
    total = Column(Numeric(14, 2))
    vat = Column(Numeric(14, 2))
    currency = Column(String(3), nullable=False, default="RUB")
    received_at = Column(DateTime, nullable=False, server_default=text("now()"))
    approved_at = Column(DateTime)
    approved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))
    comment = Column(Text)
    created_at = Column(DateTime, nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime, nullable=False, server_default=text("now()"))

    documents = relationship("DiadocDocument", back_populates="package",
                             cascade="all, delete-orphan", order_by="DiadocDocument.id")


class IncomingDocumentItem(Base):
    __tablename__ = "incoming_document_items"

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("diadoc_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    no = Column(Integer)
    description = Column(Text, nullable=False)
    qty = Column(Numeric(14, 3))
    unit = Column(String(32))
    price = Column(Numeric(14, 2))
    sum = Column(Numeric(14, 2))
    vat = Column(Numeric(14, 2))
    total = Column(Numeric(14, 2))
    vat_rate = Column(String(12))
    confidence = Column(Numeric(4, 3))
    raw = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))

    document = relationship("DiadocDocument", back_populates="items")


class IncomingSyncState(Base):
    __tablename__ = "incoming_sync_state"

    box_id = Column(String(200), primary_key=True)
    after_index_key = Column(Text)
    last_run_at = Column(DateTime)
    last_error = Column(Text)
    pages = Column(Integer, nullable=False, default=0)
