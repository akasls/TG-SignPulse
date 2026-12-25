from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now


class ProxyNode(Base):
    __tablename__ = "proxy_nodes"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(80), nullable=False, default="")
    url = Column(Text, nullable=False)
    protocol = Column(String(16), nullable=False, default="http")
    status = Column(String(16), nullable=False, default="unknown", index=True)
    latency_ms = Column(Integer, nullable=True)
    exit_ip = Column(String(64), nullable=False, default="")
    country = Column(String(32), nullable=False, default="")
    fail_count = Column(Integer, nullable=False, default=0)
    check_count = Column(Integer, nullable=False, default=0)
    success_count = Column(Integer, nullable=False, default=0)
    flood_count = Column(Integer, nullable=False, default=0)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    last_checked_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
