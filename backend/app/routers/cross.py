"""跨模块业务联动 API 路由。

提供模块间数据流查询与聚合端点，暴露真实业务联动数据给前端。
前缀：/api/cross
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.schemas import (
    CheckActionPayload,
    CheckAuditPayload,
    CheckOpenPayload,
    CorrectionDecisionPayload,
    CorrectionPayload,
)
from app.services import check_service, relation_service
from app.services.check_service import CheckError
from app.services.cross_service import (
    camera_yielded_observations,
    cross_dashboard,
    disease_triggered_incidents,
    fire_prevention_routes,
    observation_driven_habitats,
    observation_linked_samples,
    report_cross_summary,
    route_illegal_clues,
    route_observation_board,
    route_observations,
)
from app.services.relation_service import RelationError

router = APIRouter(prefix="/api/cross", tags=["跨模块联动"])


@router.get("/route/{route_id}/observations")
def get_route_observations(
    route_id: int, version: int | None = Query(default=None)
) -> dict:
    """查询指定巡护路线上报的物种观测记录。

    不传 ``version`` 时沿用当前生效关系，行为与历史接口一致；
    传入 ``version`` 时按该关系版本返回，供核查核对时与看板分组对齐。
    """
    if version is not None:
        try:
            relation_service.version_info(version)
        except RelationError as error:
            raise HTTPException(status_code=404, detail=str(error))
    records, message = route_observations(route_id, version)
    return {
        "ok": True,
        "message": message,
        "route_id": route_id,
        "relation_version": (
            version
            if version is not None
            else relation_service.relation_registry.current_version()
        ),
        "observations": records,
    }


@router.get("/route/{route_id}/observation-board")
def get_route_observation_board(
    route_id: int, version: int | None = Query(default=None)
) -> dict:
    """路线观测联动分组：看板分组与路线明细来自同一个关系版本。"""
    try:
        payload, message = route_observation_board(route_id, version)
    except RelationError as error:
        raise HTTPException(status_code=404, detail=str(error))
    if not payload:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, **payload}


@router.get("/route/{route_id}/illegal-clues")
def get_route_illegal_clues(route_id: int) -> dict:
    """查询指定巡护路线上报的违法线索。"""
    records, message = route_illegal_clues(route_id)
    return {"ok": True, "message": message, "route_id": route_id, "illegal_clues": records}


@router.get("/observation/{observation_id}/habitats")
def get_observation_habitats(observation_id: int) -> dict:
    """查询由物种观测驱动的栖息地评估。"""
    records, message = observation_driven_habitats(observation_id)
    return {
        "ok": True,
        "message": message,
        "observation_id": observation_id,
        "habitat_records": records,
    }


@router.get("/observation/{observation_id}/samples")
def get_observation_samples(observation_id: int) -> dict:
    """查询物种观测关联的样本采集记录。"""
    records, message = observation_linked_samples(observation_id)
    return {
        "ok": True,
        "message": message,
        "observation_id": observation_id,
        "samples": records,
    }


@router.get("/camera/{camera_id}/observations")
def get_camera_observations(camera_id: int) -> dict:
    """查询红外相机数据回收产生的物种观测记录。"""
    records, message = camera_yielded_observations(camera_id)
    return {
        "ok": True,
        "message": message,
        "camera_id": camera_id,
        "observations": records,
    }


@router.get("/fire-prevention/{fire_id}/route")
def get_fire_prevention_route(fire_id: int) -> dict:
    """查询防火监测记录关联的巡护路线。"""
    route, message = fire_prevention_routes(fire_id)
    if route is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "fire_id": fire_id, "route": route}


@router.get("/disease/{disease_id}/incidents")
def get_disease_incidents(disease_id: int) -> dict:
    """查询疫病监测触发的突发事件。"""
    records, message = disease_triggered_incidents(disease_id)
    return {
        "ok": True,
        "message": message,
        "disease_id": disease_id,
        "incidents": records,
    }


@router.get("/report/{report_id}/summary")
def get_report_summary(report_id: int) -> dict:
    """获取年度报告跨模块汇总数据。"""
    summary, message = report_cross_summary(report_id)
    if not summary:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "report_id": report_id, "summary": summary}


@router.get("/dashboard")
def get_cross_dashboard() -> dict:
    """全局跨模块联动看板。"""
    dashboard = cross_dashboard()
    return {"ok": True, "dashboard": dashboard}


# ---------------------------------------------------------------- 关系版本 / 地点补正

@router.get("/relations/versions")
def get_relation_versions() -> dict:
    """列出路线—观测关系版本；看板与明细都可用版本号对齐口径。"""
    return {
        "ok": True,
        "current_version": relation_service.relation_registry.current_version(),
        "versions": relation_service.list_versions(),
    }


@router.get("/relations/versions/{version}")
def get_relation_version(version: int) -> dict:
    """查看单个关系版本的元数据与完整归属映射。"""
    try:
        info = relation_service.version_info(version)
    except RelationError as error:
        raise HTTPException(status_code=404, detail=str(error))
    assignment = {
        str(observation_id): route_id
        for observation_id, route_id in sorted(relation_service.assignment(version).items())
    }
    return {
        "ok": True,
        "version": version,
        "info": info,
        "assignment": assignment,
    }


@router.post("/corrections")
def submit_correction(payload: CorrectionPayload) -> dict:
    """登记地点补正。

    默认只登记为"待确认"，不改变任何已打开核查的关系；
    只有 ``confirm=true`` 时才立即生成新的关系版本。
    """
    try:
        record = relation_service.submit_correction(
            payload.observation_id,
            to_route_id=payload.to_route_id,
            to_route_name=payload.to_route_name,
            to_location=payload.to_location,
            submitted_by=payload.submitted_by,
            remark=payload.remark,
            idempotency_key=payload.idempotency_key,
        )
    except RelationError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if payload.confirm:
        try:
            record = relation_service.confirm_correction(
                record["id"], confirmed_by=payload.submitted_by, remark=payload.remark
            )
        except RelationError as error:
            raise HTTPException(status_code=400, detail=str(error))
        return {"ok": True, "message": "地点补正已确认，关系版本已更新", "correction": record}
    return {"ok": True, "message": "地点补正已登记，等待确认，原核查关系保持不变", "correction": record}


@router.get("/corrections")
def list_corrections(
    observation_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict:
    """地点补正列表。"""
    records = relation_service.list_corrections(
        observation_id=observation_id, status=status
    )
    return {"ok": True, "corrections": records, "total": len(records)}


@router.get("/corrections/{correction_id}")
def get_correction(correction_id: int) -> dict:
    try:
        record = relation_service.get_correction(correction_id)
    except RelationError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return {"ok": True, "correction": record}


@router.post("/corrections/{correction_id}/confirm")
def confirm_correction(correction_id: int, payload: CorrectionDecisionPayload) -> dict:
    """确认地点补正：生成新关系版本，并把受影响的已受理核查登记为待补核。"""
    try:
        record = relation_service.confirm_correction(
            correction_id,
            confirmed_by=payload.operator,
            remark=payload.remark,
        )
    except RelationError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {
        "ok": True,
        "message": f"地点补正已确认，关系版本更新为 {record.get('confirmed_version')}",
        "correction": record,
    }


@router.post("/corrections/{correction_id}/reject")
def reject_correction(correction_id: int, payload: CorrectionDecisionPayload) -> dict:
    try:
        record = relation_service.reject_correction(
            correction_id,
            rejected_by=payload.operator,
            remark=payload.remark,
        )
    except RelationError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {"ok": True, "message": "地点补正已否决，关系版本保持不变", "correction": record}


# ---------------------------------------------------------------- 联动核查

@router.post("/checks")
def open_check(payload: CheckOpenPayload) -> dict:
    """打开一次联动核查，固定当前关系版本并冻结观测明细。"""
    try:
        check = check_service.open_check(**payload.model_dump())
    except (CheckError, RelationError) as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {"ok": True, "message": "联动核查已打开", "check": check}


@router.get("/checks")
def list_checks(
    route_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    observation_id: int | None = Query(default=None),
) -> dict:
    checks = check_service.list_checks(
        route_id=route_id, status=status, observation_id=observation_id
    )
    return {"ok": True, "checks": checks, "total": len(checks)}


@router.get("/checks/{check_id}")
def get_check(check_id: int) -> dict:
    try:
        check = check_service.get_check(check_id)
    except CheckError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return {"ok": True, "check": check}


@router.get("/checks/{check_id}/revisions")
def list_check_revisions(check_id: int) -> dict:
    try:
        revisions = check_service.list_revisions(check_id)
        check = check_service.get_check(check_id)
    except CheckError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return {
        "ok": True,
        "check_id": check_id,
        "status": check["status"],
        "revisions": revisions,
    }


@router.get("/checks/{check_id}/revisions/{revision_no}")
def get_check_revision(check_id: int, revision_no: int) -> dict:
    try:
        revision = check_service.get_revision(check_id, revision_no)
    except CheckError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return {"ok": True, "check": revision}


@router.post("/checks/{check_id}/interrupt")
def interrupt_check(check_id: int, payload: CheckActionPayload) -> dict:
    try:
        check = check_service.interrupt_check(
            check_id, operator=payload.operator, reason=payload.remark
        )
    except CheckError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {"ok": True, "message": "核查已中断，本轮结果已保留", "check": check}


@router.post("/checks/{check_id}/resume")
def resume_check(check_id: int, payload: CheckActionPayload) -> dict:
    try:
        check = check_service.resume_check(
            check_id, operator=payload.operator
        )
    except CheckError as error:
        raise HTTPException(status_code=400, detail=str(error))
    message = (
        "核查已继续，关系有待补核变更"
        if check["status"] == check_service.STATUS_PENDING_RECHECK
        else "核查已继续，沿用中断前的本轮结果"
    )
    return {"ok": True, "message": message, "check": check}


@router.post("/checks/{check_id}/supplement")
def supplement_check(check_id: int, payload: CheckActionPayload) -> dict:
    """在原任务上按新地点追加一轮关系快照，继续办理待补核。"""
    try:
        check = check_service.supplement_check(
            check_id, operator=payload.operator, remark=payload.remark
        )
    except CheckError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {"ok": True, "message": "已按新地点追加补核快照，原审核记录保留", "check": check}


@router.post("/checks/{check_id}/audit")
def audit_check(check_id: int, payload: CheckAuditPayload) -> dict:
    """提交审核/补核确认；审核记录注明采用第几轮快照与哪个关系版本。"""
    try:
        check = check_service.audit_check(
            check_id,
            operator=payload.operator,
            remark=payload.remark,
            accept_correction_ids=payload.accept_correction_ids,
        )
    except CheckError as error:
        raise HTTPException(status_code=409, detail=str(error))
    audit = check["audits"][-1] if check.get("audits") else None
    return {"ok": True, "message": "核查已审核", "check": check, "audit": audit}