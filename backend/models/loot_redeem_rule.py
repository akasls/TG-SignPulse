from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from backend.core.database import Base
from backend.utils.time import utc_now


class LootRedeemRule(Base):
    __tablename__ = "loot_redeem_rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(80), nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=True)
    category_filter = Column(String(32), nullable=False, default="")
    source_workflow_id = Column(String(64), nullable=True)
    value_regex = Column(String(200), nullable=False, default="")
    target_workflow_id = Column(String(64), nullable=False)
    account_mode = Column(String(24), nullable=False, default="same")
    auto_mark_used = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
