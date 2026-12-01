"""路线—观测关系版本、地点补正与联动核查的回归测试。

覆盖需求中的交错场景：
* 路线观测与物种观测共用关系解析；
* 看板分组与路线明细来自同一关系版本；
* 历史路线（含已废止）按原线路取得历史观测，看板按观测数降序；
* 核查中断后继续保留本轮结果；
* 迟到地点补正确认后原审核保留、核查待补核、原任务按新地点续办；
* 审核可注明采用哪一次核查/哪一轮快照/哪个关系版本。
"""
from __future__ import annotations

import pytest

from app.services import check_service, cross_service, relation_service
from app.services.observation import observation_service
from app.store import store


def _obs_ids(records: list[dict]) -> list[int]:
    return sorted(int(row["id"]) for row in records)


class TestLegacyRouteBehavior:
    def test_route_observations_unchanged_shape(self):
        records, message = cross_service.route_observations(1)
        assert _obs_ids(records) == [1, 4]
        assert "关联 2 条观测记录" in message

    def test_archived_route_keeps_history(self):
        # 已废止路线在关系版本里仍保留自己的观测归属（种子中为 0 条，但接口可用）。
        records, message = cross_service.route_observations(4)
        assert records == []
        assert "已废止" not in message or "西山旧防火通道" in message
        route = store.find("patrol_route", 4)
        assert route["status"] == "已废止"

    def test_dashboard_sorted_desc(self):
        density = cross_service.cross_dashboard()["route_obs_density"]
        counts = [item["linked_observations"] for item in density]
        assert counts == sorted(counts, reverse=True)


class TestSharedRelationResolution:
    def test_board_and_detail_share_version(self):
        payload, _ = cross_service.route_observation_board(1)
        assert payload["relation_version"] == relation_service.relation_registry.current_version()
        grouped = sum(group["count"] for group in payload["groups"])
        assert grouped == len(payload["observations"]) == payload["observation_count"]

    def test_dashboard_matches_detail(self):
        density = {
            item["route_name"]: item["linked_observations"]
            for item in cross_service.cross_dashboard()["route_obs_density"]
        }
        route = store.find("patrol_route", 1)
        records, _ = cross_service.route_observations(1)
        assert density[route["路线名称"]] == len(records)

    def test_no_double_count_when_moved(self):
        correction = relation_service.submit_correction(
            4, to_route_name="云顶山南坡巡护线", to_location="云顶山南坡沟谷"
        )
        relation_service.confirm_correction(correction["id"])
        south = [
            route for route in store.rows("patrol_route")
            if "南坡" in str(route.get("路线名称"))
        ][0]
        a_ids = _obs_ids(cross_service.route_observations(1)[0])
        b_ids = _obs_ids(cross_service.route_observations(south["id"])[0])
        assert 4 in b_ids
        assert 4 not in a_ids
        assert not set(a_ids) & set(b_ids)

    def test_board_groups_by_region(self):
        correction = relation_service.submit_correction(
            4, to_route_name="云顶山南坡巡护线", to_location="云顶山南坡沟谷"
        )
        relation_service.confirm_correction(correction["id"])
        payload, _ = cross_service.route_observation_board(1)
        assert payload["groups"][0]["region"] == "北坡"
        assert payload["observation_count"] == 1

    def test_board_groups_equal_check_groups_same_version(self):
        check = check_service.open_check(route_id=1)
        payload, _ = cross_service.route_observation_board(1, check["relation_version"])
        # 看板分组与核查分组必须完全一致（同一关系版本）。
        board = [(g["region"], g["route_id"], g["count"]) for g in payload["groups"]]
        snapshot = [(g["region"], g["route_id"], g["count"]) for g in check["groups"]]
        assert board == snapshot
        assert _obs_ids(payload["observations"]) == sorted(
            oid for group in check["groups"] for oid in group["observation_ids"]
        )

    def test_old_version_still_returns_historical_assignment(self):
        correction = relation_service.submit_correction(1, to_route_id=2)
        relation_service.confirm_correction(correction["id"])
        # 当前版本：观测1 已归到路线2
        assert _obs_ids(cross_service.route_observations(1)[0]) == [4] or \
            _obs_ids(cross_service.route_observations(1)[0]) == []
        # 版本1 快照：仍按原线路（路线1）取得历史观测
        historical, _ = cross_service.route_observations(1, version=1)
        assert _obs_ids(historical) == [1, 4]

    def test_next_shift_check_uses_corrected_relation(self):
        correction = relation_service.submit_correction(
            4, to_route_name="云顶山南坡巡护线", to_location="云顶山南坡沟谷"
        )
        relation_service.confirm_correction(correction["id"])
        south = [
            route for route in store.rows("patrol_route")
            if "南坡" in str(route.get("路线名称"))
        ][0]
        next_shift = check_service.open_check(route_id=1, operator="下一班核查员")
        # 下一班打开核查时固定的是补正后的关系版本
        assert next_shift["relation_version"] == relation_service.relation_registry.current_version()
        assert next_shift["observation_count"] == 1
        south_check = check_service.open_check(route_id=south["id"], operator="下一班核查员")
        assert south_check["observation_count"] == 1
        assert south_check["groups"][0]["region"] == "南坡"


