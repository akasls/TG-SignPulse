from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, Text

from backend.core.database import Base
from backend.utils.time import utc_now_naive


class WorkflowRunHistory(Base):
    """Indexed SQLite table for fast, low-RAM workflow execution history queries & pruning."""

    __tablename__ = "workflow_run_history"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(32), nullable=False, index=True)
    workflow_id = Column(String(64), nullable=False, index=True)
    workflow_name = Column(String(128), nullable=False, default="")
    account_name = Column(String(128), nullable=False, default="", index=True)
    state = Column(String(32), nullable=False, default="finished")
    success = Column(Boolean, nullable=False, default=True, index=True)
    extracted = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now_naive, nullable=False, index=True)

    __table_args__ = (
        Index("ix_wf_hist_wf_created", "workflow_id", "created_at"),
        Index("ix_wf_hist_acc_created", "account_name", "created_at"),
    )
