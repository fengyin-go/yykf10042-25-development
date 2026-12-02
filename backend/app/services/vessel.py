"""船舶轨迹领域服务：轨迹本身待确认；通行核验只能凭关联的航次缺测补证受理单办理。

核验时若受理单的采用来源已被更正掉、不再当前覆盖通过时刻，核验失败；
证据需从原待办补齐后再重试，不能用未采用的观测新来源顶替原单。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import remedy as remedy_rules
from app.store import store


class VesselService(BaseModuleService):
    MODULE = "vessel"
    ENTITY = "船舶轨迹"
    OPERATION_TERM = "确认轨迹"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "船舶名称", "轨迹时间", "途经航段", "航速节数", "实际通过时刻",
        "补证受理单", "观测来源", "核验结果", "核验说明", "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["船舶名称", "轨迹时间", "途经航段"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认轨迹": "已确认", "提交确认": "待确认", "撤回记录": "已撤回",
        "通行核验": "已确认", "重试核验": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    PASS = "通过"
    FAIL = "失败"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        reference = str(values.get("登记编号") or "").strip()
        if reference and any(
            str(row.get("登记编号") or "").strip() == reference
            for row in store.rows(self.MODULE)
        ):
            self.CREATE_ERROR = (
                f"航次 {reference} 已登记，接续办理不能新建第二个航次；"
                "缺测补证应关联原航次记录办理")
            return None, []
        return super()._create_entry(values)

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action in ("通行核验", "重试核验"):
            return self._verify(entry_id, action, values or {})
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, values)

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _verify(
        self, entry_id: int, action: str, values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            voyage = str(entry.get("登记编号") or "").strip()
            track = str(entry.get("途经航段") or "").strip()

            designated = str(values.get("补证受理单") or "").strip()
            remedy = remedy_rules.find_remedy(designated) if designated else None
            if designated and remedy is None:
                return self._fail(
                    entry, f"指定的补证受理单 {designated} 不存在或已作废，通行核验不予通过")
            if remedy is not None and str(remedy.get("原航次编号") or "").strip() != voyage:
                return self._fail(
                    entry, f"补证受理单 {remedy.get('受理编号')} 不属于本航次 {voyage}，不能用于通行核验")
            if remedy is None:
                remedy = remedy_rules.find_remedy(entry.get("补证受理单"))
            if remedy is None:
                remedy = remedy_rules.signed_for(voyage)
            if remedy is None:
                return self._fail(
                    entry,
                    "尚无关联的航次缺测补证受理单，通行核验不能以未补证的轨迹办理；"
                    f"请从原航次 {voyage} 办理缺测补证")

            failure = remedy_rules.RemedyService().current_coverage_failure(remedy)
            if failure:
                return self._fail(entry, failure)
            entry["实际通过时刻"] = (
                values.get("实际通过时刻") or entry.get("实际通过时刻")
                or remedy.get("采用通过时刻")
            )
            entry["补证受理单"] = remedy.get("受理编号")

            entry["观测来源"] = "、".join(
                str(item.get("来源编号")) for item in remedy_rules.adopted_sources(remedy))
            entry["核验结果"] = self.PASS
            entry["核验说明"] = (
                f"凭补证受理单 {remedy.get('受理编号')} 核验通过，"
                f"采用通过时刻 {entry.get('实际通过时刻') or remedy.get('采用通过时刻')}"
            )
            entry["pending"] = False

        # 补证一旦被通行核验采用即记入使用状态；是否还能继续使用由原单快照决定。
        _mark_remedy_used(remedy.get("id"))
        return entry, f"{self.ENTITY}通行核验通过：{entry['核验说明']}"

    def _fail(
        self, entry: dict[str, Any], reason: str,
    ) -> tuple[dict[str, Any] | None, str]:
        # 失败结果写在原记录上，便于下一班从原待办补齐证据后重试；动作本身回执为失败。
        entry["核验结果"] = self.FAIL
        entry["核验说明"] = reason
        entry["pending"] = True
        return None, f"{self.ENTITY}通行核验失败：{reason}"


def _mark_remedy_used(entry_id: object) -> None:
    with store.edit(remedy_rules.MODULE):
        remedy = store.find(remedy_rules.MODULE, entry_id)
        if remedy is not None and remedy.get("status") == remedy_rules.STATUS_SIGNED:
            remedy["status"] = remedy_rules.STATUS_REUSED
            remedy["使用状态"] = "已用于通行核验"