class TestLateCorrectionSemantics:
    def test_submit_does_not_change_version(self):
        before = relation_service.relation_registry.current_version()
        relation_service.submit_correction(4, to_route_id=2)
        assert relation_service.relation_registry.current_version() == before
        assert _obs_ids(cross_service.route_observations(1)[0]) == [1, 4]

    def test_confirm_creates_new_version_and_moves(self):
        before = relation_service.relation_registry.current_version()
        correction = relation_service.submit_correction(4, to_route_id=2)
        record = relation_service.confirm_correction(correction["id"])
        assert record["confirmed_version"] == before + 1
        assert relation_service.relation_registry.current_version() == before + 1
        assert _obs_ids(cross_service.route_observations(2)[0]) == [2, 4]
        assert _obs_ids(cross_service.route_observations(1)[0]) == [1]

    def test_idempotent_confirm(self):
        correction = relation_service.submit_correction(4, to_route_id=2)
        first = relation_service.confirm_correction(correction["id"])
        second = relation_service.confirm_correction(correction["id"])
        assert first["confirmed_version"] == second["confirmed_version"]
        assert relation_service.relation_registry.current_version() == first["confirmed_version"]


class TestCheckInterleaving:
    def _north_check(self) -> dict:
        return check_service.open_check(route_id=1, operator="核查员甲")

    def test_open_freezes_version(self):
        check = self._north_check()
        assert check["relation_version"] == 1
        assert check["observation_count"] == 2
        assert check["groups"][0]["observation_ids"] == [1, 4]

    def test_interrupt_resume_keeps_result(self):
        check = self._north_check()
        interrupted = check_service.interrupt_check(check["id"], operator="甲")
        assert interrupted["status"] == "已中断"
        resumed = check_service.resume_check(check["id"], operator="甲")
        assert resumed["status"] == "进行中"
        assert resumed["observation_count"] == 2
        assert resumed["revision"] == 1
        assert resumed["checkpoint"]["observation_ids"] == [1, 4]

    def test_resume_after_late_correction_still_keeps_snapshot(self):
        check = self._north_check()
        check_service.interrupt_check(check["id"], operator="甲")
        correction = relation_service.submit_correction(4, to_route_id=2)
        # 补正尚在途中：登记不改变核查快照
        resumed = check_service.resume_check(check["id"], operator="甲")
        assert resumed["observation_count"] == 2
        assert resumed["relation_version"] == 1
        # 后续确认才让核查待补核
        relation_service.confirm_correction(correction["id"])
        assert check_service.get_check(check["id"])["status"] == "待补核"

    def test_supplement_only_adds_new_revision(self):
        check = self._north_check()
        correction = relation_service.submit_correction(4, to_route_name="云顶山南坡巡护线")
        relation_service.confirm_correction(correction["id"])
        assert check_service.get_check(check["id"])["status"] == "待补核"
        supplemented = check_service.supplement_check(check["id"], operator="甲")
        assert supplemented["revision"] == 2
        assert supplemented["revision_count"] == 2
        assert supplemented["observation_count"] == 2
        revisions = check_service.get_check(check["id"])["revisions"]
        # 第一轮原样保留，仍是版本 1，两条观测都在北坡
        assert revisions[0]["relation_version"] == 1
        assert revisions[0]["total"] == 2
        # 第二轮版本 2：北坡 1 条、南坡 1 条
        groups = {group["region"]: group["count"] for group in revisions[1]["groups"]}
        assert groups == {"北坡": 1, "南坡": 1}

    def test_check_audit_blocked_while_pending(self):
        check = self._north_check()
        correction = relation_service.submit_correction(4, to_route_id=2)
        relation_service.confirm_correction(correction["id"])
        with pytest.raises(check_service.CheckError):
            check_service.audit_check(check["id"], operator="审核员")

    def test_check_audit_after_supplement_records_both(self):
        check = self._north_check()
        correction = relation_service.submit_correction(4, to_route_id=2)
        relation_service.confirm_correction(correction["id"])
        check_service.supplement_check(check["id"], operator="甲")
        audited = check_service.audit_check(
            check["id"], operator="审核员", accept_correction_ids=[correction["id"]]
        )
        assert audited["status"] == "已补核"
        assert len(audited["audits"]) == 1
        assert audited["audits"][0]["revision"] == 2
        assert audited["audits"][0]["relation_version"] == 2
        assert audited["audits"][0]["accepted_correction_ids"] == [correction["id"]]

    def test_supplement_without_correction_keeps_counts(self):
        # 补核只针对本任务，不把别的核查的观测算进来。
        north = check_service.open_check(route_id=1, operator="甲")
        west = check_service.open_check(route_id=4, operator="乙")
        assert north["observation_count"] == 2
        assert west["observation_count"] == 0


