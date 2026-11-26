"""端到端场景验证：停滞游标按时长检索、领取、迟到确认与补采接续。

运行前提：先在 backend 目录启动干净服务（./run.sh 或 uvicorn app.main:app --port 8021），
再执行 .venv/bin/python tests/e2e_scenario.py。脚本会改动内存数据，需与 e2e_edge.py
分别在各自的干净服务上运行。

覆盖题面链路：
1. 操作员按停滞时长找到游标 200（ERP/CUSTOMER）并翻页，同一快照条件不重不漏；
2. 提交补采前原作业确认迟到，游标从 200 前移到 220；
3. 按原检索结果继续提交：服务端用更新后的缺口接续，记录游标已前移与领用起点；
4. 抽取批次从实际确认进度接续，200-220 不重写，只领 220-250；
5. 清单确认本次补数做到 250，迟到回执只覆盖 200-220，220-250 仍属获准范围；
6. 两次页面状态都能核对源和实体，重复领取/越界目标被拒绝。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8021"
PASS = 0
FAIL = 0


def call(method: str, path: str, payload: dict | None = None, expect_error: bool = False):
    # 查询串里的中文参数必须先做百分号编码。
    if "?" in path:
        base, query = path.split("?", 1)
        path = base + "?" + urllib.parse.urlencode(
            urllib.parse.parse_qsl(query))
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode())
        if expect_error:
            return exc.code, body
        raise AssertionError(f"{method} {path} 意外失败: {body}") from exc


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


print("== 1. 按来源/实体与停滞时长检索停滞任务 ==")
status, page1 = call("POST", "/api/sync_cursor/stagnant-tasks/query", {
    "min_idle_minutes": 60, "源系统": "ERP", "实体编码": "CUSTOMER",
    "page": 1, "size": 10,
})
snapshot_id = page1["snapshot_id"]
check("只返回 ERP/CUSTOMER 且命中游标 200",
      [i["cursor_id"] for i in page1["items"]] == [1]
      and page1["items"][0]["查询时游标值"] == "200")
item = page1["items"][0]
check("停滞时长取真实最后推进时间且原因=停滞达阈值",
      item["停滞原因"] == "停滞达阈值" and isinstance(item["停滞分钟数"], int)
      and item["停滞分钟数"] >= 60)
check("每项输出当前确认进度 confirmed_cursor=200", item["confirmed_cursor"] == 200)
check("查询条件回显含来源、实体与排序口径",
      page1["query"]["源系统"] == "ERP" and page1["query"]["实体编码"] == "CUSTOMER"
      and "cursor_id" in page1["query"]["排序"])

print("== 2. 同一快照翻页：固定条件与排序，不遗漏不重复 ==")
status, all_page = call("POST", "/api/sync_cursor/stagnant-tasks/query", {
    "min_idle_minutes": 60, "page": 1, "size": 2,
})
sid = all_page["snapshot_id"]
p1_ids = [i["cursor_id"] for i in all_page["items"]]
check("首页按 size=2 返回 2 条", len(p1_ids) == 2 and all_page["total"] >= 6)
status, page2 = call("POST", "/api/sync_cursor/stagnant-tasks/query", {
    "min_idle_minutes": 60, "page": 2, "size": 2, "snapshot_id": sid,
})
p2_ids = [i["cursor_id"] for i in page2["items"]]
check("翻页复用同一 snapshot_id 且与首页无重复", bool(set(p1_ids).isdisjoint(p2_ids)))
status, page3 = call("POST", "/api/sync_cursor/stagnant-tasks/query", {
    "min_idle_minutes": 60, "page": 3, "size": 2, "snapshot_id": sid,
})
p3_ids = [i["cursor_id"] for i in page3["items"]]
seen = p1_ids + p2_ids + p3_ids
check("三页合计不重复", len(seen) == len(set(seen)))
status, snap = call("GET", f"/api/sync_cursor/stagnant-tasks/snapshots/{sid}")
check("快照固化查询条件、排序与全部成员",
      snap["min_idle_minutes"] == 60 and len(snap["items"]) == all_page["total"]
      and set(seen).issubset({m["cursor_id"] for m in snap["items"]}))
status, bad = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                   {"page": 1, "size": 5, "snapshot_id": 9999}, expect_error=True)
check("不存在的快照被拒绝并提示重新查询", "重新查询" in bad["detail"])

print("== 3. 从未推进与达阈值是两种不同原因 ==")
status, never = call("POST", "/api/sync_cursor/stagnant-tasks/query", {
    "min_idle_minutes": 60, "源系统": "MES", "page": 1, "size": 10,
})
mes = never["items"][0]
check("MES 游标从未推进：分钟数为空、原因=从未推进、水位 0",
      mes["停滞分钟数"] is None and mes["停滞原因"] == "从未推进"
      and mes["confirmed_cursor"] == 0)

print("== 4. 迟到确认：提交补采前原作业把游标从 200 推进到 220 ==")
status, cursor_before = call("GET", "/api/sync_cursor/1")
check("迟到前页面核对到源=ERP 实体=CUSTOMER 游标=200",
      cursor_before["源系统"] == "ERP" and cursor_before["实体编码"] == "CUSTOMER"
      and cursor_before["游标值"] == "200")
# 原作业（id=1，范围 0-200）的确认迟到：回执把服务端真实确认水位从 200 推到 220，
# 推进时间同步刷新，停滞资格从此按新的确认时间重新判定。
status, adv = call("POST", "/api/sync_cursor/1/advance?increment=20", None)
check("迟到回执把游标从 200 推进到 220 并刷新确认时间",
      adv["entry"]["old"] == 200 and adv["entry"]["new"] == 220)
status, cursor_after = call("GET", "/api/sync_cursor/1")
check("迟到后页面仍核对同一源/实体，游标=220",
      cursor_after["源系统"] == "ERP" and cursor_after["实体编码"] == "CUSTOMER"
      and cursor_after["游标值"] == "220")

print("== 5. 按原检索结果继续提交领取（目标 250），服务端按更新缺口接续 ==")
status, claim_resp = call("POST",
                          f"/api/sync_cursor/1/stagnant-claims?snapshot_id={snapshot_id}",
                          {"target_cursor": 250, "operator": "操作员A",
                           "remark": "停滞清单补数到250"})
claim = claim_resp["entry"]
check("领取成功且记录查询时游标=200", claim["queried_cursor"] == 200)
check("领用起点接续最新确认进度=220（不是旧结果 200）", claim["start_cursor"] == 220)
check("领取确认标记游标已前移", claim["cursor_advanced"] is True)
check("获准补采目标=250，状态待补采", claim["target_cursor"] == 250
      and claim["status"] == "待补采")
check("领取单保留来源/实体供两次页面状态核对",
      claim["源系统"] == "ERP" and claim["实体编码"] == "CUSTOMER")
status, dup = call("POST", f"/api/sync_cursor/1/stagnant-claims?snapshot_id={snapshot_id}",
                   {"target_cursor": 260})
check("进行中重复领取被拒绝", dup["ok"] is False and "进行中" in dup["message"])
status, overlap = call("POST",
                       f"/api/sync_cursor/1/stagnant-claims?snapshot_id={snapshot_id}",
                       {"target_cursor": 200})
check("目标不高于最新确认进度时拒绝（无未完成区间）",
      overlap["ok"] is False and "无未完成区间" in overlap["message"])

print("== 6. 记录抽取作业从领取单启动，只领尚未完成的 220-250 ==")
status, start_resp = call("POST", "/api/record_extract/backfill-claims/1/start",
                          {"operator": "操作员A"})
job = start_resp["entry"]
check("补采作业抽取范围=220-250，已完成的 200-220 不重写",
      job["抽取范围"] == "220-250" and job["游标位置"] == "220")
check("作业绑定补数领取单且记录启动时确认进度=220",
      job["补数领取单"] == 1 and job["启动时确认进度"] == 220)
status, claims = call("GET", "/api/sync_cursor/stagnant-claims?源系统=ERP&实体编码=CUSTOMER")
check("领用依据可按源/实体查询，领取单已转补采中并关联作业",
      claims["total"] == 1 and claims["items"][0]["status"] == "补采中"
      and claims["items"][0]["job_id"] == job["id"])
status, restart = call("POST", "/api/record_extract/backfill-claims/1/start", {})
check("同一领取单不能重复启动", restart["ok"] is False)

print("== 7. 消费可追踪的已确认进度：分批确认，已完成区间不回退 ==")
job_id = job["id"]
status, c1 = call("POST", f"/api/record_extract/{job_id}/backfill-confirm?confirmed_to=235",
                  None)
check("先确认到 235：作业仍执行中，游标前移到 235",
      c1["entry"]["status"] == "执行中" and c1["entry"]["生效确认水位"] == 235)
status, c_low = call("POST",
                     f"/api/record_extract/{job_id}/backfill-confirm?confirmed_to=210",
                     None)
check("确认水位低于领用起点被拒绝，进度不可回退", c_low["ok"] is False)
# 迟到原作业回执只覆盖 200-220：再次模拟一条 220 的迟到回执，不允许把游标拉回去。
status, adv2 = call("POST", "/api/sync_cursor/1/advance?increment=0", None)
check("零增量迟到回执不倒退游标（仍 >=235）", adv2["entry"]["new"] >= 235)
status, c2 = call("POST", f"/api/record_extract/{job_id}/backfill-confirm?confirmed_to=250",
                  None)
check("确认到 250：作业完成、领取单闭环、游标=250",
      c2["entry"]["status"] == "已完成" and c2["entry"]["生效确认水位"] == 250
      and c2["entry"]["游标位置"] == "250")
status, claim_detail = call("GET", "/api/sync_cursor/stagnant-claims/1")
check("领取单最终水位 250，且全程保留查询时游标 200 与起点 220 供核对",
      claim_detail["final_cursor"] == 250 and claim_detail["queried_cursor"] == 200
      and claim_detail["actual_start_cursor"] == 220)
status, cursor_final = call("GET", "/api/sync_cursor/1")
check("游标页面最终核对：源/实体不变，水位 250，状态恢复正常",
      cursor_final["游标值"] == "250" and cursor_final["status"] == "正常"
      and cursor_final["源系统"] == "ERP" and cursor_final["实体编码"] == "CUSTOMER")
status, reconfirm = call("POST",
                         f"/api/record_extract/{job_id}/backfill-confirm?confirmed_to=250",
                         None)
check("闭环后重复确认被拒绝，已完成区间不重写",
      reconfirm["ok"] is False and "已闭环" in reconfirm["message"])

print("== 8. 闭环后再次启动：区间已被确认覆盖，不重复建作业 ==")
# 构造第二张领取单（MES 从未推进游标），先把游标推到目标再启动。
status, claim_mes = call("POST", "/api/sync_cursor/3/stagnant-claims",
                         {"target_cursor": 50, "operator": "操作员B"})
check("从未推进游标可领取，起点为 0",
      claim_mes["entry"]["start_cursor"] == 0 and claim_mes["entry"]["queried_cursor"] == 0)
call("POST", "/api/sync_cursor/3/advance?increment=50", None)
status, closed = call("POST",
                      f"/api/record_extract/backfill-claims/{claim_mes['entry']['id']}/start",
                      {})
check("启动时确认区间已全覆盖：不建作业并直接闭环",
      closed["ok"] is True and closed["entry"] is not None
      and closed["entry"]["status"] == "已闭环")

print(f"\n结果：通过 {PASS} 项，失败 {FAIL} 项")
raise SystemExit(1 if FAIL else 0)
