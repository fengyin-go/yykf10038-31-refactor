"""物种观测领域服务：在通用状态流转之外，审核时核对联动核查记录。

审核（动作「审核记录」）可以注明采用哪一次核查、哪一轮快照和哪个关系版本，
并核对核查记录是否仍然有效：

* 路线地点补正**只登记未确认**时，原核查关系未变，审核可以照常生效，
  但会在观测上留下"有待确认补正"的提示；
* 补正**确认**后，若观测归属发生变化，原审核不再自动生效，
  观测转入"待补核"，需要在原核查任务上按新地点续办后再审核。

旧的手工审核入口（不传核查）保持原行为。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services import relation_service
from app.services.base import BaseModuleService
from app.store import store


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ObservationAuditError(ValueError):
    """观测审核相关的可读业务错误。"""


def _find_check(check_id: int) -> dict[str, Any]:
    from app.services import check_service

    return check_service.get_check(check_id)


class ObservationService(BaseModuleService):
    MODULE = "observation"
    ENTITY = "观测记录"
    OPERATION_TERM = "审核记录"
    LIST_FIELDS = ["观测物种", "观测数量", "发现位置", "生境描述", "观测时间", "观测人员", "观测状态", "备注说明"]
    REQUIRED_FIELDS = ["观测物种", "观测数量", "发现位置"]
    STATUS_ORDER = ["草稿", "待审核", "已确认", "存疑已复核"]
    ACTION_RULES = {"审核记录": "已确认", "标记存疑": "草稿", "复核确认": "存疑已复核"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        check_id: int | None = None,
        check_revision: int | None = None,
        operator: str = "",
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """在基类动作之上，让「审核记录」携带核查引用并做联动核对。"""
        if action == "审核记录":
            return self.audit(
                entry_id,
                check_id=check_id,
                check_revision=check_revision,
                operator=operator or "",
                remark=remark,
            )
        return super().run_action(entry_id, action)

    # ------------------------------------------------------------------ 审核
    def audit(
        self,
        observation_id: int,
        *,
        check_id: int | None = None,
        check_revision: int | None = None,
        operator: str = "",
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, int(observation_id))
        if entry is None:
            return None, f"{self.ENTITY} {observation_id} 不存在或已归档"

        adopted: dict[str, Any] | None = None
        notes: list[str] = []

        if check_id is not None:
            try:
                check = _find_check(int(check_id))
            except ValueError as error:
                return None, str(error)
            revision_no = check_revision or check["revision"]
            from app.services import check_service

            try:
                revision = check_service.get_revision(int(check_id), int(revision_no))
            except ValueError:
                return None, f"核查 {check_id} 没有第 {revision_no} 轮快照"
            observation_in_revision = any(
                int(row.get("id", 0)) == int(observation_id)
                for row in revision["observations"]
            )
            if not observation_in_revision:
                return None, f"观测 {observation_id} 不在核查 {check_id} 第 {revision_no} 轮明细内"

            # 核对核查记录：待补核/中断的核查不能直接用来审核。
            if check["status"] == "待补核":
                return None, (
                    f"核查 {check_id} 因地点补正确认进入待补核，"
                    "原审核不再自动生效，请先在原任务按新地点续办后再审核"
                )
            if check["status"] == "已中断":
                return None, f"核查 {check_id} 已中断，请先继续核查后再审核"

            adopted = {
                "审核核查ID": int(check_id),
                "审核快照轮次": int(revision_no),
                "审核关系版本": int(revision["relation_version"]),
            }
            if check["status"] not in ("已审核", "已补核"):
                notes.append("核查尚在办理中，审核采用其第 %s 轮快照" % revision_no)

        pending = relation_service.relation_registry.pending_correction_for(observation_id)
        if pending is not None:
            notes.append(
                f"存在待确认地点补正#{pending['id']}（{pending['from_region']}→{pending['to_region']}），"
                "确认后需补核"
            )

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["审核时间"] = _now()
        entry["审核人"] = operator
        entry["审核备注"] = remark
        if adopted:
            entry.update(adopted)
            entry["审核状态"] = "已生效"
        else:
            entry.setdefault("审核状态", "已生效")
        entry["审核提示"] = "；".join(notes) if notes else None
        entry["待补核"] = False
        entry["补核原因"] = None

        message = f"{self.ENTITY}已审核记录"
        if adopted:
            message += (
                f"，采用核查 {adopted['审核核查ID']} 第 {adopted['审核快照轮次']} 轮"
                f"（关系版本 {adopted['审核关系版本']}）"
            )
        if notes:
            message += "；" + "；".join(notes)
        return entry, message

    # ------------------------------------------------------------------ 补核标记
    def mark_pending_recheck(self, observation_id: int, correction: dict[str, Any]) -> None:
        """补正确认后，已审核的观测转入待补核；原审核字段保留。"""
        entry = store.find(self.MODULE, int(observation_id))
        if entry is None:
            return
        if entry.get("审核状态") != "已生效" and not entry.get("审核核查ID"):
            return
        entry["待补核"] = True
        entry["审核状态"] = "待补核"
        entry["补核原因"] = (
            f"地点补正#{correction['id']} 已确认：{correction.get('from_region')}"
            f"→{correction.get('to_region')}，原审核需按新地点续办"
        )

    def mark_rechecked(self, observation_id: int, check_id: int, revision_no: int, version: int) -> None:
        entry = store.find(self.MODULE, int(observation_id))
        if entry is None:
            return
        entry["审核核查ID"] = int(check_id)
        entry["审核快照轮次"] = int(revision_no)
        entry["审核关系版本"] = int(version)
        entry["审核状态"] = "已补核"
        entry["待补核"] = False
        entry["补核原因"] = None


observation_service = ObservationService()
