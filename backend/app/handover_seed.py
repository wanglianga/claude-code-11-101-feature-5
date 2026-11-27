"""跨承包商分段交接演示种子（feature-5）。

题眼算例：基层段 K1+000–K2+000（1000–2000），
西半 1000–1500 于今日 10:00 检验合格并已分段签收、铺面已实际作业；
东半 1500–2000 于 14:00 检验合格，交接单待签收，
共同接口 K1+500 仅有基层一方结论 —— 打开页面即可走“补双方接口结论→签收东半”。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from .handover_models import (
    ActualWork,
    CompletionSubmission,
    Contractor,
    Handover,
    HandoverLot,
    Inspection,
    InterfaceConclusion,
    InterfacePoint,
    MaterialDoc,
    OccupancyGrant,
    ResponsibilityEvent,
    WorkSegment,
)
from .models import User
from .security import hash_password

PASSWORD = "test1234"


def _today(hour: int, minute: int = 0) -> datetime:
    n = datetime.now()
    return n.replace(hour=hour, minute=minute, second=0, microsecond=0)


def seed_handover(db, road) -> None:
    exists = db.scalar(select(Contractor).where(Contractor.code == "HV-BASE"))
    if exists:
        return

    # ---------------- 承包商与账号
    specs = [
        ("HV-BASE", "云岭基层工程有限公司", "base", "赵培基", "13900001001", "hbase",
         "基层承包商·赵培基"),
        ("HV-PAVE", "黑亮铺装工程有限公司", "pave", "陆青", "13900001002", "hpave",
         "铺面承包商·陆青"),
        ("HV-PAVE2", "宏途第二摊铺项目部", "pave", "唐捷", "13900001003", "hpave2",
         "第二铺面单位·唐捷"),
        ("HV-MARK", "顺标交通标线工程有限公司", "mark", "白画", "13900001004", "hmark",
         "标线承包商·白画"),
    ]
    c_map: dict[str, Contractor] = {}
    for code, name, trade, leader, phone, username, display in specs:
        c = Contractor(code=code, name=name, trade=trade, leader_name=leader,
                       phone=phone, account_username=username)
        db.add(c)
        c_map[code] = c
        db.add(User(
            username=username, password_hash=hash_password(PASSWORD),
            display_name=display, role="contractor", team_id=None,
        ))
    db.flush()

    dispatcher = db.scalar(select(User).where(User.username == "dispatcher"))

    # ================================================================
    # 主演示段：K1+000–K2+000，西半已接收并已铺面，东半待签收
    # ================================================================
    seg = WorkSegment(
        code="JD-2026-05",
        name="K1+000–K2+000 基层—铺面—标线跨承包商流水段",
        road_id=road.id if road else None, lane_no=1,
        start_m=1000, end_m=2000, demo_tag="main",
    )
    db.add(seg)
    db.flush()
    west = HandoverLot(segment_id=seg.id, code="JD-05-W", name="西半段 K1+000–K1+500",
                       ordinal=1, start_m=1000, end_m=1500)
    east = HandoverLot(segment_id=seg.id, code="JD-05-E", name="东半段 K1+500–K2+000",
                       ordinal=2, start_m=1500, end_m=2000)
    db.add_all([west, east])
    db.flush()

    db.add(OccupancyGrant(
        code="ZD-HV-05", road_id=road.id if road else None, segment_id=seg.id,
        approval_no="云岭高养占准〔2026〕第05号",
        start_m=900, end_m=2100, lane_no=1, grant_kind="initial",
        reason="基层/铺面/标线流水作业初始批准占道范围（含两侧作业带）",
        granted_by=dispatcher.id if dispatcher else None,
    ))

    for t, ccode in [("base", "HV-BASE"), ("pave", "HV-PAVE"), ("mark", "HV-MARK")]:
        db.add(ResponsibilityEvent(
            segment_id=seg.id, start_m=1000, end_m=2000, trade=t,
            contractor_id=c_map[ccode].id, event_kind="assign",
            detail=f"开工前指派 {c_map[ccode].name} 承担本施工段{t}工序",
            operator_id=dispatcher.id if dispatcher else None,
        ))

    # ---------------- 西半：10:00 检验合格 + 资料
    west_sub = CompletionSubmission(
        code="WG-W-1000", segment_id=seg.id, lot_id=west.id,
        contractor_id=c_map["HV-BASE"].id, trade="base",
        start_m=1000, end_m=1500, completed_at=_today(9, 50),
        note="西半基层碾压完成，检验资料独立成卷，支持分段验收",
        disposition="applied",
    )
    db.add(west_sub)
    db.flush()
    for kind, report, at in [
        ("compaction", "JC-YJ-1001", _today(10, 0)),
        ("deflection", "WC-1001", _today(9, 55)),
    ]:
        db.add(Inspection(
            submission_id=west_sub.id, segment_id=seg.id, lot_id=west.id,
            contractor_id=c_map["HV-BASE"].id, trade="base",
            start_m=1000, end_m=1500, kind=kind, report_no=report,
            result="pass", inspected_at=at, inspector_name="监理·秦检",
            status="valid",
        ))
    for name, no in [
        ("基层配合比通知单", "PH-2026-05"),
        ("水泥剂量记录", "JL-1001"),
        ("压实度现场记录", "YS-1001"),
    ]:
        db.add(MaterialDoc(submission_id=west_sub.id, segment_id=seg.id,
                           contractor_id=c_map["HV-BASE"].id, name=name, doc_no=no))

    # ---------------- 东半：14:00 检验合格
    east_sub = CompletionSubmission(
        code="WG-E-1500", segment_id=seg.id, lot_id=east.id,
        contractor_id=c_map["HV-BASE"].id, trade="base",
        start_m=1500, end_m=2000, completed_at=_today(13, 50),
        note="东半基层碾压完成，独立检验资料支持东半单独验收",
        disposition="applied",
    )
    db.add(east_sub)
    db.flush()
    for kind, report, at in [
        ("compaction", "JC-YJ-1401", _today(14, 0)),
        ("deflection", "WC-1401", _today(13, 55)),
    ]:
        db.add(Inspection(
            submission_id=east_sub.id, segment_id=seg.id, lot_id=east.id,
            contractor_id=c_map["HV-BASE"].id, trade="base",
            start_m=1500, end_m=2000, kind=kind, report_no=report,
            result="pass", inspected_at=at, inspector_name="监理·秦检",
            status="valid",
        ))
    for name, no in [
        ("基层配合比通知单", "PH-2026-05"),
        ("水泥剂量记录", "JL-1401"),
        ("压实度现场记录", "YS-1401"),
    ]:
        db.add(MaterialDoc(submission_id=east_sub.id, segment_id=seg.id,
                           contractor_id=c_map["HV-BASE"].id, name=name, doc_no=no))

    # ---------------- 西半交接单：历史已签收（10:20），直接置 signed
    west_ho = Handover(
        code="JJ-W-1020", segment_id=seg.id, lot_id=west.id, mode="segmented",
        start_m=1000, end_m=1500, from_trade="base", to_trade="pave",
        from_contractor_id=c_map["HV-BASE"].id,
        to_contractor_id=c_map["HV-PAVE"].id,
        status="signed", lock_version=1,
        inspection_snapshot="[]",
        submit_note="西半检验合格，申请分段交接",
        sign_note="铺面队核对压实/弯沉资料与外观，10:20 签收，西半可先开工",
        submitted_by=dispatcher.id if dispatcher else None,
        signed_by=dispatcher.id if dispatcher else None,
        submitted_at=_today(10, 5), signed_at=_today(10, 20),
    )
    db.add(west_ho)
    db.flush()
    db.add(ResponsibilityEvent(
        segment_id=seg.id, lot_id=west.id, start_m=1000, end_m=1500,
        trade="pave", contractor_id=c_map["HV-PAVE"].id, event_kind="handover",
        detail="分段交接：西半 1000–1500 于 10:20 由基层移交铺面并签收，"
               "铺面可提前开工；共同接口 K1+500 未合格前不得穿越",
        handover_id=west_ho.id, operator_id=dispatcher.id if dispatcher else None,
    ))

    # ---------------- 西半已实际铺面 1020–1420（事实，不可改回未施工）
    db.add(ActualWork(
        segment_id=seg.id, trade="pave", contractor_id=c_map["HV-PAVE"].id,
        start_m=1020, end_m=1420, worked_at=_today(11, 30),
        note="西半试验段摊铺碾压", created_by=dispatcher.id if dispatcher else None,
    ))

    # ---------------- 共同接口 K1+500：仅基层一方合格结论
    j = InterfacePoint(
        code="JK-1500", segment_id=seg.id,
        name="东西半幅施工接缝（共同接口 K1+500）",
        chainage_m=1500, kind="lot_joint",
        lot_left_id=west.id, lot_right_id=east.id, influence_m=25,
        status="pending",
    )
    db.add(j)
    db.flush()
    db.add(InterfaceConclusion(
        interface_id=j.id, side="a", contractor_id=c_map["HV-BASE"].id,
        party_name=c_map["HV-BASE"].name, inspector_name="赵培基",
        result="pass", note="接缝凿毛、清理与接茬压实符合要求，基层方结论合格",
        user_id=dispatcher.id if dispatcher else None,
    ))

    # ---------------- 东半交接单：14:10 发起，待接收方签收
    east_ho = Handover(
        code="JJ-E-1410", segment_id=seg.id, lot_id=east.id, mode="segmented",
        start_m=1500, end_m=2000, from_trade="base", to_trade="pave",
        from_contractor_id=c_map["HV-BASE"].id,
        to_contractor_id=c_map["HV-PAVE"].id,
        status="submitted", lock_version=0,
        inspection_snapshot="[]",
        submit_note="东半 14:00 检验合格，申请分段交接；共同接口请铺面方共同检查",
        submitted_by=dispatcher.id if dispatcher else None,
        submitted_at=_today(14, 10),
    )
    db.add(east_ho)

    # ================================================================
    # 整段交接对照演示段：K4+500–K5+000，15:00 一次整段签收
    # ================================================================
    seg2 = WorkSegment(
        code="JD-2026-Z",
        name="K4+500–K5+000 整段交接对照段",
        road_id=road.id if road else None, lane_no=2,
        start_m=4500, end_m=5000, demo_tag="whole",
    )
    db.add(seg2)
    db.flush()
    lotz = HandoverLot(segment_id=seg2.id, code="JD-Z-1", name="整段验收批",
                       ordinal=1, start_m=4500, end_m=5000)
    db.add(lotz)
    db.add(OccupancyGrant(
        code="ZD-HV-Z", road_id=road.id if road else None, segment_id=seg2.id,
        approval_no="云岭高养占准〔2026〕第09号",
        start_m=4400, end_m=5100, lane_no=2, grant_kind="initial",
        reason="整段交接方式对照演示",
        granted_by=dispatcher.id if dispatcher else None,
    ))
    for t, ccode in [("base", "HV-BASE"), ("pave", "HV-PAVE"), ("mark", "HV-MARK")]:
        db.add(ResponsibilityEvent(
            segment_id=seg2.id, start_m=4500, end_m=5000, trade=t,
            contractor_id=c_map[ccode].id, event_kind="assign",
            detail=f"开工前指派 {c_map[ccode].name} 承担本施工段{t}工序",
            operator_id=dispatcher.id if dispatcher else None,
        ))
    zsub = CompletionSubmission(
        code="WG-Z-4500", segment_id=seg2.id, lot_id=None,
        contractor_id=c_map["HV-BASE"].id, trade="base",
        start_m=4500, end_m=5000, completed_at=_today(14, 50),
        note="整段一次报验，资料统一", disposition="applied",
    )
    db.add(zsub)
    db.flush()
    for kind, report in [("compaction", "JC-Z-1501"), ("deflection", "WC-Z-1501")]:
        db.add(Inspection(
            submission_id=zsub.id, segment_id=seg2.id, lot_id=None,
            contractor_id=c_map["HV-BASE"].id, trade="base",
            start_m=4500, end_m=5000, kind=kind, report_no=report,
            result="pass", inspected_at=_today(15, 0),
            inspector_name="监理·秦检", status="valid",
        ))
    whole_ho = Handover(
        code="JJ-Z-1510", segment_id=seg2.id, lot_id=None, mode="whole",
        start_m=4500, end_m=5000, from_trade="base", to_trade="pave",
        from_contractor_id=c_map["HV-BASE"].id,
        to_contractor_id=c_map["HV-PAVE"].id,
        status="signed", lock_version=1, inspection_snapshot="[]",
        submit_note="整段报验", sign_note="15:10 整段一次接收，责任与验收记录统一",
        submitted_by=dispatcher.id if dispatcher else None,
        signed_by=dispatcher.id if dispatcher else None,
        submitted_at=_today(15, 5), signed_at=_today(15, 10),
    )
    db.add(whole_ho)
    db.flush()
    db.add(ResponsibilityEvent(
        segment_id=seg2.id, start_m=4500, end_m=5000, trade="pave",
        contractor_id=c_map["HV-PAVE"].id, event_kind="handover",
        detail="整段交接：15:10 一次签收 4500–5000，交接单 1 张，"
               "下游等待至全部检验合格后才开工",
        handover_id=whole_ho.id, operator_id=dispatcher.id if dispatcher else None,
    ))
    db.add(ActualWork(
        segment_id=seg2.id, trade="pave", contractor_id=c_map["HV-PAVE"].id,
        start_m=4550, end_m=4900, worked_at=_today(16, 0),
        note="整段摊铺", created_by=dispatcher.id if dispatcher else None,
    ))

    db.commit()
