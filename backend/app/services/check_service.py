"""联动核查：把一次"路线—观测"核对固定在一个关系版本上。

核心保证
--------
* **同版本**：一次核查打开时固定当前关系版本，之后看板分组、观测明细、
  计数全部来自同一份冻结快照，即使外部关系继续演进也不会混杂。
* **不重计**：关系版本里一条观测只属于一条路线，跨路线移入只会改变归属，
  不会同时计在原片区和新片区。
* **可续办**：核查中断后继续，沿用中断前本轮快照，不重新采集数据；
  迟到的观测地点更正确认后，原快照与原审核记录保留，核查转为"待补核"，
  补核时在原任务上按新地点追加一份关系快照继续办理。
* **可追溯**：每一轮快照（revision）和每一次审核（audit）都单独存档，
  审核可注明采用了哪一次核查、哪个关系版本。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Iterable

from app.services import relation_service
from app.services.relation_service import RelationError, region_of
from app.store import store


class CheckError(ValueError):
    """核查相关的可读业务错误。"""


STATUS_IN_PROGRESS = "进行中"
STATUS_INTERRUPTED = "已中断"
STATUS_PENDING_RECHECK = "待补核"
STATUS_AUDITED = "已审核"
STATUS_RECHECKED = "已补核"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CheckRegistry:
    def __init__(self) -> None:
        self.reset()

    # ------------------------------------------------------------------ 生命周期
    def reset(self) -> None:
        self._checks: dict[int, dict[str, Any]] = {}
        self._next_id: int = 1
        self._seq: int = 0

    def _tick(self) -> int:
        self._seq += 1
        return self._seq

    # ------------------------------------------------------------------ 内部工具
    def _route_snapshot(self) -> dict[int, dict[str, Any]]:
        index: dict[int, dict[str, Any]] = {}
        for route in store.rows("patrol_route"):
            try:
                route_id = int(route.get("id", 0))
            except (TypeError, ValueError):
                continue
            index[route_id] = {
                "route_id": route_id,
                "route_name": route.get("路线名称"),
                "region": region_of(route.get("覆盖区域") or route.get("路线名称")),
                "route_status": route.get("status"),
            }
        return index

    def _resolve_scope(
        self,
        route_id: int | None,
        region: str | None,
        scope: str | None,
    ) -> tuple[list[int], str]:
        if route_id is not None:
            route = store.find("patrol_route", int(route_id))
            if route is None:
                raise CheckError(f"路线 {route_id} 不存在")
            return [int(route_id)], str(route.get("路线名称") or route_id)
        if region:
            wanted = region_of(region)
            ids = [
                int(route.get("id", 0))
                for route in store.rows("patrol_route")
                if region_of(route.get("覆盖区域") or route.get("路线名称")) == wanted
            ]
            if not ids:
                raise CheckError(f"片区「{region}」没有可核查的路线")
            return sorted(ids), f"{wanted}片区"
        if (scope or "").lower() in ("all", "global", "全部"):
            ids = [int(route.get("id", 0)) for route in store.rows("patrol_route")]
            return sorted(ids), "全部路线"
        raise CheckError("必须指定路线编号、片区或 scope=all 之一")

    def _build_snapshot(
        self,
        route_ids: Iterable[int],
        related_observation_ids: Iterable[int],
        version: int,
    ) -> dict[str, Any]:
        """按某个关系版本冻结观测快照并生成片区分组。"""
        assignment = relation_service.assignment(version)
        scope = {int(item) for item in route_ids}
        related = {int(item) for item in related_observation_ids}
        route_index = self._route_snapshot()

        rows: list[dict[str, Any]] = []
        for row in store.rows("observation"):
            try:
                observation_id = int(row.get("id", 0))
            except (TypeError, ValueError):
                continue
            relation_route_id = assignment.get(observation_id)
            in_scope = relation_route_id in scope
            in_related = observation_id in related
            if not (in_scope or in_related):
                continue
            frozen = copy.deepcopy(row)
            frozen["关联路线ID"] = relation_route_id
            frozen["关系版本"] = version
            # 快照里的关联字段统一写成该版本的归属，避免和版本外的实时值混淆。
            frozen["linked_route_id"] = relation_route_id
            rows.append(frozen)

        groups: dict[tuple[str, int | None], dict[str, Any]] = {}
        for row in rows:
            relation_route_id = row.get("关联路线ID")
            route_meta = route_index.get(relation_route_id, {})
            group_region = route_meta.get("region") or "未关联"
            key = (group_region, relation_route_id)
            group = groups.setdefault(key, {
                "region": group_region,
                "route_id": relation_route_id,
                "route_name": route_meta.get("route_name")
                or ("未关联路线" if relation_route_id is None else f"路线{relation_route_id}"),
                "route_status": route_meta.get("route_status"),
                "count": 0,
                "observation_ids": [],
            })
            group["count"] += 1
            group["observation_ids"].append(int(row.get("id", 0)))
        ordered_groups = sorted(
            groups.values(),
            key=lambda item: (-item["count"], item["region"], int(item["route_id"] or 0)),
        )
        return {
            "relation_version": version,
            "rows": rows,
            "groups": ordered_groups,
            "total": len(rows),
            "route_ids": sorted(scope | {
                int(row["关联路线ID"]) for row in rows
                if row.get("关联路线ID") is not None
            }),
            "observation_ids": sorted(int(row.get("id", 0)) for row in rows),
        }

    def _active_revision(self, check: dict[str, Any]) -> dict[str, Any]:
        return check["revisions"][-1]

    def _public_row(self, row: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in row.items() if not key.startswith("_")}

    def _view(self, check: dict[str, Any], revision_no: int | None = None) -> dict[str, Any]:
        revisions = check["revisions"]
        if revision_no is None:
            revision = revisions[-1]
        else:
            matches = [item for item in revisions if item["revision"] == int(revision_no)]
            if not matches:
                raise CheckError(f"核查 {check['id']} 没有第 {revision_no} 轮快照")
            revision = matches[0]
        payload = {key: value for key, value in check.items() if key != "revisions"}
        payload["revision"] = revision["revision"]
        payload["revision_count"] = len(revisions)
        payload["relation_version"] = revision["relation_version"]
        payload["groups"] = copy.deepcopy(revision["groups"])
        payload["observations"] = [self._public_row(row) for row in revision["rows"]]
        payload["observation_count"] = revision["total"]
        payload["revisions"] = [
            {
                "revision": item["revision"],
                "relation_version": item["relation_version"],
                "total": item["total"],
                "groups": copy.deepcopy(item["groups"]),
                "reason": item.get("reason"),
                "at": item.get("at"),
            }
            for item in revisions
        ]
        return payload

    # ------------------------------------------------------------------ 打开/查询
    def open_check(
        self,
        *,
        route_id: int | None = None,
        region: str | None = None,
        scope: str | None = None,
        title: str | None = None,
        operator: str = "",
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if idempotency_key:
            for check in self._checks.values():
                if check.get("idempotency_key") == idempotency_key:
                    return self._view(check)
        route_ids, scope_label = self._resolve_scope(route_id, region, scope)
        relation_version = relation_service.relation_registry.current_version() \
            if version is None else int(version)
        # 校验版本存在
        relation_service.version_info(relation_version)

        check_id = self._next_id
        self._next_id += 1
        snapshot = self._build_snapshot(route_ids, [], relation_version)
        snapshot.update({
            "revision": 1,
            "reason": "open",
            "at": _now(),
            "opened_by": operator,
        })
        check = {
            "id": check_id,
            "title": title or f"{scope_label}路线观测联动核查",
            "route_id": int(route_id) if route_id is not None else None,
            "route_ids": route_ids,
            "scope_label": scope_label,
            "status": STATUS_IN_PROGRESS,
            "base_version": relation_version,
            "current_version": relation_version,
            "opened_seq": self._tick(),
            "opened_by": operator,
            "opened_at": _now(),
            "idempotency_key": idempotency_key,
            "revisions": [snapshot],
            "related_observation_ids": snapshot["observation_ids"],
            "audits": [],
            "events": [{"seq": self._seq, "at": _now(), "type": "open", "operator": operator}],
            "interruptions": 0,
            "resume_count": 0,
            "checkpoint": None,
            "affected_corrections": [],
            "pending_recheck_version": None,
            "supplemented": False,
        }
        self._checks[check_id] = check
        return self._view(check)

    def get_check(self, check_id: int) -> dict[str, Any]:
        check = self._checks.get(int(check_id))
        if check is None:
            raise CheckError(f"核查 {check_id} 不存在")
        return self._view(check)

    def list_checks(
        self,
        *,
        route_id: int | None = None,
        status: str | None = None,
        observation_id: int | None = None,
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for check in self._checks.values():
            if route_id is not None:
                if int(route_id) not in check["route_ids"] and check.get("route_id") != int(route_id):
                    continue
            if status and check["status"] != status:
                continue
            if observation_id is not None:
                seen = {
                    int(row.get("id", 0))
                    for revision in check["revisions"]
                    for row in revision["rows"]
                }
                if int(observation_id) not in seen:
                    continue
            result.append(self._view(check))
        return sorted(result, key=lambda item: item["id"])

    def get_revision(self, check_id: int, revision_no: int) -> dict[str, Any]:
        check = self._get_record(check_id)
        return self._view(check, revision_no=revision_no)

    def list_revisions(self, check_id: int) -> list[dict[str, Any]]:
        check = self._get_record(check_id)
        return self._view(check)["revisions"]

    def _get_record(self, check_id: int) -> dict[str, Any]:
        check = self._checks.get(int(check_id))
        if check is None:
            raise CheckError(f"核查 {check_id} 不存在")
        return check

    # ------------------------------------------------------------------ 中断/继续
    def interrupt_check(self, check_id: int, *, operator: str = "", reason: str | None = None) -> dict[str, Any]:
        check = self._get_record(check_id)
        if check["status"] == STATUS_INTERRUPTED:
            return self._view(check)
        if check["status"] in (STATUS_AUDITED, STATUS_RECHECKED):
            raise CheckError(f"核查 {check_id} 已完成，无需中断")
        revision = self._active_revision(check)
        check["status"] = STATUS_INTERRUPTED
        check["interruptions"] += 1
        check["checkpoint"] = {
            "revision": revision["revision"],
            "relation_version": revision["relation_version"],
            "total": revision["total"],
            "observation_ids": list(revision["observation_ids"]),
            "at": _now(),
            "operator": operator,
            "reason": reason,
        }
        check["events"].append({
            "seq": self._tick(), "at": _now(), "type": "interrupt",
            "operator": operator, "remark": reason,
        })
        return self._view(check)

    def resume_check(self, check_id: int, *, operator: str = "") -> dict[str, Any]:
        check = self._get_record(check_id)
        if check["status"] not in (STATUS_INTERRUPTED, STATUS_PENDING_RECHECK):
            raise CheckError(f"核查 {check_id} 当前状态为{check['status']}，无需继续")
        checkpoint = check["checkpoint"]
        if checkpoint is None:
            # 没有检查点时按当前轮次固定，绝不重新采集实时数据。
            revision = self._active_revision(check)
            check["checkpoint"] = {
                "revision": revision["revision"],
                "relation_version": revision["relation_version"],
                "total": revision["total"],
                "observation_ids": list(revision["observation_ids"]),
                "at": _now(),
                "operator": operator,
            }
        # 保留本轮结果：resume 不重建快照。
        if check["affected_corrections"]:
            check["status"] = STATUS_PENDING_RECHECK
        else:
            check["status"] = STATUS_IN_PROGRESS
        check["resume_count"] += 1
        check["events"].append({
            "seq": self._tick(), "at": _now(), "type": "resume", "operator": operator,
        })
        return self._view(check)

    # ------------------------------------------------------------------ 审核/补核
    def _relevant_change(self, check: dict[str, Any]) -> bool:
        """判断当前关系版本是否改变了本轮快照里的观测归属。"""
        current_version = relation_service.relation_registry.current_version()
        if current_version == check["base_version"]:
            return False
        revision = self._active_revision(check)
        for row in revision["rows"]:
            observation_id = int(row.get("id", 0))
            now_route = relation_service.route_of(observation_id)
            if now_route != row.get("关联路线ID"):
                return True
        return False

    def _mark_pending(self, check: dict[str, Any], correction: dict[str, Any] | None) -> None:
        if correction and correction["id"] not in [
            item["correction_id"] for item in check["affected_corrections"]
        ]:
            check["affected_corrections"].append({
                "correction_id": correction["id"],
                "observation_id": correction["observation_id"],
                "from_route_id": correction["from_route_id"],
                "to_route_id": correction["to_route_id"],
                "to_location": correction["to_location"],
                "confirmed_version": correction.get("confirmed_version"),
            })
        check["status"] = STATUS_PENDING_RECHECK
        check["pending_recheck_version"] = relation_service.relation_registry.current_version()
        check["current_version"] = check["pending_recheck_version"]

    def audit_check(
        self,
        check_id: int,
        *,
        operator: str = "",
        remark: str | None = None,
        accept_correction_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        check = self._get_record(check_id)
        if check["status"] == STATUS_INTERRUPTED:
            raise CheckError("核查已中断，请先继续核查后再审核")
        if check["status"] == STATUS_PENDING_RECHECK:
            raise CheckError("关系版本已变更，核查进入待补核，请先补核后再审核")
        if check["status"] in (STATUS_AUDITED, STATUS_RECHECKED):
            return self._view(check)
        if self._relevant_change(check):
            # 关系在核查过程中变化但未显式登记：原地按新地点续办，保留原审核。
            self._mark_pending(check, None)
            self._append_supplement(
                check, operator=operator, remark="关系版本变更，自动按新地点续办"
            )
            raise CheckError(
                "地点补正确认改变了观测归属，已按新地点追加补核轮次，请核对后重新审核"
            )

        active = self._active_revision(check)
        accepted: list[int] = []
        for correction_id in accept_correction_ids or []:
            record = relation_service.get_correction(correction_id)
            if record["status"] != "已确认":
                raise CheckError(f"地点补正 {correction_id} 尚未确认，不能计入本次审核")
            accepted.append(int(correction_id))

        had_prior_audit = bool(check["audits"])
        path_revision = active["revision"]
        relation_version = active["relation_version"]
        audit = {
            "seq": self._tick(),
            "operator": operator,
            "remark": remark,
            "at": _now(),
            "revision": path_revision,
            "relation_version": relation_version,
            "groups": copy.deepcopy(active["groups"]),
            "observation_count": active["total"],
            "observation_ids": list(active["observation_ids"]),
            "accepted_correction_ids": accepted,
            "status_before": check["status"],
            "supersedes_previous": had_prior_audit,
        }
        check["audits"].append(audit)
        # 补核轮次上重新审核：原始审核仍完整保留在 audits[0]。
        check["status"] = (
            STATUS_RECHECKED
            if (had_prior_audit or check.get("supplemented"))
            else STATUS_AUDITED
        )
        check["current_version"] = relation_version
        check["checkpoint"] = None

        prior_audits = check["audits"][:-1]
        if prior_audits:
            audit["superseded_audit_seq"] = prior_audits[-1]["seq"]
            audit["original_audit_seq"] = prior_audits[0]["seq"]
        if accepted:
            from app.services.observation import observation_service

            for observation_id in audit["observation_ids"]:
                observation_service.mark_rechecked(
                    observation_id, check["id"], path_revision, relation_version
                )
        check["events"].append({
            "seq": self._tick(), "at": _now(), "type": "audit",
            "operator": operator, "revision": path_revision,
            "relation_version": relation_version,
        })
        return self._view(check)

    def supplement_check(
        self,
        check_id: int,
        *,
        operator: str = "",
        remark: str | None = None,
    ) -> dict[str, Any]:
        check = self._get_record(check_id)
        if check["status"] != STATUS_PENDING_RECHECK:
            raise CheckError(f"核查 {check_id} 当前状态为{check['status']}，无需补核")
        self._append_supplement(check, operator=operator, remark=remark)
        return self._view(check)

    def _append_supplement(
        self,
        check: dict[str, Any],
        *,
        operator: str = "",
        remark: str | None = None,
    ) -> dict[str, Any]:
        """在原任务上追加一轮按新地点生成的关系快照（原轮次原样保留）。"""
        version = relation_service.relation_registry.current_version()
        related = set(check["related_observation_ids"])
        for revision in check["revisions"]:
            related.update(int(item) for item in revision["observation_ids"])
        scope_ids = set(check["route_ids"])
        # 沿用原任务路线范围；如果关系把观测移到了新路线，也把新路线纳入范围。
        for correction in check["affected_corrections"]:
            if correction["observation_id"] in related:
                scope_ids.add(int(correction["to_route_id"]))
        snapshot = self._build_snapshot(
            (int(item) for item in scope_ids),
            related,
            version,
        )
        snapshot.update({
            "revision": len(check["revisions"]) + 1,
            "reason": "supplement",
            "at": _now(),
            "opened_by": operator,
            "remark": remark,
            "previous_revision": len(check["revisions"]),
        })
        check["revisions"].append(snapshot)
        check["related_observation_ids"] = sorted(
            related | set(snapshot["observation_ids"])
        )
        check["route_ids"] = sorted(scope_ids | set(snapshot["route_ids"]))
        check["base_version"] = version
        check["current_version"] = version
        check["status"] = STATUS_IN_PROGRESS
        check["pending_recheck_version"] = None
        check["supplemented"] = True
        check["checkpoint"] = None
        check["events"].append({
            "seq": self._tick(), "at": _now(), "type": "supplement",
            "operator": operator, "revision": snapshot["revision"],
            "relation_version": version,
        })
        return snapshot

    # ------------------------------------------------------------------ 外部联动
    def mark_affected_by_correction(self, correction: dict[str, Any]) -> list[int]:
        """确认地点补正后，把涉及该观测的核查标记为待补核。"""
        affected: list[int] = []
        observation_id = int(correction["observation_id"])
        for check in self._checks.values():
            involved = any(
                observation_id in {int(row.get("id", 0)) for row in revision["rows"]}
                for revision in check["revisions"]
            )
            if not involved:
                continue
            if check["status"] == STATUS_PENDING_RECHECK:
                self._mark_pending(check, correction)
                affected.append(check["id"])
                continue
            self._mark_pending(check, correction)
            check["events"].append({
                "seq": self._tick(), "at": _now(), "type": "affected_by_correction",
                "correction_id": correction["id"],
            })
            affected.append(check["id"])
        return affected


check_registry = CheckRegistry()


# ---------------------------------------------------------------------- 模块级入口
def open_check(**kwargs: Any) -> dict[str, Any]:
    return check_registry.open_check(**kwargs)


def get_check(check_id: int) -> dict[str, Any]:
    return check_registry.get_check(check_id)


def list_checks(**kwargs: Any) -> list[dict[str, Any]]:
    return check_registry.list_checks(**kwargs)


def get_revision(check_id: int, revision_no: int) -> dict[str, Any]:
    return check_registry.get_revision(check_id, revision_no)


def list_revisions(check_id: int) -> list[dict[str, Any]]:
    return check_registry.list_revisions(check_id)


def interrupt_check(check_id: int, **kwargs: Any) -> dict[str, Any]:
    return check_registry.interrupt_check(check_id, **kwargs)


def resume_check(check_id: int, **kwargs: Any) -> dict[str, Any]:
    return check_registry.resume_check(check_id, **kwargs)


def audit_check(check_id: int, **kwargs: Any) -> dict[str, Any]:
    return check_registry.audit_check(check_id, **kwargs)


def supplement_check(check_id: int, **kwargs: Any) -> dict[str, Any]:
    return check_registry.supplement_check(check_id, **kwargs)


def mark_checks_affected(correction: dict[str, Any]) -> list[int]:
    return check_registry.mark_affected_by_correction(correction)


def reset_checks() -> None:
    check_registry.reset()


def check_for_observation(observation_id: int) -> list[dict[str, Any]]:
    """辅助：查看某条观测出现过的所有核查。"""
    return check_registry.list_checks(observation_id=observation_id)
