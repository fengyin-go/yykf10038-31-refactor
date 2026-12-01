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


# --- 关系版本 / 地点补正 / 联动核查 ---

class CorrectionPayload(BaseModel):
    """登记地点补正；confirm=False（默认）时只登记，不改变任何关系版本。"""
    observation_id: int
    to_route_id: int | None = None
    to_route_name: str | None = None
    to_location: str | None = None
    submitted_by: str = ""
    remark: str | None = None
    idempotency_key: str | None = None
    # 兼容一次性提交：显式确认时才立即生成新关系版本。
    confirm: bool = False


class CorrectionDecisionPayload(BaseModel):
    operator: str = ""
    remark: str | None = None


class CheckOpenPayload(BaseModel):
    route_id: int | None = None
    region: str | None = None
    scope: str | None = None
    title: str | None = None
    operator: str = ""
    # 指定关系版本打开核查；缺省固定当前生效版本。
    version: int | None = None
    idempotency_key: str | None = None


class CheckActionPayload(BaseModel):
    operator: str = ""
    remark: str | None = None


class CheckAuditPayload(BaseModel):
    operator: str = ""
    remark: str | None = None
    # 本次审核采用/计入的已确认地点补正编号。
    accept_correction_ids: list[int] = Field(default_factory=list)
