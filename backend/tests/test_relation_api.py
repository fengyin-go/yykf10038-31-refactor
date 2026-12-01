"""关系版本、地点补正与联动核查的 API 集成测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _open_check(client: TestClient, **payload) -> dict:
    resp = client.post("/api/cross/checks", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["check"]


class TestVersionedRouteObservationAPI:
    def test_legacy_endpoint_shape_unchanged(self, client: TestClient):
        body = client.get("/api/cross/route/1/observations").json()
        assert {"ok", "message", "route_id", "observations"} <= set(body)
        assert sorted(row["id"] for row in body["observations"]) == [1, 4]
        assert body["relation_version"] == 1

    def test_version_query_pins_relation(self, client: TestClient):
        body = client.get("/api/cross/route/1/observations?version=1").json()
        assert body["relation_version"] == 1
        assert sorted(row["id"] for row in body["observations"]) == [1, 4]

    def test_board_groups_match_detail(self, client: TestClient):
        board = client.get("/api/cross/route/1/observation-board").json()
        detail = client.get("/api/cross/route/1/observations").json()
        assert board["relation_version"] == detail["relation_version"]
        assert board["observation_count"] == len(detail["observations"])
        assert sum(group["count"] for group in board["groups"]) == len(detail["observations"])

    def test_no_double_count_across_routes(self, client: TestClient):
        correction = client.post(
            "/api/cross/corrections",
            json={
                "observation_id": 4,
                "to_route_name": "云顶山南坡巡护线",
                "to_location": "云顶山南坡沟谷",
            },
        ).json()["correction"]
        client.post(f"/api/cross/corrections/{correction['id']}/confirm", json={"operator": "审核员"})
        north = {row["id"] for row in client.get("/api/cross/route/1/observations").json()["observations"]}
        south_routes = [
            route for route in client.get("/api/patrol_route").json()["items"]
            if "南坡" in str(route.get("路线名称"))
        ]
        south = {row["id"] for row in client.get(f"/api/cross/route/{south_routes[0]['id']}/observations").json()["observations"]}
        assert 4 in south
        assert 4 not in north
        assert not north & south

    def test_dashboard_desc_order_and_archived_route(self, client: TestClient):
        body = client.get("/api/cross/dashboard").json()["dashboard"]
        counts = [item["linked_observations"] for item in body["route_obs_density"]]
        assert counts == sorted(counts, reverse=True)
        archived = [
            item for item in body["route_obs_density"]
            if item["route_status"] == "已废止"
        ]
        assert archived, "已废止路线仍应出现在看板中"
        assert client.get("/api/cross/route/4/observations").status_code == 200


class TestCorrectionAPI:
    def test_submit_keeps_version_until_confirm(self, client: TestClient):
        before = client.get("/api/cross/relations/versions").json()["current_version"]
        submitted = client.post(
            "/api/cross/corrections", json={"observation_id": 4, "to_route_id": 2}
        ).json()
        assert submitted["correction"]["status"] == "待确认"
        assert client.get("/api/cross/relations/versions").json()["current_version"] == before
        confirmed = client.post(
            f"/api/cross/corrections/{submitted['correction']['id']}/confirm",
            json={"operator": "审核员"},
        ).json()
        assert confirmed["correction"]["confirmed_version"] == before + 1

    def test_one_shot_confirm(self, client: TestClient):
        body = client.post(
            "/api/cross/corrections",
            json={"observation_id": 4, "to_route_id": 2, "confirm": True},
        ).json()
        assert body["correction"]["status"] == "已确认"

    def test_reject_keeps_relation(self, client: TestClient):
        before = client.get("/api/cross/relations/versions").json()["current_version"]
        correction = client.post(
            "/api/cross/corrections", json={"observation_id": 4, "to_route_id": 2}
        ).json()["correction"]
        client.post(f"/api/cross/corrections/{correction['id']}/reject", json={"operator": "审核员"})
        assert client.get("/api/cross/relations/versions").json()["current_version"] == before
        detail = client.get("/api/cross/route/1/observations").json()
        assert 4 in {row["id"] for row in detail["observations"]}


class TestCheckAPI:
    def test_open_and_get(self, client: TestClient):
        check = _open_check(client, route_id=1, operator="核查员甲")
        fetched = client.get(f"/api/cross/checks/{check['id']}").json()["check"]
        assert fetched["status"] == "进行中"
        assert fetched["relation_version"] == 1
        assert fetched["observation_count"] == 2

    def test_interrupt_resume_keeps_revision(self, client: TestClient):
        check = _open_check(client, route_id=1)
        client.post(f"/api/cross/checks/{check['id']}/interrupt", json={"operator": "甲"})
        resumed = client.post(
            f"/api/cross/checks/{check['id']}/resume", json={"operator": "甲"}
        ).json()["check"]
        assert resumed["status"] == "进行中"
        assert resumed["revision"] == 1
        assert resumed["observation_count"] == 2

    def test_full_interleaved_flow(self, client: TestClient):
        check = _open_check(client, route_id=1, operator="甲")
        # 中断
        client.post(f"/api/cross/checks/{check['id']}/interrupt", json={"operator": "甲"})
        # 迟到补正登记（未确认）
        correction = client.post(
            "/api/cross/corrections",
            json={
                "observation_id": 4,
                "to_route_name": "云顶山南坡巡护线",
                "to_location": "云顶山南坡沟谷",
                "submitted_by": "审核员",
            },
        ).json()["correction"]
        # 继续核查：本轮结果仍在
        resumed = client.post(f"/api/cross/checks/{check['id']}/resume", json={}).json()["check"]
        assert resumed["status"] == "进行中"
        assert resumed["observation_count"] == 2
        # 确认补正 -> 待补核
        client.post(f"/api/cross/corrections/{correction['id']}/confirm", json={"operator": "审核员"})
        assert client.get(f"/api/cross/checks/{check['id']}").json()["check"]["status"] == "待补核"
        # 待补核时不允许审核
        blocked = client.post(f"/api/cross/checks/{check['id']}/audit", json={"operator": "审核员"})
        assert blocked.status_code == 409
        # 原任务按新地点补核
        supplemented = client.post(
            f"/api/cross/checks/{check['id']}/supplement", json={"operator": "甲"}
        ).json()["check"]
        assert supplemented["revision"] == 2
        assert supplemented["observation_count"] == 2
        groups = {group["region"]: group["count"] for group in supplemented["groups"]}
        assert groups == {"北坡": 1, "南坡": 1}
        # 原始快照完整保留
        revisions = client.get(f"/api/cross/checks/{check['id']}/revisions").json()["revisions"]
        assert revisions[0]["relation_version"] == 1
        assert revisions[0]["total"] == 2
        assert revisions[1]["relation_version"] == 2

    def test_audit_cites_revision_and_version(self, client: TestClient):
        check = _open_check(client, route_id=1, operator="甲")
        audited = client.post(
            f"/api/cross/checks/{check['id']}/audit",
            json={"operator": "审核员", "remark": "北坡核查通过"},
        ).json()
        assert audited["check"]["status"] == "已审核"
        assert audited["audit"]["revision"] == 1
        assert audited["audit"]["relation_version"] == 1
        assert audited["audit"]["observation_count"] == 2

    def test_observation_audit_accepts_check_reference(self, client: TestClient):
        check = _open_check(client, route_id=1, operator="甲")
        body = client.post(
            "/api/observation/4/actions",
            json={
                "action": "审核记录",
                "check_id": check["id"],
                "check_revision": 1,
                "operator": "审核员",
            },
        ).json()
        assert body["ok"] is True
        assert body["entry"]["审核核查ID"] == check["id"]
        assert body["entry"]["审核快照轮次"] == 1
        assert body["entry"]["审核关系版本"] == 1

    def test_observation_audit_blocked_after_confirmation(self, client: TestClient):
        check = _open_check(client, route_id=1, operator="甲")
        correction = client.post(
            "/api/cross/corrections", json={"observation_id": 4, "to_route_id": 2}
        ).json()["correction"]
        client.post(f"/api/cross/corrections/{correction['id']}/confirm", json={})
        body = client.post(
            "/api/observation/4/actions",
            json={"action": "审核记录", "check_id": check["id"], "operator": "审核员"},
        ).json()
        assert body["ok"] is False
        assert "待补核" in body["message"]

    def test_two_checks_counts_stay_separate(self, client: TestClient):
        north = _open_check(client, route_id=1, region="北坡")
        west = _open_check(client, route_id=4)
        assert north["observation_count"] == 2
        assert west["observation_count"] == 0
        # 两边的计数与明细各自完整
        assert sum(g["count"] for g in north["groups"]) == len(north["observations"]) == 2
        assert west["observations"] == [] and west["groups"] == []