class TestObservationAuditCitations:
    def test_audit_cites_check_revision(self):
        check = check_service.open_check(route_id=1, operator="甲")
        entry, message = observation_service.audit(
            4, check_id=check["id"], check_revision=1, operator="审核员"
        )
        assert entry is not None
        assert entry["审核核查ID"] == check["id"]
        assert entry["审核快照轮次"] == 1
        assert entry["审核关系版本"] == 1
        assert "采用核查" in message

    def test_audit_before_correction_confirmed_is_effective(self):
        check = check_service.open_check(route_id=1, operator="甲")
        relation_service.submit_correction(4, to_route_id=2)
        entry, message = observation_service.audit(4, check_id=check["id"])
        assert entry is not None
        assert entry["审核状态"] == "已生效"
        assert entry["待补核"] is False
        assert "待确认地点补正" in message

    def test_audit_after_confirmation_requires_recheck(self):
        check = check_service.open_check(route_id=1, operator="甲")
        relation_service.submit_correction(4, to_route_id=2)
        entry, message = observation_service.audit(4, check_id=check["id"])
        assert entry is not None and entry["审核状态"] == "已生效"
        correction = relation_service.list_corrections(observation_id=4)[0]
        relation_service.confirm_correction(correction["id"])
        # 原审核不再自动生效，观测进入待补核，原审核引用仍然保留。
        retry, retry_message = observation_service.audit(4, check_id=check["id"])
        assert retry is None
        assert "待补核" in retry_message
        current = store.find("observation", 4)
        assert current.get("审核核查ID") == check["id"]
        assert current.get("审核状态") == "待补核"
        assert current.get("待补核") is True

    def test_audit_without_check_stays_legacy(self):
        entry, message = observation_service.audit(4)
        assert entry is not None
        assert entry["status"] == "已确认"
        assert "审核核查ID" not in entry

    def test_recheck_clears_pending(self):
        check = check_service.open_check(route_id=1, operator="甲")
        correction = relation_service.submit_correction(4, to_route_id=2)
        relation_service.confirm_correction(correction["id"])
        check_service.supplement_check(check["id"], operator="甲")
        check_service.audit_check(
            check["id"], operator="审核员", accept_correction_ids=[correction["id"]]
        )
        entry = store.find("observation", 4)
        assert entry["审核状态"] == "已补核"
        assert entry["待补核"] is False
        assert entry["审核快照轮次"] == 2
