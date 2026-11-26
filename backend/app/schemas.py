"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class StagnantQueryPayload(BaseModel):
    """停滞任务检索条件：同一组分页核对必须回传同一组条件与快照。"""

    min_idle_minutes: int = Field(default=60, ge=1)
    源系统: str | None = None
    实体编码: str | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=200)
    snapshot_id: int | None = None


class ClaimPayload(BaseModel):
    """领取停滞任务：target_cursor 为操作员获准补采到的目标水位。"""

    target_cursor: int = Field(ge=0)
    operator: str | None = None
    remark: str | None = None


class BackfillStartPayload(BaseModel):
    """从领取记录启动补采作业。"""

    operator: str | None = None
