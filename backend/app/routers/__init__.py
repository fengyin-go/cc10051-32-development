"""业务路由汇总：停滞治理等专用路由先注册，通用资源路由兜底。"""
from __future__ import annotations

from app.routers import resource, sync_cursor

# sync_cursor 含 /api/sync_cursor/... 专用路径，必须排在通用 /api/{module} 之前，
# 否则固定路径会被动态模块路径抢先匹配。
ROUTERS = [sync_cursor, resource]
