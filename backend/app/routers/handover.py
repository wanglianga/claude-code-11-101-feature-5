"""跨承包商分段交接 API（feature-5）。

全部写操作需要登录；现场员/调度员/承包商账号均可在“现场交接”页面操作，
关键规则全部在 services.handover 中强制，不依赖前端按钮。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_db
from ..handover_models import (
    Contractor,
    Defect,
    Handover,
    HandoverLot,
    Inspection,
    InterfacePoint,
    OccupancyGrant,
    ResponsibilityEvent,
    WorkCase,
    WorkSegment,
)
from ..models import User
from ..security import get_current_user
from ..services import handover as hv
from ..services.handover_board import handover_board

router = APIRouter(prefix="/api/handover", tags=["handover"])


# ---------------------------------------------------------------- 看板


@router.get("/board")
def get_board(db: Session = Depends(get_db)):
    return handover_board(db)


@router.post("/scenarios/run")
def run_scenarios(db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    from ..services.hv_scenarios import run_all_scenarios
    return run_all_scenarios(db)


# ---------------------------------------------------------------- 输入模型


class SegmentIn(BaseModel):
    code: str | None = None
    name: str
    start_m: int
    end_m: int
    lane_no: int = 1
    road_id: int | None = 1
    boundaries: list[int] | None = None
    with_grant: bool = True
    approval_no: str = ""
    grant_reason: str = "施工段初始批准占道范围"


class LotIn(BaseModel):
    segment_id: int
    name: str = ""
    code: str | None = None
    start_m: int
    end_m: int


class BoundaryCorrectIn(BaseModel):
    old_boundary_m: int | None = None
    new_boundary_m: int
    reason: str = "现场复测更正分段边界"
    confirm_responsibility_change: bool = False


class GrantIn(BaseModel):
    segment_id: int | None = None
    road_id: int | None = 1
    start_m: int
    end_m: int
    lane_no: int = 1
    approval_no: str = ""
    grant_kind: str = "additional"
    reason: str = "跨界施工前申请新增占道范围"


class InspectionSpec(BaseModel):
    kind: str
    report_no: str = ""
    result: str = "pass"
    inspected_at: datetime | None = None
    inspector_name: str = ""
    start_m: int | None = None
    end_m: int | None = None


class MaterialSpec(BaseModel):
    name: str
    doc_no: str = ""


class DefectSpec(BaseModel):
    title: str
    description: str = ""
    severity: str = "major"
    start_m: int | None = None
    end_m: int | None = None


class CompletionIn(BaseModel):
    segment_id: int
    trade: str | None = None
    lot_id: int | None = None
    contractor_id: int | None = None
    start_m: int | None = None
    end_m: int | None = None
    completed_at: datetime | None = None
    note: str = ""
    inspections: list[InspectionSpec] = []
    materials: list[MaterialSpec] = []
    defects: list[DefectSpec] = []


class ExtraInspectionIn(BaseModel):
    segment_id: int
    trade: str
    lot_id: int | None = None
    kind: str
    result: str = "pass"
    report_no: str = ""
    inspector_name: str = ""
    inspected_at: datetime | None = None
    start_m: int | None = None
    end_m: int | None = None


class WithdrawIn(BaseModel):
    reason: str = ""


class DefectIn(BaseModel):
    segment_id: int
    title: str
    description: str = ""
    severity: str = "major"
    trade: str = "base"
    lot_id: int | None = None
    responsible_contractor_id: int | None = None
    start_m: int
    end_m: int


class DefectCloseIn(BaseModel):
    close_note: str = "已返工复检合格，缺陷闭环"


class WorkCaseDecisionIn(BaseModel):
    decision: str  # stop / continue
    note: str = ""


class InterfaceIn(BaseModel):
    segment_id: int
    code: str | None = None
    name: str = "共同接口"
    chainage_m: int
    kind: str = "lot_joint"
    lot_left_id: int | None = None
    lot_right_id: int | None = None
    influence_m: int = 25


class ConclusionIn(BaseModel):
    side: str
    result: str
    contractor_id: int | None = None
    party_name: str = ""
    inspector_name: str = ""
    note: str = ""


class HandoverIn(BaseModel):
    segment_id: int
    lot_id: int | None = None
    mode: str = "segmented"
    start_m: int | None = None
    end_m: int | None = None
    to_contractor_id: int | None = None
    submit_note: str = ""


class SignIn(BaseModel):
    sign_note: str = ""


class ActualWorkIn(BaseModel):
    segment_id: int
    trade: str | None = "pave"
    contractor_id: int | None = None
    start_m: int
    end_m: int
    worked_at: datetime | None = None
    note: str = ""


class DemobIn(BaseModel):
    contractor_id: int
    note: str = ""


class FinalIn(BaseModel):
    note: str = ""


class ResponsibilityChangeIn(BaseModel):
    segment_id: int
    trade: str
    contractor_id: int
    start_m: int
    end_m: int
    reason: str


# ---------------------------------------------------------------- 施工段/区段


@router.post("/segments")
def create_segment(body: SegmentIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    if body.end_m <= body.start_m:
        raise HTTPException(422, "施工段范围非法")
    code = body.code or hv.new_code("SG")
    seg = WorkSegment(
        code=code, name=body.name, road_id=body.road_id, lane_no=body.lane_no,
        start_m=body.start_m, end_m=body.end_m,
    )
    db.add(seg)
    db.flush()

    bounds = sorted({body.start_m, *(body.boundaries or []), body.end_m})
    bounds = [b for b in bounds if body.start_m <= b <= body.end_m]
    if bounds[0] != body.start_m:
        bounds.insert(0, body.start_m)
    if bounds[-1] != body.end_m:
        bounds.append(body.end_m)
    # 去重保序
    ub = []
    for b in bounds:
        if not ub or ub[-1] != b:
            ub.append(b)
    for i, (a, b) in enumerate(zip(ub, ub[1:]), 1):
        default_names = {1: "西半段", 2: "东半段"}
        lot = HandoverLot(
            segment_id=seg.id,
            code=f"{code}-L{i}",
            name=default_names.get(i, f"第{i}区段"),
            ordinal=i, start_m=a, end_m=b,
        )
        db.add(lot)

    if body.with_grant:
        db.add(OccupancyGrant(
            code=hv.new_code("ZD"), road_id=body.road_id, segment_id=seg.id,
            approval_no=body.approval_no or f"占道批准-{code}",
            start_m=body.start_m, end_m=body.end_m, lane_no=body.lane_no,
            grant_kind="initial", reason=body.grant_reason, granted_by=user.id,
        ))

    # 工序链初始责任指派（每道工序一个主承包商）
    for t in hv.TRADE_CHAIN:
        c = hv.default_contractor(db, t)
        db.add(ResponsibilityEvent(
            segment_id=seg.id, start_m=seg.start_m, end_m=seg.end_m,
            trade=t, contractor_id=c.id, event_kind="assign",
            detail=f"开工前指派 {c.name} 承担本施工段{hv.TRADE_LABELS[t]}工序",
            operator_id=user.id,
        ))
    db.commit()
    return {"ok": True, "id": seg.id, "code": seg.code}


@router.post("/lots")
def create_lot(body: LotIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    if body.end_m <= body.start_m:
        raise HTTPException(422, "区段范围非法")
    count = len(seg.lots) + 1
    lot = HandoverLot(
        segment_id=seg.id, code=body.code or f"{seg.code}-L{count}",
        name=body.name or f"第{count}区段", ordinal=count,
        start_m=body.start_m, end_m=body.end_m,
    )
    db.add(lot)
    db.commit()
    return {"ok": True, "id": lot.id}


@router.post("/segments/{segment_id}/correct-boundary")
def correct_boundary(segment_id: int, body: BoundaryCorrectIn,
                     db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, segment_id)
    corr = hv.correct_boundary(
        db, seg, old_boundary_m=body.old_boundary_m,
        new_boundary_m=body.new_boundary_m, reason=body.reason, user=user,
        confirm_responsibility_change=body.confirm_responsibility_change,
    )
    return {"ok": True, "id": corr.id}


# ---------------------------------------------------------------- 占道范围


@router.post("/grants")
def create_grant(body: GrantIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    if body.end_m <= body.start_m:
        raise HTTPException(422, "批准范围非法")
    g = OccupancyGrant(
        code=hv.new_code("ZD"), road_id=body.road_id, segment_id=body.segment_id,
        approval_no=body.approval_no or hv.new_code("XZ"),
        start_m=body.start_m, end_m=body.end_m, lane_no=body.lane_no,
        grant_kind=body.grant_kind, reason=body.reason, granted_by=user.id,
    )
    db.add(g)
    db.commit()
    return {"ok": True, "id": g.id, "code": g.code}


# ---------------------------------------------------------------- 报验/检验


@router.post("/completions")
def create_completion(body: CompletionIn, db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    sub = hv.create_completion(
        db, seg, contractor_id=body.contractor_id, trade_hint=body.trade,
        lot_id=body.lot_id,
        start_m=body.start_m, end_m=body.end_m,
        completed_at=body.completed_at, note=body.note,
        inspections=[i.model_dump() for i in body.inspections],
        materials=[m.model_dump() for m in body.materials],
        defects=[d.model_dump() for d in body.defects],
        user=user,
    )
    return {"ok": True, "id": sub.id, "code": sub.code,
            "disposition": sub.disposition, "late_reason": sub.late_reason}


@router.post("/inspections")
def add_inspection(body: ExtraInspectionIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    insp = hv.add_inspection(
        db, seg, trade=body.trade, lot_id=body.lot_id, kind=body.kind,
        result=body.result, report_no=body.report_no,
        inspector_name=body.inspector_name, inspected_at=body.inspected_at,
        start_m=body.start_m, end_m=body.end_m, user=user,
    )
    return {"ok": True, "id": insp.id}


@router.post("/inspections/{inspection_id}/withdraw")
def withdraw_inspection(inspection_id: int, body: WithdrawIn,
                        db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    insp = db.get(Inspection, inspection_id)
    if not insp:
        raise HTTPException(404, "检验结论不存在")
    result = hv.withdraw_inspection(db, insp, body.reason, user)
    return {"ok": True, **result}


# ---------------------------------------------------------------- 缺陷/处置


@router.post("/defects")
def create_defect(body: DefectIn, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    hv.get_segment(db, body.segment_id)
    d = hv.raise_defect(
        db, segment_id=body.segment_id, title=body.title,
        description=body.description, severity=body.severity, trade=body.trade,
        lot_id=body.lot_id,
        responsible_contractor_id=body.responsible_contractor_id,
        start_m=body.start_m, end_m=body.end_m, user=user,
    )
    return {"ok": True, "id": d.id, "code": d.code}


@router.post("/defects/{defect_id}/close")
def close_defect(defect_id: int, body: DefectCloseIn,
                 db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    from datetime import datetime
    d = db.get(Defect, defect_id)
    if not d:
        raise HTTPException(404, "缺陷不存在")
    d.status = "closed"
    d.close_note = body.close_note
    d.closed_by = user.id
    d.closed_at = datetime.now()
    db.commit()
    return {"ok": True}


@router.post("/work-cases/{case_id}/decide")
def decide_case(case_id: int, body: WorkCaseDecisionIn,
                db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    wc = db.get(WorkCase, case_id)
    if not wc:
        raise HTTPException(404, "停续工处置单不存在")
    hv.decide_work_case(db, wc, body.decision, body.note, user)
    return {"ok": True, "status": wc.status}


# ---------------------------------------------------------------- 共同接口


@router.post("/interfaces")
def create_interface(body: InterfaceIn, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    hv.get_segment(db, body.segment_id)
    ip = InterfacePoint(
        code=body.code or hv.new_code("JK"), segment_id=body.segment_id,
        name=body.name, chainage_m=body.chainage_m, kind=body.kind,
        lot_left_id=body.lot_left_id, lot_right_id=body.lot_right_id,
        influence_m=body.influence_m,
    )
    db.add(ip)
    db.commit()
    return {"ok": True, "id": ip.id, "code": ip.code}


@router.post("/interfaces/{interface_id}/conclusions")
def add_conclusion(interface_id: int, body: ConclusionIn,
                   db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    ip = db.get(InterfacePoint, interface_id)
    if not ip:
        raise HTTPException(404, "接口不存在")
    res = hv.add_interface_conclusion(
        db, ip, side=body.side, result=body.result, user=user,
        contractor_id=body.contractor_id, party_name=body.party_name,
        inspector_name=body.inspector_name, note=body.note,
    )
    return {"ok": True, **res}


# ---------------------------------------------------------------- 交接单


@router.post("/handovers")
def create_handover(body: HandoverIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    if body.lot_id is None and (body.start_m is None or body.end_m is None):
        # 整段交接默认覆盖整个施工段
        start_m, end_m = seg.start_m, seg.end_m
    else:
        start_m = body.start_m if body.start_m is not None else seg.start_m
        end_m = body.end_m if body.end_m is not None else seg.end_m
    ho = hv.create_handover(
        db, seg, mode=body.mode, start_m=start_m, end_m=end_m,
        to_contractor_id=body.to_contractor_id, lot_id=body.lot_id,
        user=user, submit_note=body.submit_note,
    )
    return {"ok": True, "id": ho.id, "code": ho.code}


@router.get("/handovers/{handover_id}/blockers")
def get_blockers(handover_id: int, db: Session = Depends(get_db)):
    ho = db.get(Handover, handover_id)
    if not ho:
        raise HTTPException(404, "交接单不存在")
    return hv.handover_blockers(db, ho)


@router.post("/handovers/{handover_id}/sign")
def sign_handover(handover_id: int, body: SignIn,
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    ho = hv.sign_handover(db, handover_id, user, body.sign_note)
    return {"ok": True, "id": ho.id, "code": ho.code, "status": ho.status,
            "lock_version": ho.lock_version}


# ---------------------------------------------------------------- 实际作业


@router.post("/actual-works")
def add_actual_work(body: ActualWorkIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    w = hv.record_actual_work(
        db, seg, trade=body.trade, contractor_id=body.contractor_id,
        start_m=body.start_m, end_m=body.end_m, worked_at=body.worked_at,
        note=body.note, user=user,
    )
    return {"ok": True, "id": w.id}


# ---------------------------------------------------------------- 责任变更/撤场/最终验收


@router.post("/responsibility-change")
def responsibility_change(body: ResponsibilityChangeIn,
                          db: Session = Depends(get_db),
                          user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, body.segment_id)
    c = hv.get_contractor(db, body.contractor_id)
    db.add(ResponsibilityEvent(
        segment_id=seg.id, start_m=body.start_m, end_m=body.end_m,
        trade=body.trade, contractor_id=c.id, event_kind="change",
        detail=f"责任变更登记：{hv.TRADE_LABELS.get(body.trade, body.trade)}工序 "
               f"{body.start_m}–{body.end_m} 责任单位调整为 {c.name}。原因：{body.reason}",
        operator_id=user.id,
    ))
    db.commit()
    return {"ok": True}


@router.get("/contractors/{contractor_id}/demob-precheck")
def demob_precheck(contractor_id: int, db: Session = Depends(get_db)):
    c = hv.get_contractor(db, contractor_id)
    return hv.demob_precheck(db, c)


@router.post("/demobilizations")
def demobilize(body: DemobIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    c = hv.get_contractor(db, body.contractor_id)
    rec = hv.demobilize(db, c, body.note, user)
    return {"ok": True, "id": rec.id, "code": rec.code}


@router.post("/segments/{segment_id}/final-acceptance")
def final_acceptance(segment_id: int, body: FinalIn,
                    db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    seg = hv.get_segment(db, segment_id)
    fa = hv.final_accept_segment(db, seg, body.note, user)
    return {"ok": True, "id": fa.id, "code": fa.code}
