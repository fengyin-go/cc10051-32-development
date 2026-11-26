"""记录抽取作业领域服务：管理按游标从源系统抽取主数据记录的作业调度与断点。

数据链路位置：主数据采集层，负责消费源系统登记与同步游标状态，
把抽取产物派发给标准化清洗模块。

补数链路：记录抽取作业只能从停滞任务清单的领取记录启动，且只能领用
尚未完成的一段——起点取服务端最新确认进度，迟到回执覆盖过的区间不会重复抽取。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value or default))
    except ValueError:
        return default


class RecordExtractService(BaseModuleService):
    MODULE = "record_extract"
    ENTITY = "抽取作业"
    OPERATION_TERM = "抓取"
    LIST_FIELDS = ["作业名称", "源系统", "实体编码", "抽取范围", "游标位置"]
    REQUIRED_FIELDS = ["作业名称", "源系统", "实体编码"]
    STATUS_ORDER = ["待执行", "执行中", "已完成", "抽取失败"]
    ACTION_RULES = {"启动作业": "执行中", "重试抽取": "抽取失败"}
    NEGATIVE_ACTIONS = []

    # ---- 业务扩展：记录抽取与清洗入链 ----

    def start_with_cursor(self, entry_id: int) -> dict[str, Any]:
        """启动抽取作业，按 sync_cursor 的游标值定位起始位置。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        sys_code = entry.get("源系统", "")
        cursor_row = next((c for c in store.rows("sync_cursor")
                           if c.get("源系统") == sys_code and c.get("status") == "正常"), None)
        cursor_value = str(cursor_row.get("游标值", "0")) if cursor_row else "0"
        entry["游标位置"] = cursor_value
        entry["status"] = "执行中"
        entry["pending"] = True
        return {"ok": True, "cursor": cursor_value}

    def complete_and_advance(self, entry_id: int, record_count: int) -> dict[str, Any]:
        """完成抽取并推进游标，向 std_cleanse 派发清洗任务。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "执行中":
            return {"ok": False, "message": "作业不在执行中状态"}
        entry["status"] = "已完成"
        entry["pending"] = False
        new_cursor = str(int(entry.get("游标位置", "0") or 0) + record_count)
        entry["游标位置"] = new_cursor
        for cur in store.rows("sync_cursor"):
            if cur.get("源系统") == entry.get("源系统"):
                cur["游标值"] = new_cursor
                cur["推进时间"] = datetime.now(timezone.utc).isoformat()
        return {"ok": True, "records": record_count, "cursor": new_cursor}

    def fail_with_retry(self, entry_id: int, reason: str) -> dict[str, Any]:
        """标记抽取失败并写回游标回退标记。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "抽取作业不存在"}
        entry["status"] = "抽取失败"
        entry["abnormal"] = True
        for cur in store.rows("sync_cursor"):
            if cur.get("源系统") == entry.get("源系统"):
                cur["回退标记"] = "是"
                cur["status"] = "已回退"
        return {"ok": False, "message": f"抽取失败: {reason}", "retry_hint": "可执行重试抽取"}

    def dispatch_cleanse(self, entry_id: int) -> int:
        """把抽取结果派发给标准化清洗模块。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None or entry.get("status") != "已完成":
            return 0
        rules = store.rows("std_cleanse")
        enabled = [r for r in rules if r.get("status") == "已启用"
                   and r.get("实体编码") == entry.get("实体编码")]
        dispatched = 0
        for rule in enabled:
            rule.setdefault("待清洗批次", []).append(entry.get("作业名称", ""))
            dispatched += 1
        return dispatched

    def consume_source_config(self, entry_id: int) -> dict[str, Any] | None:
        """读取源系统登记信息，确认抽取目标可用。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        sys_code = entry.get("源系统", "")
        return next((s for s in store.rows("source_system")
                     if s.get("系统标识") == sys_code and s.get("status") == "已接入"), None)

    def batch_extract(self, sys_code: str, entity_code: str, ranges: list[str]) -> list[int]:
        """批量创建抽取作业，一次提交整组作业。"""
        jobs = store.rows(self.MODULE)
        created: list[int] = []
        for rng in ranges:
            job_id = max((int(r.get("id", 0)) for r in jobs), default=0) + 1
            jobs.append({
                "id": job_id,
                "作业名称": f"batch-{entity_code}-{job_id}",
                "源系统": sys_code,
                "实体编码": entity_code,
                "抽取范围": rng,
                "游标位置": "0",
                "status": "待执行",
                "pending": True,
                "abnormal": False,
            })
            created.append(job_id)
        return created

    # ---- 业务扩展：停滞补数领用与确认进度接续 ----

    def start_backfill_from_claim(self, claim_id: int, *, operator: str | None = None) -> dict[str, Any]:
        """从停滞任务清单的领取记录启动补采作业。

        启动时再次核对服务端最新确认进度，只能领用尚未完成的一段：
        - 起点 = 最新确认水位（可能因迟到回执已高于领取时记录的起点）；
        - 终点 = 领取单获准的目标水位；
        - 若区间已被迟到确认完全覆盖，则不创建作业，直接把领取单标记为已闭环。
        """
        claim = next(
            (r for r in store.rows("backfill_claim") if int(r.get("id", 0)) == claim_id),
            None,
        )
        if claim is None:
            return {"ok": False, "message": f"补数领取单 {claim_id} 不存在"}
        if claim.get("status") not in ("待补采",):
            return {"ok": False, "message": f"领取单当前状态为「{claim.get('status')}」，不能重复启动"}

        cursor = store.find("sync_cursor", int(claim["cursor_id"]))
        if cursor is None:
            return {"ok": False, "message": "领取单对应的游标记录已不存在"}

        target = int(claim["target_cursor"])
        latest_confirmed = max(0, _to_int(cursor.get("游标值")))
        start = max(latest_confirmed, int(claim["start_cursor"]))
        if start >= target:
            claim["status"] = "已闭环"
            claim["closed_at"] = _now_iso()
            claim["close_note"] = f"最新确认进度 {latest_confirmed} 已覆盖目标 {target}，无需补采"
            return {
                "ok": True,
                "message": claim["close_note"],
                "claim": claim,
                "job": None,
            }

        jobs = store.rows(self.MODULE)
        job_id = max((int(r.get("id", 0)) for r in jobs), default=0) + 1
        job = {
            "id": job_id,
            "作业名称": f"backfill-{claim['源系统']}-{claim['实体编码']}-{claim_id}",
            "源系统": claim["源系统"],
            "实体编码": claim["实体编码"],
            "抽取范围": f"{start}-{target}",
            "游标位置": str(start),
            "status": "执行中",
            "pending": True,
            "abnormal": False,
            "补数领取单": claim_id,
            "领用起点": start,
            "目标水位": target,
            "领取时确认进度": claim["confirmed_cursor_at_claim"],
            "启动时确认进度": latest_confirmed,
            "operator": operator or claim.get("operator") or "值班操作员",
        }
        jobs.append(job)
        claim["status"] = "补采中"
        claim["job_id"] = job_id
        claim["actual_start_cursor"] = start
        claim["started_at"] = _now_iso()
        return {
            "ok": True,
            "message": f"补采作业已启动，领用未完成区间 {start}-{target}",
            "claim": claim,
            "job": job,
        }

    def confirm_backfill(self, job_id: int, confirmed_to: int) -> dict[str, Any]:
        """确认补采作业进度：消费可追踪的已确认进度，只写实际完成的区间。

        confirmed_to 是本次补数实际做到的水位；服务端把它与游标当前确认水位
        取最大值推进，迟到原作业回执已经覆盖的区间不会被旧停滞结果重新写入。
        """
        job = store.find(self.MODULE, job_id)
        if job is None:
            return {"ok": False, "message": "抽取作业不存在"}
        claim_id = job.get("补数领取单")
        if claim_id is None:
            return {"ok": False, "message": "该作业不是停滞补采作业，不能走补数确认"}
        claim = next(
            (r for r in store.rows("backfill_claim") if int(r.get("id", 0)) == int(claim_id)),
            None,
        )
        if claim is None:
            return {"ok": False, "message": "补数领取单不存在，确认进度无依据"}
        if claim.get("status") == "已闭环" or job.get("status") == "已完成":
            return {
                "ok": False,
                "message": "补采区间已闭环，不能重复确认，已完成区间不会被重新写入",
            }

        target = int(claim["target_cursor"])
        confirmed_to = max(0, _to_int(confirmed_to))
        start = int(job.get("领用起点", claim["start_cursor"]))
        if confirmed_to < start:
            return {"ok": False, "message": f"确认水位 {confirmed_to} 低于领用起点 {start}，进度不可回退"}

        cursor = store.find("sync_cursor", int(claim["cursor_id"]))
        before = _to_int(cursor.get("游标值")) if cursor else 0
        # 与迟到回执竞争时只前移不倒退：实际生效水位取二者最大值。
        effective = max(before, min(confirmed_to, target))
        if cursor is not None:
            cursor["游标值"] = str(effective)
            cursor["推进时间"] = _now_iso()
            if effective >= target:
                cursor["status"] = "正常"
                cursor["回退标记"] = "否"

        finished = effective >= target
        job["游标位置"] = str(effective)
        job["status"] = "已完成" if finished else "执行中"
        job["pending"] = not finished
        job["本次确认水位"] = confirmed_to
        job["生效确认水位"] = effective
        if finished:
            job["完成时间"] = _now_iso()
            claim["status"] = "已闭环"
            claim["closed_at"] = _now_iso()
            claim["final_cursor"] = effective
        else:
            claim["status"] = "补采中"
        return {
            "ok": True,
            "message": (
                f"已确认到 {effective}（目标 {target}）"
                + ("，补采区间闭环" if finished else "，剩余区间继续补采")
            ),
            "before_cursor": before,
            "effective_cursor": effective,
            "claimed_target": target,
            "finished": finished,
            "job": job,
            "claim": claim,
        }
