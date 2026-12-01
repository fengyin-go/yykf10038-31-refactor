"""路线—观测关系解析：巡护路线与物种观测共用同一份关系版本。

业务背景
--------
巡护路线（patrol_route）与物种观测（observation）之间的关联原先直接读取
观测记录上的 ``linked_route_id``。当"地点补正"与"分组核查"交错发生时，
看板分组和路线明细可能在不同时刻读到不同的关联，导致同一条观测同时出现
在北坡和南坡。

这里把"路线—观测关系"抽成**不可变的关系版本**：

* 版本 1 由种子数据的 ``linked_route_id`` 生成；
* 地点补正提交时只登记为"待确认"，不改变任何已打开核查的关系；
* 地点补正确认后才生成新的关系版本（观测从原路线移到目标路线）；
* 每个版本都是完整的 ``观测ID -> 路线ID`` 映射，跨路线移入不会重复计数。

核查（``check_service``）打开时固定一个关系版本并冻结明细，因此同一个核查
的看板分组与路线明细永远来自同一条关系。旧的路线查询接口默认仍走"当前生效
版本"，在没有任何补正确认时与历史行为完全一致；历史路线（含已废止路线）
依然可以按原线路取得历史观测，联动看板仍按观测条数从多到少排序。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from app.store import store


class RelationError(ValueError):
    """关系/补正相关的可读业务错误。"""


# 分组用的片区提示词，先匹配更具体的地点。
_REGION_HINTS: tuple[str, ...] = (
    "北坡",
    "南坡",
    "东岭",
    "清水河",
    "西山",
    "主峰",
    "湿地",
    "实验区",
    "缓冲区",
)


def region_of(text: Any) -> str:
    """从地点/路线文本中提取片区名，用于按片区（北坡/南坡…）分组。

    找不到已知片区时保留原文，空值记为"未标注"。
    """
    value = str(text or "").strip()
    for hint in _REGION_HINTS:
        if hint in value:
            return hint
    return value or "未标注"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RelationRegistry:
    """内存关系版本仓库；真实项目可替换为数据库表，接口保持不变。"""

    def __init__(self) -> None:
        self.reset()

    # ------------------------------------------------------------------ 生命周期
    def reset(self) -> None:
        self._versions: dict[int, dict[str, Any]] = {}
        self._current: int = 0
        self._corrections: dict[int, dict[str, Any]] = {}
        self._next_correction_id: int = 1
        self._seq: int = 0

    def _tick(self) -> int:
        self._seq += 1
        return self._seq

    def ensure(self) -> None:
        """惰性建立初始关系版本（版本 1）。"""
        if self._versions:
            return
        assignment: dict[int, int] = {}
        for row in store.rows("observation"):
            try:
                observation_id = int(row.get("id", 0))
            except (TypeError, ValueError):
                continue
            route_id = row.get("linked_route_id")
            if not observation_id or route_id is None:
                continue
            try:
                assignment[observation_id] = int(route_id)
            except (TypeError, ValueError):
                continue
        self._versions[1] = {
            "version": 1,
            "label": "初始关联",
            "reason": "seed",
            "assignment": assignment,
            "created_seq": self._tick(),
            "created_at": _now(),
            "correction_id": None,
            "base_version": None,
        }
        self._current = 1

    # ------------------------------------------------------------------ 版本读取
    def current_version(self) -> int:
        self.ensure()
        return self._current

    def version_info(self, version: int | None = None) -> dict[str, Any]:
        """返回版本元数据（不含完整映射），用于接口展示。"""
        self.ensure()
        number = int(version if version is not None else self._current)
        info = self._versions.get(number)
        if info is None:
            raise RelationError(f"关系版本 {number} 不存在")
        payload = {key: value for key, value in info.items() if key != "assignment"}
        payload["observation_count"] = len(info["assignment"])
        payload["route_count"] = len(set(info["assignment"].values()))
        return payload

    def list_versions(self) -> list[dict[str, Any]]:
        self.ensure()
        return [
            self.version_info(number)
            for number in sorted(self._versions)
        ]

    def assignment(self, version: int | None = None) -> dict[int, int]:
        """返回 ``观测ID -> 路线ID``。

        * 指定 ``version``：严格返回该版本快照，核查据此保证前后一致；
        * 不指定：返回当前生效版本，并把版本建立之后新登记的观测按其
          ``linked_route_id`` 合并进来（新数据不回溯写进历史版本）。
        """
        self.ensure()
        if version is not None:
            info = self._versions.get(int(version))
            if info is None:
                raise RelationError(f"关系版本 {version} 不存在")
            return dict(info["assignment"])

        base = dict(self._versions[self._current]["assignment"])
        for row in store.rows("observation"):
            try:
                observation_id = int(row.get("id", 0))
            except (TypeError, ValueError):
                continue
            route_id = row.get("linked_route_id")
            if observation_id and observation_id not in base and route_id is not None:
                try:
                    base[observation_id] = int(route_id)
                except (TypeError, ValueError):
                    continue
        return base

    def route_of(self, observation_id: int, version: int | None = None) -> int | None:
        return self.assignment(version).get(int(observation_id))

    def observation_ids_for_route(
        self, route_id: int, version: int | None = None
    ) -> list[int]:
        assignment = self.assignment(version)
        ids = [oid for oid, rid in assignment.items() if rid == int(route_id)]
        return sorted(ids)

    def observations_for_route(
        self, route_id: int, version: int | None = None
    ) -> list[dict[str, Any]]:
        """按关系版本返回某条路线下的观测记录（保持仓库原始顺序）。"""
        assignment = self.assignment(version)
        records: list[dict[str, Any]] = []
        for row in store.rows("observation"):
            try:
                observation_id = int(row.get("id", 0))
            except (TypeError, ValueError):
                continue
            if assignment.get(observation_id) == int(route_id):
                records.append(row)
        return records

    # ------------------------------------------------------------------ 地点补正
    def _resolve_route(
        self,
        to_route_id: int | None,
        to_route_name: str | None,
        to_location: str | None,
    ) -> tuple[int, str]:
        if to_route_id is not None:
            route = store.find("patrol_route", int(to_route_id))
            if route is None:
                raise RelationError(f"目标路线 {to_route_id} 不存在")
            return int(to_route_id), str(route.get("路线名称") or to_route_id)
        name = (to_route_name or "").strip()
        if not name:
            raise RelationError("地点补正必须指定目标路线编号或目标路线名称")
        for route in store.rows("patrol_route"):
            if str(route.get("路线名称")) == name:
                return int(route.get("id", 0)), name
        # 目标片区尚无路线时补建一条待确认路线，保证关系有落点。
        rows = store.rows("patrol_route")
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        route = {
            "id": next_id,
            "status": "待确认",
            "pending": True,
            "abnormal": False,
            "路线名称": name,
            "覆盖区域": to_location or name,
            "路线长度": "待测量",
            "巡护频率": "待确定",
            "起止点位": "待确定",
            "负责人": "待分配",
            "路线状态": "待评估",
            "备注说明": "由地点补正确认自动建立，待路线管理员复核",
        }
        rows.append(route)
        return next_id, name

    def submit_correction(
        self,
        observation_id: int,
        *,
        to_route_id: int | None = None,
        to_route_name: str | None = None,
        to_location: str | None = None,
        submitted_by: str = "",
        remark: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """登记一笔地点补正；此时**不**改变任何关系版本。"""
        self.ensure()
        observation = store.find("observation", int(observation_id))
        if observation is None:
            raise RelationError(f"观测记录 {observation_id} 不存在")

        if idempotency_key:
            for record in self._corrections.values():
                if (
                    record.get("idempotency_key") == idempotency_key
                    and record.get("status") != "已否决"
                ):
                    return dict(record)

        route_id, route_name = self._resolve_route(
            to_route_id, to_route_name, to_location
        )
        current = self.assignment()
        observation_id = int(observation_id)
        from_route_id = current.get(
            observation_id, int(observation.get("linked_route_id") or 0) or None
        )
        from_location = observation.get("发现位置")
        target_location = (to_location or "").strip() or from_location
        # 片区优先取路线覆盖区域；否则退到观测/补正地点文本。
        from_route = self._route_row(from_route_id)
        to_route = self._route_row(route_id)
        from_region = region_of(
            (from_route or {}).get("覆盖区域")
            or (from_route or {}).get("路线名称")
            or from_location
        )
        to_region = region_of(
            (to_location or "").strip()
            or (to_route or {}).get("覆盖区域")
            or (to_route or {}).get("路线名称")
        )

        # 完全相同的待确认补正直接复用，避免重复提交生成多条。
        for record in self._corrections.values():
            if (
                record["status"] == "待确认"
                and record["observation_id"] == observation_id
                and record["to_route_id"] == route_id
                and record["to_location"] == target_location
            ):
                return dict(record)

        correction_id = self._next_correction_id
        self._next_correction_id += 1
        record = {
            "id": correction_id,
            "observation_id": observation_id,
            "observation_species": observation.get("观测物种"),
            "status": "待确认",
            "from_route_id": from_route_id,
            "from_route_name": self._route_name(from_route_id),
            "to_route_id": route_id,
            "to_route_name": route_name,
            "from_location": from_location,
            "to_location": target_location,
            "from_region": from_region,
            "to_region": to_region,
            "base_version": self._current,
            "confirmed_version": None,
            "submitted_by": submitted_by,
            "submitted_seq": self._tick(),
            "submitted_at": _now(),
            "confirmed_by": None,
            "confirmed_seq": None,
            "confirmed_at": None,
            "remark": remark,
            "confirm_remark": None,
            "idempotency_key": idempotency_key,
        }
        self._corrections[correction_id] = record
        return dict(record)

    def _route_name(self, route_id: int | None) -> str | None:
        route = self._route_row(route_id)
        if route is None:
            return None
        return str(route.get("路线名称") or route_id)

    def _route_row(self, route_id: int | None) -> dict[str, Any] | None:
        if route_id is None:
            return None
        return store.find("patrol_route", int(route_id))

    def confirm_correction(
        self,
        correction_id: int,
        *,
        confirmed_by: str = "",
        remark: str | None = None,
    ) -> dict[str, Any]:
        """确认地点补正：生成新的关系版本，并标记受影响的已受理核查。

        重复确认保持幂等，返回同一个版本。
        """
        self.ensure()
        record = self._corrections.get(int(correction_id))
        if record is None:
            raise RelationError(f"地点补正 {correction_id} 不存在")
        if record["status"] == "已确认":
            return dict(record)
        if record["status"] == "已否决":
            raise RelationError(f"地点补正 {correction_id} 已否决，不能确认")

        observation = store.find("observation", int(record["observation_id"]))
        if observation is None:
            raise RelationError(f"观测记录 {record['observation_id']} 不存在")

        assignment = self.assignment(self._current)
        assignment[int(record["observation_id"])] = int(record["to_route_id"])
        new_version = self._current + 1
        self._versions[new_version] = {
            "version": new_version,
            "label": f"地点补正#{record['id']}",
            "reason": "location_correction",
            "assignment": assignment,
            "created_seq": self._tick(),
            "created_at": _now(),
            "correction_id": record["id"],
            "base_version": record["base_version"],
        }
        self._current = new_version

        record.update({
            "status": "已确认",
            "confirmed_version": new_version,
            "confirmed_by": confirmed_by,
            "confirmed_seq": self._tick(),
            "confirmed_at": _now(),
            "confirm_remark": remark,
        })

        # 确认后同步观测记录本身，后续按当前版本读取的入口保持一致。
        if record.get("to_location"):
            observation["发现位置"] = record["to_location"]
        observation["linked_route_id"] = int(record["to_route_id"])
        observation["route_correction_id"] = record["id"]
        observation["relation_version"] = new_version

        # 已受理/已完成的核查若包含该观测，进入待补核；原快照不删除。
        from app.services import check_service as checks  # 延迟导入避免循环

        checks.mark_checks_affected(record)
        # 已生效的观测审核不再自动成立，转入待补核（原审核字段保留）。
        from app.services.observation import observation_service

        observation_service.mark_pending_recheck(record["observation_id"], record)
        return dict(record)

    def reject_correction(
        self,
        correction_id: int,
        *,
        rejected_by: str = "",
        remark: str | None = None,
    ) -> dict[str, Any]:
        record = self._corrections.get(int(correction_id))
        if record is None:
            raise RelationError(f"地点补正 {correction_id} 不存在")
        if record["status"] == "已确认":
            raise RelationError(f"地点补正 {correction_id} 已确认，不能否决")
        if record["status"] == "已否决":
            return dict(record)
        record.update({
            "status": "已否决",
            "rejected_by": rejected_by,
            "rejected_at": _now(),
            "reject_remark": remark,
        })
        return dict(record)

    def get_correction(self, correction_id: int) -> dict[str, Any]:
        record = self._corrections.get(int(correction_id))
        if record is None:
            raise RelationError(f"地点补正 {correction_id} 不存在")
        return dict(record)

    def list_corrections(
        self,
        *,
        observation_id: int | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        records: Iterable[dict[str, Any]] = self._corrections.values()
        result = []
        for record in records:
            if observation_id is not None and record["observation_id"] != int(observation_id):
                continue
            if status and record["status"] != status:
                continue
            result.append(dict(record))
        return sorted(result, key=lambda item: item["id"])

    def pending_correction_for(self, observation_id: int) -> dict[str, Any] | None:
        for record in self._corrections.values():
            if (
                record["observation_id"] == int(observation_id)
                and record["status"] == "待确认"
            ):
                return dict(record)
        return None


relation_registry = RelationRegistry()


# 模块级别名，便于其他服务直接引用同一份解析逻辑。
def current_version() -> int:
    return relation_registry.current_version()


def assignment(version: int | None = None) -> dict[int, int]:
    return relation_registry.assignment(version)


def route_of(observation_id: int, version: int | None = None) -> int | None:
    return relation_registry.route_of(observation_id, version)


def observations_for_route(
    route_id: int, version: int | None = None
) -> list[dict[str, Any]]:
    return relation_registry.observations_for_route(route_id, version)


def submit_correction(observation_id: int, **kwargs: Any) -> dict[str, Any]:
    return relation_registry.submit_correction(observation_id, **kwargs)


def confirm_correction(correction_id: int, **kwargs: Any) -> dict[str, Any]:
    return relation_registry.confirm_correction(correction_id, **kwargs)


def reject_correction(correction_id: int, **kwargs: Any) -> dict[str, Any]:
    return relation_registry.reject_correction(correction_id, **kwargs)


def list_corrections(**kwargs: Any) -> list[dict[str, Any]]:
    return relation_registry.list_corrections(**kwargs)


def get_correction(correction_id: int) -> dict[str, Any]:
    return relation_registry.get_correction(correction_id)


def list_versions() -> list[dict[str, Any]]:
    return relation_registry.list_versions()


def version_info(version: int | None = None) -> dict[str, Any]:
    return relation_registry.version_info(version)


def reset_relations() -> None:
    """测试/演示用：清空关系版本和补正记录。"""
    relation_registry.reset()
