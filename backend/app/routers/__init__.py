"""业务路由汇总：跨模块路由必须优先注册，避免被动态/{module}路由抢先匹配。"""
from __future__ import annotations

from app.routers import delegation, resource, cross_module

# 夜班代办路由含 /api/delegation/... 固定前缀，必须先于通用 /api/{module} 注册。
ROUTERS = [delegation, cross_module, resource]
