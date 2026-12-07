"""夜班代办授权接口：回执签发/签收/派出/撤回、开始救护核验与受理、交回、措施补交、审计回查。

路由前缀 /api/delegation；在路由汇总中先于通用 /api/{module} 注册。
所有业务判定失败均返回 HTTP 200 + {"ok": false, "code": ...}，与资源动作契约一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.delegation import night_delegation

router = APIRouter(prefix="/api/delegation", tags=["夜班代办授权"])


class ReceiptCreatePayload(BaseModel):
    delegate_name: str
    zone_code: str
    risk_refs: list[str] = Field(default_factory=list)
    delegate_id: str | None = None
    original_id: str | None = None
    original_name: str | None = None
    shift_start: str | None = None
    shift_end: str | None = None
    shift_code: str | None = None
    shift_label: str | None = None
    reason: str | None = None
    actor_id: str | None = None
    actor_name: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    now: str | None = None


class ReceiptActionPayload(BaseModel):
    actor_id: str | None = None
    actor_name: str | None = None
    reason: str | None = None
    note: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    now: str | None = None


class VerifyPayload(BaseModel):
    task_ref: str
    receipt_no: str | None = None
    actor_id: str | None = None
    actor_name: str | None = None
    auth_mode: str | None = None
    now: str | None = None


class AcceptPayload(BaseModel):
    task_ref: str
    receipt_no: str | None = None
    actor_id: str | None = None
    actor_name: str | None = None
    auth_mode: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    note: str | None = None
    now: str | None = None


class HandbackPayload(BaseModel):
    task_ref: str
    actor_id: str | None = None
    actor_name: str | None = None
    to_actor_id: str | None = None
    to_actor_name: str | None = None
    note: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    now: str | None = None


class MeasurePayload(BaseModel):
    task_ref: str | None = None  # 以路径参数为准
    content: str
    kind: str = "处置措施"
    actor_id: str | None = None
    actor_name: str | None = None
    device_id: str | None = None
    request_key: str | None = None
    now: str | None = None


@router.get("/meta")
def delegation_meta() -> dict[str, Any]:
    """场区、人员、任务台账与每个任务的当前有效经办人、交回指引。"""
    return night_delegation.meta()


@router.get("/receipts")
def list_receipts(zone: str | None = None, status: str | None = None) -> dict[str, Any]:
    items = night_delegation.list_receipts(zone_code=zone, status=status)
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/receipts")
def create_receipt(payload: ReceiptCreatePayload) -> dict[str, Any]:
    return night_delegation.create_receipt(payload.model_dump())


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = night_delegation.get_receipt(receipt_no)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"临时代班回执 {receipt_no} 不存在")
    return {"ok": True, "receipt": receipt}


@router.post("/receipts/{receipt_no}/sign")
def sign_receipt(receipt_no: str, payload: ReceiptActionPayload) -> dict[str, Any]:
    return night_delegation.transition_receipt(receipt_no, "sign", payload.model_dump())


@router.post("/receipts/{receipt_no}/dispatch")
def dispatch_receipt(receipt_no: str, payload: ReceiptActionPayload) -> dict[str, Any]:
    return night_delegation.transition_receipt(receipt_no, "dispatch", payload.model_dump())


@router.post("/receipts/{receipt_no}/revoke")
def revoke_receipt(receipt_no: str, payload: ReceiptActionPayload) -> dict[str, Any]:
    """原班回岗撤回代班：回执立即失效，但不抹除已原子受理的现场结果。"""
    return night_delegation.transition_receipt(receipt_no, "revoke", payload.model_dump())


@router.post("/verify")
def verify_authority(payload: VerifyPayload) -> dict[str, Any]:
    """应急救护开始救护前的代班权限核验入口（只核验，不产生受理）。"""
    return night_delegation.verify(payload.model_dump())


@router.post("/accept")
def accept_rescue(payload: AcceptPayload) -> dict[str, Any]:
    """开始救护 + 凭回执/原班权限受理：并发仲裁唯一经办人、幂等保留实际结果。"""
    return night_delegation.accept_rescue(payload.model_dump())


@router.get("/tasks/{task_ref}")
def get_task(task_ref: str) -> dict[str, Any]:
    task = night_delegation.task_detail(task_ref)
    if task is None:
        raise HTTPException(status_code=404, detail=f"夜班高风险任务 {task_ref} 不存在")
    return {"ok": True, "task": task}


@router.get("/tasks/{task_ref}/handback-guide")
def handback_guide(task_ref: str) -> dict[str, Any]:
    if not night_delegation.task_exists(task_ref):
        raise HTTPException(status_code=404, detail=f"夜班高风险任务 {task_ref} 不存在")
    return {"ok": True, "guide": night_delegation.handback_guide(task_ref)}


@router.post("/handback")
def handback(payload: HandbackPayload) -> dict[str, Any]:
    """在现场经办人交回责任；登记后原班可凭直接办理权重新受理。"""
    return night_delegation.handback(payload.model_dump())


@router.post("/tasks/{task_ref}/measures")
def submit_measure(task_ref: str, payload: MeasurePayload) -> dict[str, Any]:
    """提交第一项措施/现场准备（含另一组补交），关联风险处置记录与风险评估交班。"""
    body = payload.model_dump()
    body["task_ref"] = task_ref
    return night_delegation.submit_measure(task_ref, body)


@router.get("/events")
def list_events(
    task_ref: str | None = None,
    receipt_no: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    items = night_delegation.list_events(task_ref=task_ref, receipt_no=receipt_no, limit=limit)
    return {"ok": True, "items": items, "total": len(items)}
