"""航次缺测补证受理单：实航时段无有效观测时，凭原航次另立受理单补齐证据。

受理规则：
- 只能针对同航次、同航段、当前仍待补的原记录受理；接续办理不得新建第二个航次。
- 一份已核验观测的时段必须覆盖航次实际通过时刻；同一航段另有同样有效、独立且
  当前仍覆盖相应时刻的来源时，一并纳入。
- 签发后受理单保留当次采用的时刻和全部采用来源（采用的观测快照），后续观测更正
  或使用状态变化都不会覆盖原单。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.comp_time import clock, minutes
from app.store import store

MODULE = "remedy"
VESSEL = "vessel"
ORIGINAL_ID = "原航次编号"
TRACK = "途经航段"
PASS_WAY = "实际通过时刻"
MISSING_FROM = "缺测起始"
MISSING_TO = "缺测截止"
ADOPTED_TIME = "采用通过时刻"
ADOPTED_SOURCES = "采用来源"
SOURCE_IDS = "采用观测记录"
SNAPSHOT = "采用的观测快照"
STATUS_DRAFT = "待受理"
STATUS_SIGNED = "已签发"
STATUS_REUSED = "已使用"
STATUS_VOID = "已作废"


def _observations() -> list[dict[str, Any]]:
    return store.rows("weather")


def find_observation(value: object) -> dict[str, Any] | None:
    """按登记编号或记录 id 定位气象观测。"""
    text = str(value or "").strip()
    if not text:
        return None
    return next((
        row for row in _observations()
        if str(row.get("登记编号") or "").strip() == text or str(row.get("id")) == text
    ), None)


def observation_covers(row: dict[str, Any], at_minute: int) -> bool:
    start, end = minutes(row.get("覆盖起始")), minutes(row.get("覆盖截止"))
    return start is not None and end is not None and start <= at_minute <= end


def observation_usable(row: dict[str, Any], track: str) -> bool:
    return (
        row.get("status") == "已核验"
        and str(row.get("所属航段") or "").strip() == track
    )


def _source_snapshot(row: dict[str, Any], at_minute: int) -> dict[str, Any]:
    """按采用的通过时刻固化来源凭证，之后观测再更正也不改动这份快照。"""
    return {
        "观测记录": row.get("id"),
        "来源编号": row.get("登记编号") or "",
        "观测站": row.get("观测站") or "",
        "观测时段": f"{row.get('覆盖起始', '')}~{row.get('覆盖截止', '')}",
        "对应通过时刻": clock(at_minute),
        "所属航段": row.get("所属航段") or "",
    }


def find_remedy(value: object) -> dict[str, Any] | None:
    """按受理编号或记录 id 定位受理单；已作废的单据不再参与核验。"""
    text = str(value or "").strip()
    if not text:
        return None
    return next((
        row for row in store.rows(MODULE)
        if row.get("status") != STATUS_VOID
        and (str(row.get("受理编号") or "").strip() == text or str(row.get("id")) == text)
    ), None)


def missing_window(entry: dict[str, Any]) -> tuple[int, int] | None:
    start, end = minutes(entry.get(MISSING_FROM)), minutes(entry.get(MISSING_TO))
    if start is None or end is None or end <= start:
        return None
    return start, end


def signed_for(voyage: str) -> dict[str, Any] | None:
    """某原航次当前已签发（或已使用）的受理单，供通行核验凭单办理。"""
    return next((
        row for row in store.rows(MODULE)
        if str(row.get(ORIGINAL_ID) or "").strip() == voyage
        and row.get("status") in (STATUS_SIGNED, STATUS_REUSED)
    ), None)


def adopted_sources(entry: dict[str, Any]) -> list[dict[str, Any]]:
    return list(entry.get(SNAPSHOT) or [])


class RemedyService(BaseModuleService):
    MODULE = MODULE
    ENTITY = "航次缺测补证受理单"
    OPERATION_TERM = "签发补证"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "受理编号", ORIGINAL_ID, "船舶名称", TRACK, PASS_WAY,
        MISSING_FROM, MISSING_TO, ADOPTED_TIME, ADOPTED_SOURCES,
        SOURCE_IDS, "签发人", "使用状态", "附注",
    ]
    REQUIRED_FIELDS = [ORIGINAL_ID, TRACK, PASS_WAY, MISSING_FROM, MISSING_TO]
    STATUS_ORDER = [STATUS_DRAFT, STATUS_SIGNED, STATUS_REUSED, STATUS_VOID]
    ACTION_RULES = {
        "签发补证": STATUS_SIGNED, "标记使用": STATUS_REUSED, "作废受理单": STATUS_VOID,
    }
    NEGATIVE_ACTIONS = ["作废受理单"]

    # ---- 登记 ----------------------------------------------------------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        original = str(entry.get(ORIGINAL_ID) or "").strip()

        voyage = next(
            (row for row in store.rows(VESSEL)
             if str(row.get("登记编号") or "").strip() == original),
            None,
        )
        if voyage is None:
            self.CREATE_ERROR = f"原航次 {original} 不存在，补证必须关联同航次原记录"
            return None, []
        if str(entry.get(TRACK) or "").strip() != str(voyage.get(TRACK) or "").strip():
            self.CREATE_ERROR = f"补证航段 {entry.get(TRACK)} 与原航次航段 {voyage.get(TRACK)} 不一致"
            return None, []
        if missing_window(entry) is None:
            self.CREATE_ERROR = "缺测时段不成立，需按 HH:MM 填写且截止晚于起始"
            return None, []
        entry["受理编号"] = entry.get("受理编号") or f"RM-{entry['id']:04d}"
        entry["船舶名称"] = entry.get("船舶名称") or voyage.get("船舶名称", "")
        entry["status"] = STATUS_DRAFT
        entry["pending"] = True
        entry["abnormal"] = False
        entry["使用状态"] = "未使用"
        entry[ADOPTED_TIME] = ""
        entry[ADOPTED_SOURCES] = ""
        entry[SOURCE_IDS] = []
        entry[SNAPSHOT] = []
        rows.append(entry)
        return entry, []

    # ---- 动作 ----------------------------------------------------------

    def _run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{MODULE}可执行范围"
        if action == "签发补证":
            return self._sign(entry)
        if action == "标记使用":
            return self._mark_used(entry)
        entry["status"] = target
        entry["pending"] = False
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        entry["使用状态"] = "已作废"
        return entry, f"{self.ENTITY}已{action}"

    def _sign(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != STATUS_DRAFT:
            return None, f"受理单 {entry.get('受理编号')} 已签发，不得重复签发或改写原单"
        window = missing_window(entry)
        if window is None:
            return None, "缺少有效的缺测时段，无法受理"
        start, end = window
        track = str(entry.get(TRACK) or "").strip()
        voyage = str(entry.get(ORIGINAL_ID) or "").strip()
        pass_way = minutes(entry.get(PASS_WAY))

        voyage_row = next(
            (row for row in store.rows(VESSEL)
             if str(row.get("登记编号") or "").strip() == voyage), None)
        if voyage_row is not None and voyage_row.get("status") == "已撤回":
            return None, f"原航次 {voyage} 已撤回，补证缺少可关联的原记录"

        usable = [
            row for row in _observations()
            if observation_usable(row, track)
            and pass_way is not None
            and observation_covers(row, pass_way)
        ]
        if not usable:
            # 没有覆盖实际通过时刻的有效观测：保留原航次与缺测时段，只继续等待。
            return None, (
                f"同航段 {track} 暂无可核验观测覆盖实际通过时刻 {entry.get(PASS_WAY)}，"
                f"保留原航次 {voyage} 与缺测时段 {entry.get(MISSING_FROM)}~{entry.get(MISSING_TO)} 接续办理"
            )

        # 一份足以覆盖通过时刻的观测即可签发；同航段其他同样有效、独立的来源一并纳入。
        adopted = [_source_snapshot(row, pass_way) for row in usable]

        entry.update({
            "船舶名称": entry.get("船舶名称") or (voyage_row or {}).get("船舶名称", ""),
            ADOPTED_TIME: clock(pass_way),
            ADOPTED_SOURCES: "、".join(item["来源编号"] for item in adopted),
            SOURCE_IDS: [item["观测记录"] for item in adopted],
            SNAPSHOT: adopted,
            "使用状态": "未使用",
            "status": STATUS_SIGNED,
            "pending": False,
            "abnormal": False,
        })
        return entry, (
            f"已签发补证 {entry.get('受理编号')}：采用通过时刻 {entry.get(ADOPTED_TIME)}，"
            f"来源 {entry.get(ADOPTED_SOURCES)}"
        )

    def _mark_used(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") != STATUS_SIGNED:
            return None, f"受理单 {entry.get('受理编号')} 当前状态为{entry.get('status')}，不能标记使用"
        entry["status"] = STATUS_REUSED
        entry["pending"] = False
        entry["使用状态"] = "已用于通行核验"
        return entry, f"补证 {entry.get('受理编号')} 已用于通行核验"

    # ---- 供船舶轨迹核验读取 --------------------------------------------

    def current_coverage_failure(self, entry: dict[str, Any]) -> str:
        """原单采用的来源中只要还有一份当前仍覆盖通过时刻即可通行；全部失效才失败。"""
        track = str(entry.get(TRACK) or "").strip()
        stale, live = [], []
        for item in adopted_sources(entry):
            at = minutes(item.get("对应通过时刻"))
            row = find_observation(item.get("观测记录"))
            if (
                row is None or at is None
                or not observation_usable(row, track)
                or not observation_covers(row, at)
            ):
                stale.append(str(item.get("来源编号") or item.get("观测记录")))
            else:
                live.append(str(item.get("来源编号") or item.get("观测记录")))
        if live:
            return ""
        later = self.later_sources(entry, require_cover=True)
        extra = (
            f"；原航次 {entry.get(ORIGINAL_ID)} 可从原航次另办补证采用 {later[0].get('登记编号')}"
            if later else ""
        )
        return (
            f"受理单 {entry.get('受理编号')} 采用的来源（{'、'.join(stale)}）"
            f"当前均已不再覆盖通过时刻 {entry.get(ADOPTED_TIME) or '—'}，通行核验不予通过{extra}"
        )

    def later_sources(
        self, entry: dict[str, Any], *, require_cover: bool = False,
    ) -> list[dict[str, Any]]:
        """原单未采用、同航段已核验且对应其他实际通过时刻的独立来源。"""
        adopted = {int(item["观测记录"]) for item in adopted_sources(entry)}
        adopted_at = minutes(entry.get(ADOPTED_TIME))
        window = missing_window(entry) or (0, 0)
        track = str(entry.get(TRACK) or "").strip()
        rows = [
            row for row in _observations()
            if observation_usable(row, track)
            and row.get("id") not in adopted
            and (at := minutes(row.get("实际通过时刻"))) is not None
            and window[0] <= at <= window[1]
            and (adopted_at is None or at >= adopted_at)
            and (observation_covers(row, at) or not require_cover)
        ]
        return sorted(rows, key=lambda row: minutes(row.get("实际通过时刻")) or 0)
