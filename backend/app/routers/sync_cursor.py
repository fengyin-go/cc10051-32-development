"""同步游标停滞治理路由：停滞任务查询、快照分页、补数领取与抽取接续。

与通用资源路由分开注册，路径显式挂在 sync_cursor / record_extract 名下，
业务判断全部留在领域服务，路由层只做参数解包和结果翻译。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionResult, BackfillStartPayload, ClaimPayload, StagnantQueryPayload
from app.services.record_extract import RecordExtractService
from app.services.sync_cursor import SyncCursorService

router = APIRouter(prefix="/api", tags=["停滞游标补数"])

cursor_service = SyncCursorService()
extract_service = RecordExtractService()


@router.post("/sync_cursor/stagnant-tasks/query")
def query_stagnant_tasks(payload: StagnantQueryPayload) -> dict[str, Any]:
    """断点数据查询：按停滞时长、来源和实体检索停滞任务并定位分页。"""
    result = cursor_service.query_stagnant_tasks(
        min_idle_minutes=payload.min_idle_minutes,
        source=payload.源系统,
        entity=payload.实体编码,
        page=payload.page,
        size=payload.size,
        snapshot_id=payload.snapshot_id,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/sync_cursor/stagnant-tasks/snapshots/{snapshot_id}")
def get_stagnant_snapshot(snapshot_id: int) -> dict[str, Any]:
    """核对某次分页使用的查询条件、排序口径与快照成员。"""
    snapshot = cursor_service.get_stagnant_snapshot(snapshot_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"停滞快照 {snapshot_id} 不存在")
    return snapshot


@router.post("/sync_cursor/{cursor_id}/advance")
def advance_cursor(cursor_id: int, increment: int = Query(..., ge=0)) -> ActionResult:
    """原作业回执到达时推进游标并刷新真实确认时间（模拟迟到确认入口）。"""
    result = cursor_service.advance(cursor_id, increment)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=result.get("message", ""),
        entry=result if result.get("ok") else None,
    )


@router.post("/sync_cursor/{cursor_id}/stagnant-claims")
def claim_stagnant_task(
    cursor_id: int,
    payload: ClaimPayload,
    snapshot_id: int | None = Query(default=None),
) -> ActionResult:
    """领取停滞任务的实际补采范围，确认记录游标是否已前移与领用起点。"""
    result = cursor_service.claim_stagnant_task(
        cursor_id,
        payload.target_cursor,
        snapshot_id=snapshot_id,
        operator=payload.operator,
        remark=payload.remark,
    )
    return ActionResult(
        ok=bool(result.get("ok")),
        message=result.get("message", ""),
        entry=result.get("claim"),
    )


@router.get("/sync_cursor/stagnant-claims")
def list_stagnant_claims(
    源系统: str | None = Query(default=None),
    实体编码: str | None = Query(default=None),
) -> dict[str, Any]:
    """补数领取记录清单，可按来源和实体核对每次领用依据。"""
    items = cursor_service.list_claims(source=源系统, entity=实体编码)
    return {"items": items, "total": len(items)}


@router.get("/sync_cursor/stagnant-claims/{claim_id}")
def get_stagnant_claim(claim_id: int) -> dict[str, Any]:
    claim = cursor_service.get_claim(claim_id)
    if claim is None:
        raise HTTPException(status_code=404, detail=f"补数领取单 {claim_id} 不存在")
    return claim


@router.post("/record_extract/backfill-claims/{claim_id}/start")
def start_backfill_job(claim_id: int, payload: BackfillStartPayload) -> ActionResult:
    """记录抽取作业从停滞任务清单领取实际补采范围，只领用尚未完成的一段。"""
    result = extract_service.start_backfill_from_claim(claim_id, operator=payload.operator)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=result.get("message", ""),
        entry=result.get("job") or result.get("claim"),
    )


@router.post("/record_extract/{job_id}/backfill-confirm")
def confirm_backfill_job(
    job_id: int,
    confirmed_to: int = Query(..., ge=0),
) -> ActionResult:
    """确认补采实际进度，消费可追踪的已确认进度，已完成区间不按旧停滞结果重写。"""
    result = extract_service.confirm_backfill(job_id, confirmed_to)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=result.get("message", ""),
        entry=result.get("job"),
    )
