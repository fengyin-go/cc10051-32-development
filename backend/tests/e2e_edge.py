"""边界场景验证：干净数据下核对停滞原因、筛选区分与快照稳定性。

运行前提：先在 backend 目录启动干净服务（./run.sh 或 uvicorn app.main:app --port 8021），
再执行 .venv/bin/python tests/e2e_edge.py。脚本会推进部分游标，请在干净服务上单独运行。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8021"
PASS = FAIL = 0


def call(method: str, path: str, payload=None):
    if "?" in path:
        base, query = path.split("?", 1)
        path = base + "?" + urllib.parse.urlencode(urllib.parse.parse_qsl(query))
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS", name)
    else:
        FAIL += 1
        print("  FAIL", name, detail)


print("== A. 超高阈值：只有从未推进的游标仍具备候补资格 ==")
_, high = call("POST", "/api/sync_cursor/stagnant-tasks/query",
               {"min_idle_minutes": 1_000_000, "page": 1, "size": 50})
reasons = [(i["cursor_id"], i["停滞原因"], i["停滞分钟数"]) for i in high["items"]]
check("超高阈值下仅剩 MES(id=3) 从未推进项",
      [r[0] for r in reasons] == [3] and reasons[0][1] == "从未推进"
      and reasons[0][2] is None, str(reasons))

print("== B. 来源与实体组合筛选互不串用 ==")
_, erp_customer = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                       {"min_idle_minutes": 60, "源系统": "ERP", "实体编码": "CUSTOMER"})
check("ERP+CUSTOMER 只命中 id=1", [i["cursor_id"] for i in erp_customer["items"]] == [1])
_, erp_product = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                      {"min_idle_minutes": 60, "源系统": "ERP", "实体编码": "PRODUCT"})
check("ERP+PRODUCT 只命中 id=4", [i["cursor_id"] for i in erp_product["items"]] == [4])
_, only_entity = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                      {"min_idle_minutes": 60, "实体编码": "CUSTOMER"})
check("仅按实体 CUSTOMER 命中 ERP(id=1) 与 CRM(id=6) 两条来源",
      sorted(i["cursor_id"] for i in only_entity["items"]) == [1, 6])

print("== C. 快照成员在游标实时前移后保持不变，确认进度实时刷新 ==")
_, first = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                {"min_idle_minutes": 60, "源系统": "ERP", "实体编码": "CUSTOMER"})
sid = first["snapshot_id"]
target = first["items"][0]
check("快照内查询时游标=200", target["查询时游标值"] == "200"
      and target["confirmed_cursor"] == 200)
# 实时把游标推进到 220。
call("POST", "/api/sync_cursor/1/advance?increment=20", None)
_, again = call("POST", "/api/sync_cursor/stagnant-tasks/query",
                {"min_idle_minutes": 60, "page": 1, "size": 10, "snapshot_id": sid})
row = again["items"][0]
check("快照成员仍是同一游标且查询时游标保留 200",
      len(again["items"]) == 1 and row["cursor_id"] == 1
      and row["查询时游标值"] == "200")
check("当前确认进度实时刷新为 220（快照不冻结实时进度）", row["confirmed_cursor"] == 220)

print("== D. 停滞清单可作为抽取侧断点依据：字段完整可交接 ==")
required = ["cursor_id", "源系统", "实体编码", "查询时游标值", "confirmed_cursor",
            "停滞原因", "停滞分钟数", "推进时间"]
check("清单每项字段完整，可直接交给抽取",
      all(all(k in i for k in required) for i in again["items"]))

print("== E. 通用 CRUD 与动作接口未被破坏 ==")
_, listing = call("GET", "/api/sync_cursor?page=1&size=5")
check("通用列表仍返回分页结构",
      set(listing.keys()) == {"items", "total", "page", "size"} and listing["total"] == 6)
_, action = call("POST", "/api/sync_cursor/4/actions", {"action": "推进游标"})
check("通用动作推进游标仍可用", action["ok"] and action["entry"]["status"] == "游标停滞")

print(f"\n边界结果：通过 {PASS} 项，失败 {FAIL} 项")
raise SystemExit(1 if FAIL else 0)
