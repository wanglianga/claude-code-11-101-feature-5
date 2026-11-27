"""跨承包商交接看板的聚合 JSON 序列化。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..handover_models import (
    ActualWork,
    BoundaryCorrection,
    CompletionSubmission,
    Contractor,
    Defect,
    Demobilization,
    FinalAcceptance,
    Handover,
    HandoverLot,
    Inspection,
    InterfacePoint,
    MaterialDoc,
    OccupancyGrant,
    ResponsibilityEvent,
    WorkCase,
    WorkSegment,
)
from ..models import User
from .geometry import chainage_label
from .handover import (
    REQUIRED_INSPECTIONS,
    REQUIRED_MATERIALS,
    TRADE_LABELS,
    accepted_union,
    actual_union,
    demob_precheck,
    handover_blockers,
    merge_iv,
    outgoing_union,
    received_union,
    startable_union,
)


def _dt(v):
    return v.isoformat(timespec="minutes") if v else None


def _ranges(iv):
    return [{"start": s, "end": e, "length": e - s,
             "start_label": chainage_label(s), "end_label": chainage_label(e)}
            for s, e in merge_iv(list(iv))]


def _contractor_out(c: Contractor, pre: dict | None = None) -> dict:
    return {
        "id": c.id, "code": c.code, "name": c.name, "trade": c.trade,
        "trade_label": TRADE_LABELS.get(c.trade, c.trade),
        "leader_name": c.leader_name, "phone": c.phone,
        "account_username": c.account_username, "status": c.status,
        "demob_precheck": pre,
    }


def handover_board(db: Session) -> dict:
    contractors = db.scalars(select(Contractor).order_by(Contractor.id)).all()
    c_map = {c.id: c for c in contractors}
    users = db.scalars(select(User).order_by(User.id)).all()
    u_map = {u.id: u for u in users}

    segments = db.scalars(select(WorkSegment).order_by(WorkSegment.id)).all()
    grants_all = db.scalars(select(OccupancyGrant).order_by(OccupancyGrant.id)).all()
    events = db.scalars(
        select(ResponsibilityEvent).order_by(ResponsibilityEvent.id.desc()).limit(120)
    ).all()
    demobs = db.scalars(select(Demobilization).order_by(Demobilization.id)).all()
    finals = db.scalars(select(FinalAcceptance)).all()

    seg_out = []
    for seg in segments:
        lots = sorted(seg.lots, key=lambda x: x.ordinal)
        lot_ids = [l.id for l in lots]

        lot_out = [{
            "id": l.id, "code": l.code, "name": l.name, "ordinal": l.ordinal,
            "start_m": l.start_m, "end_m": l.end_m,
            "start_label": chainage_label(l.start_m),
            "end_label": chainage_label(l.end_m),
            "length_m": l.end_m - l.start_m,
            "boundary_rev": l.boundary_rev,
        } for l in lots]

        seg_grants = [g for g in grants_all
                      if g.segment_id == seg.id or
                      (g.road_id == seg.road_id and g.segment_id is None)]
        approved_iv = merge_iv([(g.start_m, g.end_m) for g in seg_grants])

        accepted = {t: accepted_union(db, seg.id, t) for t in TRADE_LABELS}
        received = {t: received_union(db, seg.id, t) for t in TRADE_LABELS}
        actual = {t: actual_union(db, seg.id, t) for t in TRADE_LABELS}
        startable = {t: startable_union(db, seg.id, t) for t in ("pave", "mark")}

        # 交接单
        hos = db.scalars(select(Handover).where(
            Handover.segment_id == seg.id
        ).order_by(Handover.id)).all()
        ho_out = []
        for h in hos:
            blockers = handover_blockers(db, h) if h.status == "submitted" else None
            ho_out.append({
                "id": h.id, "code": h.code, "lot_id": h.lot_id, "mode": h.mode,
                "start_m": h.start_m, "end_m": h.end_m,
                "start_label": chainage_label(h.start_m),
                "end_label": chainage_label(h.end_m),
                "from_trade": h.from_trade,
                "from_trade_label": TRADE_LABELS.get(h.from_trade, h.from_trade),
                "to_trade": h.to_trade,
                "to_trade_label": TRADE_LABELS.get(h.to_trade, h.to_trade),
                "from_contractor": _cname(c_map, h.from_contractor_id),
                "to_contractor": _cname(c_map, h.to_contractor_id),
                "to_contractor_id": h.to_contractor_id,
                "status": h.status, "block_reason": h.block_reason,
                "lock_version": h.lock_version,
                "submit_note": h.submit_note, "sign_note": h.sign_note,
                "submitted_at": _dt(h.submitted_at), "signed_at": _dt(h.signed_at),
                "blockers": blockers,
            })

        # 报验/检验/资料
        comps = db.scalars(select(CompletionSubmission).where(
            CompletionSubmission.segment_id == seg.id
        ).order_by(CompletionSubmission.id.desc())).all()
        comp_out = []
        for s in comps:
            comp_out.append({
                "id": s.id, "code": s.code, "lot_id": s.lot_id,
                "contractor": _cname(c_map, s.contractor_id),
                "contractor_id": s.contractor_id,
                "trade": s.trade, "trade_label": TRADE_LABELS.get(s.trade, s.trade),
                "start_m": s.start_m, "end_m": s.end_m,
                "range_label": f"{chainage_label(s.start_m)}–{chainage_label(s.end_m)}",
                "completed_at": _dt(s.completed_at),
                "disposition": s.disposition, "late_reason": s.late_reason,
                "note": s.note, "created_at": _dt(s.created_at),
                "inspections": [{
                    "id": i.id, "kind": i.kind,
                    "kind_label": dict(REQUIRED_INSPECTIONS.get(i.trade, [])).get(i.kind, i.kind),
                    "report_no": i.report_no, "result": i.result,
                    "status": i.status, "version": i.version,
                    "inspector_name": i.inspector_name,
                    "inspected_at": _dt(i.inspected_at),
                    "withdraw_reason": i.withdraw_reason,
                    "range": [i.start_m, i.end_m],
                } for i in s.inspections],
                "materials": [{"id": m.id, "name": m.name, "doc_no": m.doc_no}
                              for m in s.materials],
            })

        # 独立检验（可能后补，无 submission）
        extra_insp = db.scalars(select(Inspection).where(
            Inspection.segment_id == seg.id, Inspection.submission_id.is_(None)
        )).all()
        extra_insp_out = [{
            "id": i.id, "kind": i.kind,
            "kind_label": dict(REQUIRED_INSPECTIONS.get(i.trade, [])).get(i.kind, i.kind),
            "trade": i.trade, "trade_label": TRADE_LABELS.get(i.trade, i.trade),
            "report_no": i.report_no, "result": i.result, "status": i.status,
            "version": i.version, "inspector_name": i.inspector_name,
            "inspected_at": _dt(i.inspected_at), "withdraw_reason": i.withdraw_reason,
            "range": [i.start_m, i.end_m], "lot_id": i.lot_id,
        } for i in extra_insp]

        # 缺陷 + 影响 + 处置单
        defects = db.scalars(select(Defect).where(
            Defect.segment_id == seg.id
        ).order_by(Defect.id.desc())).all()
        d_out = []
        for d in defects:
            cases = db.scalars(select(WorkCase).where(WorkCase.defect_id == d.id)).all()
            d_out.append({
                "id": d.id, "code": d.code, "title": d.title,
                "description": d.description, "severity": d.severity,
                "source": d.source, "status": d.status, "trade": d.trade,
                "range": [d.start_m, d.end_m],
                "range_label": f"{chainage_label(d.start_m)}–{chainage_label(d.end_m)}",
                "responsible_contractor": _cname(c_map, d.responsible_contractor_id),
                "raised_at": _dt(d.raised_at), "close_note": d.close_note,
                "closed_at": _dt(d.closed_at),
                "impacts": [{
                    "id": im.id, "trade": im.trade,
                    "trade_label": TRADE_LABELS.get(im.trade, im.trade),
                    "range": [im.start_m, im.end_m],
                    "actual_work_exists": im.actual_work_exists,
                    "reason": im.reason,
                } for im in d.impacts],
                "work_cases": [{
                    "id": w.id, "code": w.code, "trade": w.trade,
                    "range": [w.start_m, w.end_m], "status": w.status,
                    "decision_note": w.decision_note,
                    "decided_at": _dt(w.decided_at),
                } for w in cases],
            })

        # 接口
        ips = db.scalars(select(InterfacePoint).where(
            InterfacePoint.segment_id == seg.id
        ).order_by(InterfacePoint.chainage_m)).all()
        ip_out = [{
            "id": ip.id, "code": ip.code, "name": ip.name,
            "chainage_m": ip.chainage_m,
            "chainage_label": chainage_label(ip.chainage_m),
            "kind": ip.kind, "status": ip.status,
            "influence_m": ip.influence_m,
            "lot_left_id": ip.lot_left_id, "lot_right_id": ip.lot_right_id,
            "conclusions": [{
                "id": c.id, "side": c.side, "result": c.result, "note": c.note,
                "party_name": c.party_name, "inspector_name": c.inspector_name,
                "contractor": _cname(c_map, c.contractor_id),
                "created_at": _dt(c.created_at),
            } for c in ip.conclusions],
        } for ip in ips]

        # 实际作业
        works = db.scalars(select(ActualWork).where(
            ActualWork.segment_id == seg.id
        ).order_by(ActualWork.worked_at)).all()
        work_out = [{
            "id": w.id, "trade": w.trade,
            "trade_label": TRADE_LABELS.get(w.trade, w.trade),
            "contractor": _cname(c_map, w.contractor_id),
            "range": [w.start_m, w.end_m],
            "range_label": f"{chainage_label(w.start_m)}–{chainage_label(w.end_m)}",
            "worked_at": _dt(w.worked_at), "note": w.note,
        } for w in works]

        # 边界更正
        corrs = db.scalars(select(BoundaryCorrection).where(
            BoundaryCorrection.segment_id == seg.id
        ).order_by(BoundaryCorrection.id.desc())).all()
        corr_out = [{
            "id": c.id, "old_boundary_m": c.old_boundary_m,
            "new_boundary_m": c.new_boundary_m,
            "old_label": chainage_label(c.old_boundary_m),
            "new_label": chainage_label(c.new_boundary_m),
            "reason": c.reason,
            "responsibility_confirmed": c.responsibility_confirmed,
            "operator_name": (u_map.get(c.operator_id).display_name
                              if c.operator_id and u_map.get(c.operator_id) else None),
            "created_at": _dt(c.created_at),
        } for c in corrs]

        fa = next((f for f in finals if f.segment_id == seg.id), None)

        # 整段 vs 分段对比（按基层各半段“全部必需检验合格时间”）
        comparison = _whole_vs_segment(db, seg, lots)

        seg_out.append({
            "id": seg.id, "code": seg.code, "name": seg.name,
            "road_id": seg.road_id, "lane_no": seg.lane_no,
            "start_m": seg.start_m, "end_m": seg.end_m,
            "start_label": chainage_label(seg.start_m),
            "end_label": chainage_label(seg.end_m),
            "length_m": seg.end_m - seg.start_m,
            "status": seg.status, "demo_tag": seg.demo_tag,
            "lots": lot_out,
            "grants": [{
                "id": g.id, "code": g.code, "approval_no": g.approval_no,
                "range": [g.start_m, g.end_m],
                "range_label": f"{chainage_label(g.start_m)}–{chainage_label(g.end_m)}",
                "grant_kind": g.grant_kind, "reason": g.reason,
                "created_at": _dt(g.created_at),
            } for g in seg_grants],
            "lanes": {
                "approved": _ranges(approved_iv),
                **{f"accepted_{t}": _ranges(accepted[t]) for t in TRADE_LABELS},
                **{f"received_{t}": _ranges(received[t]) for t in TRADE_LABELS},
                **{f"actual_{t}": _ranges(actual[t]) for t in TRADE_LABELS},
                "startable_pave": _ranges(startable["pave"]),
                "startable_mark": _ranges(startable["mark"]),
                "outgoing_base": _ranges(outgoing_union(db, seg.id, "base")),
                "outgoing_pave": _ranges(outgoing_union(db, seg.id, "pave")),
            },
            "handovers": ho_out,
            "completions": comp_out,
            "extra_inspections": extra_insp_out,
            "defects": d_out,
            "interfaces": ip_out,
            "actual_works": work_out,
            "corrections": corr_out,
            "comparison": comparison,
            "final_acceptance": None if not fa else {
                "id": fa.id, "code": fa.code, "note": fa.note,
                "reviewer_name": (u_map.get(fa.reviewer_id).display_name
                                  if fa.reviewer_id and u_map.get(fa.reviewer_id) else None),
                "created_at": _dt(fa.created_at),
            },
        })

    # 全局最终条件
    open_defect_count = len(db.scalars(select(Defect).where(Defect.status == "open")).all())
    pending_cases = len(db.scalars(select(WorkCase).where(
        WorkCase.status.in_(["pending", "stopped"]))).all())
    failed_interfaces = len(db.scalars(select(InterfacePoint).where(
        InterfacePoint.status != "passed")).all())
    main_contractors = [c for c in contractors if c.code in ("HV-BASE", "HV-PAVE", "HV-MARK")]
    demob_map = {d.contractor_id: d for d in demobs}

    contractor_out = []
    for c in contractors:
        pre = demob_precheck(db, c)
        contractor_out.append(_contractor_out(c, pre))

    final_conditions = {
        "open_defects": open_defect_count,
        "open_work_cases": pending_cases,
        "interfaces_not_passed": failed_interfaces,
        "final_acceptances": len(finals),
        "segments": len(segments),
        "demobilized_main": sum(1 for c in main_contractors if c.id in demob_map),
        "main_total": len(main_contractors),
        "all_clear": (open_defect_count == 0 and pending_cases == 0
                      and all(c.id in demob_map for c in main_contractors)
                      and len(finals) >= len([s for s in segments if s.demo_tag != "scenario"])),
    }

    return {
        "contractors": contractor_out,
        "users": [{"id": u.id, "username": u.username,
                   "display_name": u.display_name, "role": u.role} for u in users],
        "segments": seg_out,
        "events": [{
            "id": e.id, "segment_id": e.segment_id,
            "range": [e.start_m, e.end_m] if e.end_m > e.start_m else None,
            "trade": e.trade,
            "trade_label": TRADE_LABELS.get(e.trade, "分段/全局"),
            "contractor": _cname({c.id: c for c in contractors}, e.contractor_id),
            "event_kind": e.event_kind, "detail": e.detail,
            "operator_name": (u_map.get(e.operator_id).display_name
                              if e.operator_id and u_map.get(e.operator_id) else None),
            "created_at": _dt(e.created_at),
        } for e in events],
        "final_conditions": final_conditions,
        "meta": {
            "trade_labels": TRADE_LABELS,
            "required_inspections": {
                t: [{"kind": k, "label": l} for k, l in ks]
                for t, ks in REQUIRED_INSPECTIONS.items()
            },
            "required_materials": REQUIRED_MATERIALS,
        },
    }


def _cname(c_map: dict, cid: int | None) -> str | None:
    if not cid:
        return None
    c = c_map.get(cid)
    return c.name if c else str(cid)


def _whole_vs_segment(db: Session, seg: WorkSegment, lots: list[HandoverLot]) -> dict:
    """用各半段必需检验的最晚合格时间，计算整段/分段两种交接组织的差异。"""
    lot_stats = []
    for lot in lots:
        latest = None
        missing = []
        for kind, label in REQUIRED_INSPECTIONS["base"]:
            rows = db.scalars(select(Inspection).where(
                Inspection.segment_id == seg.id,
                Inspection.trade == "base",
                Inspection.kind == kind,
                Inspection.status == "valid",
                Inspection.result == "pass",
                Inspection.start_m < lot.end_m,
                Inspection.end_m > lot.start_m,
            )).all()
            times = [i.inspected_at for i in rows if i.inspected_at]
            if not times:
                missing.append(label)
            else:
                t = max(times)
                latest = t if latest is None or t > latest else latest
        lot_stats.append({
            "lot_id": lot.id, "code": lot.code,
            "name": lot.name,
            "range": [lot.start_m, lot.end_m],
            "qualified_at": _dt(latest) if latest and not missing else None,
            "missing": missing,
        })
    qualified_times = [s["qualified_at"] for s in lot_stats if s["qualified_at"]]
    return {
        "lots": lot_stats,
        "segmented_handovers": len(lots),
        "whole_handovers": 1 if lots else 0,
        # 西半最早可接收时间 / 整段必须等全部合格
        "first_ready_at": min(qualified_times) if qualified_times else None,
        "whole_ready_at": max(qualified_times) if qualified_times else None,
        "note": "分段交接可让铺面队在首个独立验收区段合格后即进场；"
                "整段交接须等所有区段合格，交接单更少但等待更长。"
                "共同接口未形成双方合格结论前不得穿越。",
    }
