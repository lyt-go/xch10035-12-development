"""应急救护领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

「开始救护」是夜班代办核验入口：带代办上下文（回执号/经办人/幂等键）的
高风险任务由夜班代办领域服务做权限仲裁与唯一经办人受理；普通记录仍走基类流程。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class EmergencyRescueService(BaseModuleService):
    MODULE = "emergency_rescue"
    ENTITY = "救护记录"
    OPERATION_TERM = "开始救护"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "救护编号", "古树编号", "受灾类型", "受损程度", "救护措施", "救护效果",
        "救护人", "救护日期", "任务编号", "场区", "实际接办人", "代班回执号",
    ]
    REQUIRED_FIELDS = ["救护编号", "古树编号", "受灾类型"]
    STATUS_ORDER = ["已发现", "救护中", "已救护", "持续观察"]
    ACTION_RULES = {"开始救护": "救护中", "救护完成": "已救护", "持续观察": "持续观察"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """开始救护：夜班高风险任务必须经代办权限核验与原子受理。"""
        if action == self.OPERATION_TERM:
            entry = self.get_entry(entry_id)
            task_ref = (entry or {}).get("任务编号")
            from app.services.delegation import night_delegation

            if task_ref and night_delegation.task_exists(str(task_ref)):
                outcome = night_delegation.start_rescue_from_action(
                    entry_id, context or {}
                )
                if outcome.get("ok"):
                    rescued = outcome.get("rescue_entry") or entry
                    self._notify_status_change(rescued, self.ACTION_RULES[action])
                    return rescued, outcome["message"]
                return None, outcome["message"]
        return super().run_action(entry_id, action, context)

    @staticmethod
    def _notify_status_change(entry: dict[str, Any], target: str | None) -> None:
        """与基类一致：状态变更后触发跨模块联动（事务外执行）。"""
        if entry is None or target is None:
            return
        from app.services.cross_module import orchestrator

        orchestrator.on_status_change(EmergencyRescueService.MODULE, entry, target)
