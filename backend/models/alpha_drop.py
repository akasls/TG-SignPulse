from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now


class AlphaDrop(Base):
    __tablename__ = "alpha_drops"

    id = Column(Integer, primary_key=True, index=True)
    fingerprint = Column(String(64), nullable=False, index=True)
    title = Column(String(160), nullable=False, default="")
    summary = Column(Text, nullable=False, default="")
    category = Column(String(32), nullable=False, default="airdrop")
    score = Column(Integer, nullable=False, default=5)
    source_chat = Column(String(128), nullable=False, default="")
    source_url = Column(String(500), nullable=False, default="")
    bot_links_json = Column(Text, nullable=False, default="[]")
    deadline_hint = Column(String(80), nullable=False, default="")
    raw_text = Column(Text, nullable=False, default="")
    status = Column(String(24), nullable=False, default="new", index=True)
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
