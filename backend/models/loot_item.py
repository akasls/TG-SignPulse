from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now


class LootItem(Base):
    __tablename__ = "loot_items"

    id = Column(Integer, primary_key=True, index=True)
    workflow_id = Column(String(64), nullable=True, index=True)
    workflow_name = Column(String(128), default="", nullable=False)
    account_name = Column(String(128), default="", nullable=False, index=True)
    source_target = Column(String(160), default="", nullable=False)
    category = Column(String(32), default="voucher", nullable=False, index=True)
    value = Column(Text, nullable=False)
    note = Column(Text, default="", nullable=False)
    status = Column(String(16), default="unused", nullable=False, index=True)
    expires_at = Column(DateTime, nullable=True, index=True)
    reminded_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
