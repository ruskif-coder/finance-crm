# -*- coding: utf-8 -*-
"""Банки и их счета (владелец 09.12.2026): один банк — несколько расчётных счетов.

Старая `bank_balances` — только архив миграции; код читает эти таблицы. `operations.bank` остаётся строкой
для истории и отчётов по банкам, рядом `operations.bank_account_id` — выбранный счёт.
"""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import relationship

from app.database import Base


class Bank(Base):
    __tablename__ = "banks"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False, unique=True)
    kind = Column(String(8), nullable=False, default="bank")          # bank | cash
    color = Column(String(7), nullable=False, default="#8B93A6")
    sort_order = Column(Integer, nullable=False, default=100)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime)
    accounts = relationship("BankAccount", back_populates="bank", order_by="BankAccount.sort_order, BankAccount.id",
                            passive_deletes=True)


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    id = Column(Integer, primary_key=True)
    bank_id = Column(Integer, ForeignKey("banks.id", ondelete="RESTRICT"), nullable=False)
    name = Column(String(120), nullable=False)
    kind = Column(String(8), nullable=False, default="calc")          # calc | cash
    currency = Column(String(3), nullable=False, default="RUB")
    own_company_id = Column(Integer, ForeignKey("counterparties.id", ondelete="SET NULL"))
    opening_balance = Column(Float, nullable=False, default=0)
    rs = Column(String(20))
    bik = Column(String(9))
    bank_full_name = Column(String(255))
    bank_city = Column(String(255))
    ks = Column(String(20))
    comment = Column(Text)
    is_primary = Column(Boolean, nullable=False, default=False)
    export_payments = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)
    sort_order = Column(Integer, nullable=False, default=100)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime)
    bank = relationship("Bank", back_populates="accounts")
