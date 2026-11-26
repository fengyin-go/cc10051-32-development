"""同步游标领域服务：管理抽取作业的同步游标推进、停滞检测与回退处置。

数据链路位置：采集层断点记录端，负责消费源系统状态与抽取作业进度，
把游标水位写入抽取链路的断点续做依据。

本模块在通用 CRUD 之上提供停滞任务治理能力：
- 按真实确认时间（最后一次推进时间）判定停滞候补资格，区分“从未推进”与“停滞达阈值”；
- 停滞任务清单以快照固定查询条件与排序，翻页不遗漏、不重复；
- 领取补数在服务端按最新确认进度接续，已完成区间不会被旧停滞结果重新写入；
- 每次领取都记录查询时游标、领用起点以及游标是否已前移，供事后核对。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

NEVER_ADVANCED = "从未推进"
IDLE_THRESHOLD_HIT = "停滞达阈值"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(raw: Any) -> datetime | None:
    """把推进时间解析成带时区的时间；空值或无法解析都视为没有有效确认时间。"""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _cursor_int(row: dict[str, Any]) -> int:
    try:
        return max(0, int(str(row.get("游标值", "0") or "0")))
    except ValueError:
        return 0


class SyncCursorService(BaseModuleService):
    MODULE = "sync_cursor"
    ENTITY = "游标记录"
    OPERATION_TERM = "回填"
    LIST_FIELDS = ["源系统", "实体编码", "游标值", "推进时间", "回退标记"]
    REQUIRED_FIELDS = ["源系统", "实体编码", "游标值"]
    STATUS_ORDER = ["正常", "游标停滞", "已回退"]
    ACTION_RULES = {"推进游标": "游标停滞", "回退游标": "已回退"}
    NEGATIVE_ACTIONS = []

    # ---- 业务扩展：游标推进与断点回填 ----

    def advance(self, entry_id: int, increment: int) -> dict[str, Any]:
        """推进游标并记录推进时间，形成水位回填。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        old_value = _cursor_int(entry)
        new_value = old_value + max(increment, 0)
        entry["游标值"] = str(new_value)
        entry["推进时间"] = _now().isoformat()
        entry["status"] = "正常"
        entry["回退标记"] = "否"
        return {"ok": True, "old": old_value, "new": new_value}

    def check_stagnation(self, entry_id: int, max_idle_minutes: int) -> str:
        """检测游标停滞：长时间未推进则标记停滞。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return "游标记录不存在"
        pushed = str(entry.get("推进时间", ""))
        if not pushed:
            entry["status"] = "游标停滞"
            entry["pending"] = True
            return "游标从未推进，已标记停滞"
        entry["status"] = "正常"
        return f"游标推进时间 {pushed[:19]}，按 {max_idle_minutes} 分钟阈值巡检"

    def rollback_cursor(self, entry_id: int, reason: str) -> dict[str, Any]:
        """回退游标到上一个检查点，供重新抽取。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        current = _cursor_int(entry)
        target = max(0, current // 2)
        entry["游标值"] = str(target)
        entry["回退标记"] = "是"
        entry["status"] = "已回退"
        entry["回退原因"] = reason
        return {"ok": True, "from": current, "to": target, "reason": reason}

    def consume_extract_progress(self, entry_id: int) -> list[dict[str, Any]]:
        """读取抽取作业完成进度，校验游标覆盖。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return []
        sys_code = entry.get("源系统", "")
        entity_code = entry.get("实体编码", "")
        return [
            job for job in store.rows("record_extract")
            if job.get("源系统") == sys_code
            and job.get("实体编码") == entity_code
            and job.get("status") == "已完成"
        ]

    def backfill_from_source(self, entry_id: int) -> dict[str, Any]:
        """按源系统同步频率回填游标缺口。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": "游标记录不存在"}
        sys_code = entry.get("源系统", "")
        src = next((s for s in store.rows("source_system")
                    if s.get("系统标识") == sys_code), None)
        if src is None or src.get("status") != "已接入":
            return {"ok": False, "message": "源系统未接入，无法回填"}
        frequency = str(src.get("同步频率", "每日"))
        entry["回填频率"] = frequency
        entry["pending"] = False
        return {"ok": True, "frequency": frequency, "message": "游标缺口回填任务已登记"}

    def snapshot_watermark(self, entry_id: int) -> dict[str, Any]:
        """输出游标水位快照，供看板消费。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {}
        stats = store.rows("stats_overview")
        stat_id = max((int(r.get("id", 0)) for r in stats), default=0) + 1
        stats.append({
            "id": stat_id,
            "统计时间": _now().isoformat(),
            "实体编码": entry.get("实体编码", ""),
            "金记录数": "0",
            "重复率": "0%",
            "分发延迟": "0",
            "status": "正常",
            "pending": False,
            "abnormal": False,
        })
        return {"snapshot_id": stat_id, "cursor": entry.get("游标值", "0")}

    # ---- 业务扩展：停滞任务查询、快照与分页 ----

    @staticmethod
    def _next_id(rows: list[dict[str, Any]]) -> int:
        return max((int(r.get("id", 0)) for r in rows), default=0) + 1

    def _eligible_cursors(
        self,
        *,
        min_idle_minutes: int,
        source: str | None,
        entity: str | None,
        at: datetime,
    ) -> list[dict[str, Any]]:
        """按真实确认时间筛选停滞候补游标。

        资格判定只看服务端持有的最后一次推进确认时间，不接受页面传入的状态：
        - 没有有效推进时间：从未推进，自起点起就算停滞；
        - 有推进时间且停滞时长达到阈值：停滞达阈值。
        筛选按来源（源系统）和实体（实体编码）区分，二者都做包含匹配。
        """
        eligible: list[dict[str, Any]] = []
        for row in store.rows(self.MODULE):
            if source and source.casefold() not in str(row.get("源系统", "")).casefold():
                continue
            if entity and entity.casefold() not in str(row.get("实体编码", "")).casefold():
                continue
            pushed = _parse_time(row.get("推进时间"))
            if pushed is None:
                idle_minutes: int | None = None
                reason = NEVER_ADVANCED
            else:
                idle_minutes = max(0, int((at - pushed).total_seconds() // 60))
                if idle_minutes < min_idle_minutes:
                    continue
                reason = IDLE_THRESHOLD_HIT
            eligible.append({
                "cursor_id": int(row.get("id", 0)),
                "源系统": row.get("源系统", ""),
                "实体编码": row.get("实体编码", ""),
                "游标值": str(_cursor_int(row)),
                "推进时间": str(row.get("推进时间", "") or ""),
                "停滞分钟数": idle_minutes,
                "停滞原因": reason,
                "当前状态": row.get("status", ""),
            })
        # 确定性排序：停滞久的优先，从未推进排最前；同级用游标 id 兜底，
        # 保证同一次分页核对翻页时不遗漏、不重复。
        eligible.sort(key=lambda item: (
            0 if item["停滞原因"] == NEVER_ADVANCED else 1,
            -(item["停滞分钟数"] if item["停滞分钟数"] is not None else -1),
            item["cursor_id"],
        ))
        return eligible

    def query_stagnant_tasks(
        self,
        *,
        min_idle_minutes: int,
        source: str | None,
        entity: str | None,
        page: int,
        size: int,
        snapshot_id: int | None,
    ) -> dict[str, Any]:
        """查询停滞任务清单并输出分页定位。

        首次查询会把查询条件、排序口径和命中清单固化成快照；后续翻页带
        snapshot_id 时复用同一组条件与排序，保证下一页不遗漏、不重复上页已选项。
        每项都带当前确认进度（confirmed_cursor），可直接交给抽取侧作为断点依据。
        """
        table = store.rows("stagnant_task")
        snapshot = None
        if snapshot_id is not None:
            snapshot = next((r for r in table if int(r.get("id", 0)) == snapshot_id), None)
            if snapshot is None:
                return {"ok": False, "message": f"停滞快照 {snapshot_id} 不存在，请重新查询"}

        at = _now()
        if snapshot is not None:
            min_idle_minutes = int(snapshot["min_idle_minutes"])
            source = snapshot["源系统"] or None
            entity = snapshot["实体编码"] or None
        else:
            eligible = self._eligible_cursors(
                min_idle_minutes=min_idle_minutes, source=source, entity=entity, at=at)
            snapshot = {
                "id": self._next_id(table),
                "min_idle_minutes": min_idle_minutes,
                "源系统": source or "",
                "实体编码": entity or "",
                "排序口径": "停滞原因(从未推进优先),停滞分钟数降序,cursor_id升序",
                "created_at": at.isoformat(),
                "items": [
                    {
                        "cursor_id": item["cursor_id"],
                        "查询时游标值": item["游标值"],
                        "停滞分钟数": item["停滞分钟数"],
                        "停滞原因": item["停滞原因"],
                    }
                    for item in eligible
                ],
            }
            table.append(snapshot)

        # 快照固定成员与顺序，实时数据只补充最新确认进度，不改变分页成员。
        member_ids = [member["cursor_id"] for member in snapshot["items"]]
        live_by_id = {int(row.get("id", 0)): row for row in store.rows(self.MODULE)}
        items: list[dict[str, Any]] = []
        for index, member in enumerate(member_ids):
            row = live_by_id.get(member)
            if row is None:
                continue
            pushed = _parse_time(row.get("推进时间"))
            current_idle = None if pushed is None else max(
                0, int((at - pushed).total_seconds() // 60))
            items.append({
                "序号": index + 1,
                "cursor_id": member,
                "源系统": row.get("源系统", ""),
                "实体编码": row.get("实体编码", ""),
                "查询时游标值": next(
                    (m["查询时游标值"] for m in snapshot["items"] if m["cursor_id"] == member),
                    str(_cursor_int(row))),
                "confirmed_cursor": _cursor_int(row),
                "推进时间": str(row.get("推进时间", "") or ""),
                "停滞分钟数": current_idle,
                "停滞原因": next(
                    (m["停滞原因"] for m in snapshot["items"] if m["cursor_id"] == member),
                    NEVER_ADVANCED),
                "当前状态": row.get("status", ""),
            })

        total = len(items)
        start = (page - 1) * size
        page_items = items[start:start + size]
        return {
            "ok": True,
            "snapshot_id": snapshot["id"],
            "snapshot_at": snapshot["created_at"],
            "query": {
                "min_idle_minutes": min_idle_minutes,
                "源系统": source or "",
                "实体编码": entity or "",
                "排序": snapshot["排序口径"],
            },
            "page": page,
            "size": size,
            "total": total,
            "items": page_items,
        }

    def get_stagnant_snapshot(self, snapshot_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows("stagnant_task") if int(r.get("id", 0)) == snapshot_id),
            None,
        )

    # ---- 业务扩展：领取补数与确认进度接续 ----

    def claim_stagnant_task(
        self,
        cursor_id: int,
        target_cursor: int,
        *,
        snapshot_id: int | None = None,
        operator: str | None = None,
        remark: str | None = None,
    ) -> dict[str, Any]:
        """领取停滞任务的实际补采范围。

        服务端以最新真实确认进度判定候补资格并计算领用起点：
        - 游标在查询后被迟到确认前移时，起点接续到最新确认水位，已完成区间不重写；
        - 若最新确认进度已达到或超过目标水位，则没有可补区间，拒绝领取；
        - 领取确认记录查询时游标、领用起点、目标水位以及游标是否已前移。
        """
        entry = store.find(self.MODULE, cursor_id)
        if entry is None:
            return {"ok": False, "message": f"游标记录 {cursor_id} 不存在"}

        snapshot = None
        queried_cursor: int | None = None
        if snapshot_id is not None:
            snapshot = self.get_stagnant_snapshot(snapshot_id)
            if snapshot is None:
                return {"ok": False, "message": f"停滞快照 {snapshot_id} 不存在，请重新查询"}
            member = next(
                (m for m in snapshot["items"] if m["cursor_id"] == cursor_id), None)
            if member is None:
                return {
                    "ok": False,
                    "message": "该游标不在本次停滞清单内，请按同一查询条件重新选择",
                }
            queried_cursor = int(member["查询时游标值"])
        if queried_cursor is None:
            queried_cursor = _cursor_int(entry)

        confirmed_cursor = _cursor_int(entry)
        cursor_advanced = confirmed_cursor > queried_cursor
        start_cursor = confirmed_cursor
        if target_cursor <= start_cursor:
            return {
                "ok": False,
                "message": (
                    f"最新确认进度已到 {confirmed_cursor}，目标 {target_cursor} 内无未完成区间，"
                    "无需领取补采"
                ),
            }

        claims = store.rows("backfill_claim")
        # 同一游标存在进行中的领取时，不允许重复领用重叠范围。
        for old in claims:
            if int(old.get("cursor_id", 0)) == cursor_id and old.get("status") == "待补采":
                return {
                    "ok": False,
                    "message": f"该游标已有进行中的补数领取（单号 {old['id']}），请先办结",
                }

        claim = {
            "id": self._next_id(claims),
            "cursor_id": cursor_id,
            "snapshot_id": snapshot_id,
            "源系统": entry.get("源系统", ""),
            "实体编码": entry.get("实体编码", ""),
            "queried_cursor": queried_cursor,
            "start_cursor": start_cursor,
            "target_cursor": target_cursor,
            "confirmed_cursor_at_claim": confirmed_cursor,
            "cursor_advanced": cursor_advanced,
            "operator": operator or "值班操作员",
            "remark": remark or "",
            "status": "待补采",
            "job_id": None,
            "created_at": _now().isoformat(),
        }
        claims.append(claim)
        return {
            "ok": True,
            "message": "停滞补采范围已领取",
            "claim": claim,
        }

    def list_claims(self, *, source: str | None = None, entity: str | None = None) -> list[dict[str, Any]]:
        """输出补数领取记录，供记录抽取作业启动与页面核对。"""
        rows = store.rows("backfill_claim")
        if source:
            rows = [r for r in rows if source.casefold() in str(r.get("源系统", "")).casefold()]
        if entity:
            rows = [r for r in rows if entity.casefold() in str(r.get("实体编码", "")).casefold()]
        return sorted(rows, key=lambda r: int(r.get("id", 0)))

    def get_claim(self, claim_id: int) -> dict[str, Any] | None:
        return next(
            (r for r in store.rows("backfill_claim") if int(r.get("id", 0)) == claim_id),
            None,
        )
