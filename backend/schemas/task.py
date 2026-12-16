from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, field_validator

from backend.utils.names import validate_storage_name

try:
    from pydantic import ConfigDict
except ImportError:  # pragma: no cover - pydantic v1 compatibility
    ConfigDict = None

_PYDANTIC_V2 = hasattr(BaseModel, "model_validate")


class TaskBase(BaseModel):
    name: str  # 对应 tg-signer 的 task_name
    cron: str
    account_id: int

    @field_validator("name")
    @classmethod
    def _validate_task_name(cls, v: str) -> str:
        clean = validate_storage_name(v, field_name="name")
        if clean.startswith("-"):
            raise ValueError("任务名称不能以 '-' 开头")
        return clean


class TaskCreate(TaskBase):
    enabled: bool = True


class TaskUpdate(BaseModel):
    name: Optional[str] = None
    cron: Optional[str] = None
    enabled: Optional[bool] = None
    account_id: Optional[int] = None


class TaskOut(TaskBase):
    id: int
    enabled: bool
    last_run_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    if _PYDANTIC_V2 and ConfigDict is not None:
        model_config = ConfigDict(from_attributes=True)
    else:
        class Config:
            orm_mode = True
