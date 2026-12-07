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
    code: str | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 夜班代办核验上下文：应急救护「开始救护」时核验临时代班回执与实际经办人
    actor_id: str | None = None
    actor_name: str | None = None
    receipt_no: str | None = None
    auth_mode: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    now: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
