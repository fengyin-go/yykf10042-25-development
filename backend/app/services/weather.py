"""气象记录领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

额外承担航次观测来源的角色：观测时段必须完整覆盖航次实际通过时刻才算有效，
更正观测时段时留下变更历史；已签发受理单的采用快照不随后续更正改写。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.comp_time import minutes
from app.store import store

COVER_START = "覆盖起始"
COVER_END = "覆盖截止"
SOURCE_STATION = "观测站"
TRACK = "所属航段"
ADOPTED_BY = "采用补证单"
OBSERVER_CONFIRMED = "已核验"


class WeatherService(BaseModuleService):
    MODULE = "weather"
    ENTITY = "气象记录"
    OPERATION_TERM = "确认气象"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "记录日期", "风速风向", "浪高等级", "能见度", "登记编号", "负责人", "附注",
        SOURCE_STATION, COVER_START, COVER_END, "实际通过时刻", TRACK, ADOPTED_BY,
    ]
    REQUIRED_FIELDS = ["记录日期", "风速风向", "浪高等级"]
    STATUS_ORDER = ["草稿", "待确认", "已核验", "已撤回"]
    ACTION_RULES = {
        "核验观测": "已核验", "提交确认": "待确认", "撤回记录": "已撤回",
        "更正时段": "已核验",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action == "更正时段":
            return self._correct_covering(entry, values or {})
        entry["status"] = target
        entry["pending"] = target not in ("已核验", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _correct_covering(
        self, entry: dict[str, Any], values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        start = str(values.get(COVER_START, entry.get(COVER_START)) or "").strip()
        end = str(values.get(COVER_END, entry.get(COVER_END)) or "").strip()
        if minutes(start) is None or minutes(end) is None or minutes(end) <= minutes(start):
            return None, f"更正后的观测时段 {start}~{end} 不成立，需按 HH:MM 填写且截止晚于起始"
        current = f"{entry.get(COVER_START, '')}~{entry.get(COVER_END, '')}"
        adopted_by = self.adopted_counts(entry)
        if adopted_by:
            # 已签发的受理单保留自己的采用快照，这里只是不把原单「当次仍覆盖」抹掉。
            values["更正说明"] = (
                f"{values.get('更正说明') or '观测时段更正'}；已被补证受理单 "
                f"{'、'.join(adopted_by)} 采用过，原单采用快照保持不变")
        entry.setdefault("时段变更历史", []).append({
            "原时段": current,
            "新时段": f"{start}~{end}",
            "原因": str(values.get("更正说明", "") or "观测时段更正"),
        })
        entry[COVER_START] = start
        entry[COVER_END] = end
        entry["status"] = "已核验"
        entry["pending"] = False
        return entry, f"{self.ENTITY}覆盖时段已由 {current} 更正为 {start}~{end}"

    def adopted_counts(self, entry: dict[str, Any]) -> list[str]:
        """本观测被哪些已签发补证受理单采用过（取自受理单快照，不受观测更正影响）。"""
        return [
            str(row.get("受理编号"))
            for row in store.rows("remedy")
            if row.get("status") in ("已签发", "已使用")
            and any(
                int(item.get("观测记录") or 0) == int(entry.get("id") or 0)
                for item in row.get("采用的观测快照") or []
            )
        ]
