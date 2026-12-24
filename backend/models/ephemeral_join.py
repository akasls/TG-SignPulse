from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now


class EphemeralJoin(Base):
    __tablename__ = "ephemeral_joins"

    id = Column(Integer, primary_key=True, index=True)
    account_name = Column(String(128), nullable=False, index=True)
    chat_id = Column(String(64), nullable=False)
    chat_title = Column(String(160), nullable=False, default="")
    chat_username = Column(String(128), nullable=False, default="")
    workflow_id = Column(String(64), nullable=True)
    workflow_name = Column(String(128), nullable=False, default="")
    status = Column(String(24), nullable=False, default="active", index=True)
    auto_muted = Column(Boolean, nullable=False, default=False)
    auto_archived = Column(Boolean, nullable=False, default=False)
    leave_after_at = Column(DateTime, nullable=True, index=True)
    left_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
