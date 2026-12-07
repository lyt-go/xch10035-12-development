"""风险评估领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class RiskAssessService(BaseModuleService):
    MODULE = "risk_assess"
    ENTITY = "评估记录"
    OPERATION_TERM = "确认可控"
    ACTION_HOLD = None
    LIST_FIELDS = ["评估编号", "古树编号", "倒伏风险", "折枝风险", "雷击风险", "风灾风险", "评估人", "评估日期", "任务编号", "场区", "处置接办人", "代班回执号", "交班状态"]
    REQUIRED_FIELDS = ["评估编号", "古树编号", "倒伏风险"]
    STATUS_ORDER = ["已评估", "风险可控", "风险较高", "已处置"]
    ACTION_RULES = {"确认可控": "风险可控", "标记风险": "风险较高", "处置完成": "已处置"}
    NEGATIVE_ACTIONS = []
