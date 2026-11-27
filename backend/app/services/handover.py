"""跨承包商分段交接领域规则（feature-5）。

设计要点：
- “可接收范围”由坐标区间上的事实计算，而不是工单状态或面积比例；
- 已验收 = 该工序必需的检验种类在区间上全部有“有效+合格”结论；
- 已接收 = 下游工序存在 signed 交接单覆盖；
- 可开工 = 已接收区间减去未闭环严重缺陷/待处置或停工令阻挡，且实际作业穿越
  未合格共同接口桩号时另行拦截；
- 签收瞬间重校检验快照（撤回即永久阻断旧单），段级行锁 + 区间重叠校验
  保证同一区段同一工序接收方唯一；
- 已发生的实际作业是不可回滚事实：撤回/接口失败只生成缺陷影响与停续工处置。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..handover_models import (
    ActualWork,
    BoundaryCorrection,
    CompletionSubmission,
    Contractor,
    Defect,
    DefectImpact,
    Demobilization,
    FinalAcceptance,
    Handover,
    HandoverLot,
    Inspection,
    InterfaceConclusion,
    InterfacePoint,
    MaterialDoc,
    OccupancyGrant,
    ResponsibilityEvent,
    WorkCase,
    WorkSegment,
)
from ..models import Road, User

# ---------------------------------------------------------------- 常量

TRADE_LABELS = {"base": "基层", "pave": "铺面", "mark": "标线"}
TRADE_CHAIN = ["base", "pave", "mark"]
NEXT_TRADE = {"base": "pave", "pave": "mark", "mark": None}

# 各工序交接/验收所必需的检验种类（缺一份即不能签收）
REQUIRED_INSPECTIONS: dict[str, list[tuple[str, str]]] = {
    "base": [
        ("compaction", "基层压实度检验"),
        ("deflection", "基层弯沉/强度检验"),
    ],
    "pave": [
        ("smoothness", "铺面平整度检验"),
        ("thickness", "铺面厚度/压实检验"),
    ],
    "mark": [
        ("retro", "标线逆反射系数检验"),
        ("dimension", "标线尺寸/厚度检验"),
    ],
}

# 各工序撤场前应齐套的现场/质保资料
REQUIRED_MATERIALS: dict[str, list[str]] = {
    "base": ["基层配合比通知单", "水泥剂量记录", "压实度现场记录"],
    "pave": ["沥青混合料出厂合格证", "摊铺碾压温度记录"],
    "mark": ["涂料/玻璃珠合格证", "标线放样复核记录"],
}


# ---------------------------------------------------------------- 基础工具


def new_code(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def now_dt() -> datetime:
    return datetime.now()


def conflict(code: str, message: str, status_code: int = 409, **extra):
    detail = {"code": code, "message": message}
    detail.update(extra)
    raise HTTPException(status_code=status_code, detail=detail)


def merge_iv(ivs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not ivs:
        return []
    ordered = sorted((s, e) for s, e in ivs if e > s)
    if not ordered:
        return []
    out: list[list[int]] = [[ordered[0][0], ordered[0][1]]]
    for s, e in ordered[1:]:
        if s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(a, b) for a, b in out]


def intersect_iv(a_list: list[tuple[int, int]], b_list: list[tuple[int, int]]
                 ) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a1, a2 in merge_iv(a_list):
        for b1, b2 in merge_iv(b_list):
            s, e = max(a1, b1), min(a2, b2)
            if s < e:
                out.append((s, e))
    return merge_iv(out)


def subtract_iv(src: list[tuple[int, int]], cut: list[tuple[int, int]]
                ) -> list[tuple[int, int]]:
    """从 src 并集中减去 cut 并集。"""
    cut = merge_iv(cut)
    out: list[tuple[int, int]] = []
    for s, e in merge_iv(src):
        cursor = s
        for c1, c2 in cut:
            if c2 <= cursor:
                continue
            if c1 >= e:
                break
            if c1 > cursor:
                out.append((cursor, min(c1, e)))
            cursor = max(cursor, c2)
            if cursor >= e:
                break
        if cursor < e:
            out.append((cursor, e))
    return merge_iv(out)


def gaps_within(start: int, end: int, covered: list[tuple[int, int]]
                ) -> list[tuple[int, int]]:
    """[start,end) 内未被 covered 覆盖的条带。"""
    return subtract_iv([(start, end)], covered)


def covers(covered: list[tuple[int, int]], start: int, end: int) -> bool:
    return not gaps_within(start, end, covered)


def trade_index(trade: str) -> int:
    return TRADE_CHAIN.index(trade) if trade in TRADE_CHAIN else -1


# ---------------------------------------------------------------- 查询辅助


def get_segment(db: Session, segment_id: int) -> WorkSegment:
    seg = db.get(WorkSegment, segment_id)
    if not seg:
        raise HTTPException(status_code=404, detail="施工段不存在")
    return seg


def get_contractor(db: Session, contractor_id: int | None) -> Contractor | None:
    if contractor_id is None:
        return None
    c = db.get(Contractor, contractor_id)
    if not c:
        raise HTTPException(status_code=404, detail="承包商不存在")
    return c


def contractor_for_user(db: Session, user: User | None) -> Contractor | None:
    if user is None:
        return None
    return db.scalar(
        select(Contractor).where(Contractor.account_username == user.username)
    )


def default_contractor(db: Session, trade: str) -> Contractor:
    c = db.scalar(
        select(Contractor)
        .where(Contractor.trade == trade, Contractor.status == "active")
        .order_by(Contractor.id)
    )
    if not c:
        conflict("NO_CONTRACTOR", f"缺少{TRADE_LABELS.get(trade, trade)}承包商")
    return c  # type: ignore[return-value]


def resolve_contractor(db: Session, user: User, contractor_id: int | None,
                       trade: str) -> Contractor:
    if contractor_id:
        c = get_contractor(db, contractor_id)
        if c and c.trade != trade:
            conflict("TRADE_MISMATCH",
                     f"承包商 {c.name} 不是{TRADE_LABELS.get(trade, trade)}承包商")
        return c  # type: ignore[return-value]
    own = contractor_for_user(db, user)
    if own and own.trade == trade:
        return own
    return default_contractor(db, trade)


# ---------------------------------------------------------------- 范围计算


def _inspection_kind_union(db: Session, segment_id: int, trade: str, kind: str
                           ) -> list[tuple[int, int]]:
    rows = db.scalars(
        select(Inspection).where(
            Inspection.segment_id == segment_id,
            Inspection.trade == trade,
            Inspection.kind == kind,
            Inspection.status == "valid",
            Inspection.result == "pass",
        )
    ).all()
    return merge_iv([(i.start_m, i.end_m) for i in rows])


def accepted_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    """已验收范围：必需检验种类在每个原子条带上全部有效合格。"""
    kinds = [k for k, _ in REQUIRED_INSPECTIONS.get(trade, [])]
    if not kinds:
        return []
    kind_unions = {k: _inspection_kind_union(db, segment_id, trade, k) for k in kinds}
    endpoints = sorted({p for iv in kind_unions.values() for s, e in iv for p in (s, e)})
    accepted: list[tuple[int, int]] = []
    for a, b in zip(endpoints, endpoints[1:]):
        mid = (a + b) / 2
        ok = all(any(s <= mid < e for s, e in kind_unions[k]) for k in kinds)
        if ok:
            accepted.append((a, b))
    return merge_iv(accepted)


def signed_handover_iv(db: Session, segment_id: int, *, to_trade: str | None = None,
                       from_trade: str | None = None) -> list[Handover]:
    stmt = select(Handover).where(
        Handover.segment_id == segment_id, Handover.status == "signed"
    )
    if to_trade:
        stmt = stmt.where(Handover.to_trade == to_trade)
    if from_trade:
        stmt = stmt.where(Handover.from_trade == from_trade)
    return list(db.scalars(stmt).all())


def received_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    """已被该工序（下游接收方）接收的范围。"""
    hs = signed_handover_iv(db, segment_id, to_trade=trade)
    return merge_iv([(h.start_m, h.end_m) for h in hs])


def outgoing_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    hs = signed_handover_iv(db, segment_id, from_trade=trade)
    return merge_iv([(h.start_m, h.end_m) for h in hs])


def actual_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    rows = db.scalars(
        select(ActualWork).where(
            ActualWork.segment_id == segment_id, ActualWork.trade == trade
        )
    ).all()
    return merge_iv([(w.start_m, w.end_m) for w in rows])


def grant_union_for_road(db: Session, road_id: int | None) -> list[tuple[int, int]]:
    if road_id is None:
        return []
    rows = db.scalars(select(OccupancyGrant).where(OccupancyGrant.road_id == road_id)).all()
    return merge_iv([(g.start_m, g.end_m) for g in rows])


def continued_defect_ids(db: Session) -> set[int]:
    rows = db.scalars(
        select(WorkCase.defect_id).where(WorkCase.status == "continue")
    ).all()
    return {x for x in rows if x is not None}


def blocking_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    """阻挡该工序开工的条带：待处置/停工令 + 未被“续工”放行的严重缺陷影响。"""
    blocks: list[tuple[int, int]] = []
    cases = db.scalars(
        select(WorkCase).where(
            WorkCase.segment_id == segment_id,
            WorkCase.trade == trade,
            WorkCase.status.in_(["pending", "stopped"]),
        )
    ).all()
    blocks.extend((c.start_m, c.end_m) for c in cases)

    continued = continued_defect_ids(db)
    defects = db.scalars(
        select(Defect).where(
            Defect.segment_id == segment_id,
            Defect.status == "open",
            Defect.severity == "major",
        )
    ).all()
    for d in defects:
        if d.id in continued:
            continue
        # 上游工序不受下游才产生的缺陷影响；同工序或下游工序才被阻挡
        if trade_index(trade) < trade_index(getattr(d, "trade", "base")):
            continue
        imps = [i for i in d.impacts if i.trade == trade]
        if imps:
            blocks.extend((i.start_m, i.end_m) for i in imps)
        else:
            blocks.append((d.start_m, d.end_m))
    return merge_iv(blocks)


def startable_union(db: Session, segment_id: int, trade: str) -> list[tuple[int, int]]:
    """允许开工的范围 = 已接收 - 阻挡条带（接口穿越在记录实际作业时按点校验）。"""
    recv = received_union(db, segment_id, trade)
    return subtract_iv(recv, blocking_union(db, segment_id, trade))


def interface_crossing_block(db: Session, segment_id: int,
                             start: int, end: int) -> list[dict]:
    """实际作业区间穿越（严格跨过）未合格共同接口桩号时拦截。"""
    ips = db.scalars(
        select(InterfacePoint).where(InterfacePoint.segment_id == segment_id)
    ).all()
    out = []
    for ip in ips:
        if start < ip.chainage_m < end and ip.status != "passed":
            out.append({
                "interface_id": ip.id,
                "code": ip.code,
                "name": ip.name,
                "chainage_m": ip.chainage_m,
                "status": ip.status,
                "message": f"共同接口 {ip.code}（桩号 {ip.chainage_m}）尚未形成双方合格结论，"
                           f"不得穿越施工",
            })
    return out


# ---------------------------------------------------------------- 缺陷与影响


def apply_defect_impacts(db: Session, defect: Defect) -> list[DefectImpact]:
    """按工序依赖计算缺陷影响；命中已实际施工部分则生成待处置停续工单。"""
    seg = get_segment(db, defect.segment_id)
    impacts: list[DefectImpact] = []
    origin_idx = trade_index(getattr(defect, "trade", "base"))
    for dt in TRADE_CHAIN[origin_idx + 1:]:
        recv = received_union(db, seg.id, dt)
        pieces = intersect_iv([(defect.start_m, defect.end_m)], recv)
        actuals = actual_union(db, seg.id, dt)
        for s, e in pieces:
            hit_actual = bool(intersect_iv([(s, e)], actuals))
            imp = DefectImpact(
                defect_id=defect.id,
                segment_id=seg.id,
                lot_id=defect.lot_id,
                trade=dt,
                start_m=s,
                end_m=e,
                actual_work_exists=hit_actual,
                reason=(
                    f"{TRADE_LABELS[dt]}已接收区段与缺陷条带重叠"
                    + ("，且已有实际作业，必须给出停工/续工处置" if hit_actual else
                       "，尚未实际作业，暂停进入即可")
                ),
            )
            db.add(imp)
            db.flush()
            impacts.append(imp)
            if hit_actual:
                wc = WorkCase(
                    code=new_code("TC"),
                    defect_id=defect.id,
                    impact_id=imp.id,
                    segment_id=seg.id,
                    trade=dt,
                    start_m=s,
                    end_m=e,
                    status="pending",
                )
                db.add(wc)
    db.flush()
    return impacts


def raise_defect(db: Session, *, segment_id: int, title: str, start_m: int, end_m: int,
                 trade: str = "base", lot_id: int | None = None,
                 responsible_contractor_id: int | None = None,
                 severity: str = "major", description: str = "",
                 source: str = "manual", source_id: int | None = None,
                 user: User | None = None, commit: bool = True) -> Defect:
    d = Defect(
        code=new_code("QX"),
        segment_id=segment_id,
        lot_id=lot_id,
        responsible_contractor_id=responsible_contractor_id,
        source=source,
        source_id=source_id,
        title=title,
        description=description,
        severity=severity,
        trade=trade,
        start_m=start_m,
        end_m=end_m,
        raised_by=user.id if user else None,
    )
    db.add(d)
    db.flush()
    apply_defect_impacts(db, d)
    if commit:
        db.commit()
        db.refresh(d)
    return d


# ---------------------------------------------------------------- 检验撤回


def withdraw_inspection(db: Session, insp: Inspection, reason: str, user: User) -> dict:
    if insp.status == "withdrawn":
        conflict("ALREADY_WITHDRAWN", "该检验结论已撤回")
    insp.status = "withdrawn"
    insp.version += 1
    insp.withdraw_reason = reason or "未填写原因"
    insp.withdrawn_by = user.id
    insp.withdrawn_at = now_dt()

    # 已签收且下游已接收的区间：撤回合格依据 → 生成缺陷影响（不回滚签收/实际作业）
    defect = None
    impacts_summary: list[dict] = []
    signed_cover = outgoing_union(db, insp.segment_id, insp.trade)
    hit = intersect_iv([(insp.start_m, insp.end_m)], signed_cover)
    if hit:
        defect = raise_defect(
            db,
            segment_id=insp.segment_id,
            lot_id=insp.lot_id,
            trade=insp.trade,
            responsible_contractor_id=insp.contractor_id,
            source="inspection",
            source_id=insp.id,
            title=f"检验结论撤回：{dict(REQUIRED_INSPECTIONS.get(insp.trade, [])).get(insp.kind, insp.kind)}"
                  f"（{insp.report_no or insp.id}）",
            description=f"撤回原因：{insp.withdraw_reason}。已交接区间不回滚，按缺陷影响处置。",
            start_m=insp.start_m,
            end_m=insp.end_m,
            severity="major",
            user=user,
            commit=False,
        )
        for imp in defect.impacts:
            impacts_summary.append({
                "trade": imp.trade, "range": [imp.start_m, imp.end_m],
                "actual_work_exists": imp.actual_work_exists,
            })
    db.commit()
    return {
        "inspection_id": insp.id,
        "status": insp.status,
        "version": insp.version,
        "defect_code": defect.code if defect else None,
        "impacts": impacts_summary,
    }


# ---------------------------------------------------------------- 接口结论


def add_interface_conclusion(db: Session, ip: InterfacePoint, *, side: str,
                             result: str, user: User,
                             contractor_id: int | None = None,
                             party_name: str = "", inspector_name: str = "",
                             note: str = "") -> dict:
    if side not in ("a", "b"):
        conflict("BAD_SIDE", "接口结论方只能是 a / b")
    if result not in ("pass", "fail"):
        conflict("BAD_RESULT", "结论只能是 pass / fail")
    c = InterfaceConclusion(
        interface_id=ip.id, side=side, result=result, note=note,
        contractor_id=contractor_id, party_name=party_name,
        inspector_name=inspector_name, user_id=user.id,
    )
    db.add(c)
    db.flush()

    # 每方取最新结论（直接查表，避免同会话关系集合缓存漏算刚写入的结论）
    all_cons = db.scalars(
        select(InterfaceConclusion)
        .where(InterfaceConclusion.interface_id == ip.id)
        .order_by(InterfaceConclusion.id)
    ).all()
    latest: dict[str, InterfaceConclusion] = {}
    for con in all_cons:
        cur = latest.get(con.side)
        if cur is None or con.id > cur.id:
            latest[con.side] = con
    if "a" in latest and "b" in latest:
        ip.status = "failed" if any(x.result == "fail" for x in latest.values()) else "passed"
    else:
        ip.status = "pending"

    defect_code = None
    if ip.status == "failed":
        existing = db.scalar(
            select(Defect).where(
                Defect.source == "interface",
                Defect.source_id == ip.id,
                Defect.status == "open",
            )
        )
        if not existing:
            d = raise_defect(
                db,
                segment_id=ip.segment_id,
                lot_id=ip.lot_right_id or ip.lot_left_id,
                trade="base",
                source="interface",
                source_id=ip.id,
                title=f"共同接口 {ip.code} 检查不合格",
                description=note or f"桩号 {ip.chainage_m} 接口双方/单方结论不合格",
                start_m=max(0, ip.chainage_m - ip.influence_m),
                end_m=ip.chainage_m + ip.influence_m,
                user=user,
                commit=False,
            )
            defect_code = d.code
        else:
            defect_code = existing.code
    db.commit()
    return {"interface_id": ip.id, "status": ip.status, "defect_code": defect_code}


# ---------------------------------------------------------------- 交接单


def create_handover(db: Session, seg: WorkSegment, *, mode: str,
                    start_m: int, end_m: int, to_contractor_id: int | None,
                    lot_id: int | None, user: User,
                    submit_note: str = "") -> Handover:
    if end_m <= start_m:
        conflict("BAD_RANGE", "交接区间非法")
    from_trade = "base"
    if lot_id:
        lot = db.get(HandoverLot, lot_id)
        if not lot or lot.segment_id != seg.id:
            conflict("BAD_LOT", "交接区段不属于该施工段", status_code=404)
        start_m, end_m = lot.start_m, lot.end_m
    # 推断 from_trade：该区间最近一次接收到的工序的下一工序？
    # 规则：调用方按“上一工序 → 下一工序”发起；若铺面已接收则为 pave→mark，否则 base→pave。
    if covers(received_union(db, seg.id, "pave"), start_m, end_m):
        from_trade = "pave"
    to_trade = NEXT_TRADE[from_trade]
    if to_trade is None:
        conflict("CHAIN_END", "标线为最后一道工序，无下游交接；请使用最终验收")

    from_c = default_contractor(db, from_trade)
    to_c = resolve_contractor(db, user, to_contractor_id, to_trade)

    snap_rows = db.scalars(
        select(Inspection).where(
            Inspection.segment_id == seg.id,
            Inspection.trade == from_trade,
            Inspection.status == "valid",
            Inspection.start_m < end_m,
            Inspection.end_m > start_m,
        )
    ).all()
    snapshot = [{"id": i.id, "version": i.version, "kind": i.kind} for i in snap_rows]

    ho = Handover(
        code=new_code("JJ"),
        segment_id=seg.id,
        lot_id=lot_id,
        mode=mode,
        start_m=start_m,
        end_m=end_m,
        from_trade=from_trade,
        to_trade=to_trade,
        from_contractor_id=from_c.id,
        to_contractor_id=to_c.id,
        status="submitted",
        inspection_snapshot=json.dumps(snapshot, ensure_ascii=False),
        submit_note=submit_note,
        submitted_by=user.id,
    )
    db.add(ho)
    db.flush()
    db.add(ResponsibilityEvent(
        segment_id=seg.id, lot_id=lot_id, start_m=start_m, end_m=end_m,
        trade=from_trade, contractor_id=from_c.id, event_kind="handover_submit",
        detail=f"{TRADE_LABELS[from_trade]}承包商提交交接单 {ho.code}，"
               f"等待{TRADE_LABELS[to_trade]}接收方签收",
        handover_id=ho.id, operator_id=user.id,
    ))
    db.commit()
    db.refresh(ho)
    return ho


def handover_blockers(db: Session, ho: Handover) -> dict:
    """签收前硬规则体检；can_sign 为最终结论。"""
    withdrawn: list[dict] = []
    try:
        snap = json.loads(ho.inspection_snapshot or "[]")
    except json.JSONDecodeError:
        snap = []
    for s in snap:
        insp = db.get(Inspection, s.get("id"))
        if (not insp or insp.status != "valid"
                or insp.version != s.get("version")):
            withdrawn.append({
                "inspection_id": s.get("id"),
                "snapshot_version": s.get("version"),
                "current_status": insp.status if insp else "missing",
                "current_version": insp.version if insp else None,
                "report_no": insp.report_no if insp else "",
                "kind": s.get("kind"),
                "message": "交接单引用的检验结论已撤回或已变更，旧签收被阻止；"
                           "请按最新检验结论重新发起交接",
            })

    missing_inspections: list[dict] = []
    for kind, label in REQUIRED_INSPECTIONS.get(ho.from_trade, []):
        ku = _inspection_kind_union(db, ho.segment_id, ho.from_trade, kind)
        gaps = gaps_within(ho.start_m, ho.end_m, ku)
        if gaps:
            missing_inspections.append({
                "kind": kind, "label": label,
                "gaps": [[s, e] for s, e in gaps],
                "message": f"缺少覆盖 {gaps[0][0]}–{gaps[-1][1]} 区间的{label}",
            })

    overlaps: list[dict] = []
    for other in signed_handover_iv(db, ho.segment_id, to_trade=ho.to_trade):
        if other.id == ho.id:
            continue
        if other.start_m < ho.end_m and ho.start_m < other.end_m:
            tc = db.get(Contractor, other.to_contractor_id)
            overlaps.append({
                "handover_id": other.id, "code": other.code,
                "range": [other.start_m, other.end_m],
                "to_contractor": tc.name if tc else str(other.to_contractor_id),
                "message": f"同一区段已由 {tc.name if tc else '其他接收方'} 凭 "
                           f"{other.code} 签收，每段每工序接收责任唯一",
            })

    # 共同接口：区间内部接口必查；端点接口仅在另一侧也已验收（第二半接收）时必查
    interfaces: list[dict] = []
    ips = db.scalars(
        select(InterfacePoint).where(InterfacePoint.segment_id == ho.segment_id)
    ).all()
    accepted_from = accepted_union(db, ho.segment_id, ho.from_trade)
    for ip in ips:
        j = ip.chainage_m
        if not (ho.start_m <= j <= ho.end_m):
            continue
        internal = ho.start_m < j < ho.end_m
        left_lot = db.get(HandoverLot, ip.lot_left_id) if ip.lot_left_id else None
        right_lot = db.get(HandoverLot, ip.lot_right_id) if ip.lot_right_id else None
        both_accepted = False
        if left_lot and right_lot:
            both_accepted = covers(accepted_from, left_lot.start_m, left_lot.end_m) and \
                covers(accepted_from, right_lot.start_m, right_lot.end_m)
        required = internal or both_accepted
        if required and ip.status != "passed":
            latest_sides = {c.side for c in ip.conclusions}
            missing_sides = [s for s in ("a", "b") if s not in latest_sides]
            interfaces.append({
                "interface_id": ip.id, "code": ip.code,
                "chainage_m": j, "status": ip.status,
                "missing_sides": missing_sides,
                "message": (
                    f"共同接口 {ip.code} 检查结论为"
                    + ("不合格" if ip.status == "failed" else "不完整")
                    + ("，须双方结论合格" if missing_sides else "，须整改复检合格")
                ),
            })

    defects: list[dict] = []
    continued = continued_defect_ids(db)
    for d in db.scalars(select(Defect).where(
        Defect.segment_id == ho.segment_id, Defect.status == "open"
    )).all():
        if d.id in continued:
            continue
        if not (d.start_m < ho.end_m and ho.start_m < d.end_m):
            continue
        if trade_index(ho.to_trade) <= trade_index(getattr(d, "trade", "base")) and \
                ho.to_trade != getattr(d, "trade", "base"):
            continue
        defects.append({
            "defect_id": d.id, "code": d.code, "title": d.title,
            "severity": d.severity, "range": [d.start_m, d.end_m],
            "message": f"未闭缺陷 {d.code}（{d.title}）阻挡该范围交接",
        })

    can_sign = (
        ho.status == "submitted"
        and not withdrawn and not missing_inspections
        and not overlaps and not interfaces and not defects
    )
    return {
        "can_sign": can_sign,
        "withdrawn": withdrawn,
        "missing_inspections": missing_inspections,
        "overlaps": overlaps,
        "interfaces": interfaces,
        "defects": defects,
    }


def sign_handover(db: Session, ho_id: int, user: User, sign_note: str = "") -> Handover:
    """签收。段级行锁串行化同一施工段的并发签收，杜绝两人同接同一区段。"""
    ho = db.get(Handover, ho_id)
    if not ho:
        raise HTTPException(status_code=404, detail="交接单不存在")
    # 锁定施工段行，直到本事务提交；并发签收在此排队
    db.execute(
        select(WorkSegment.id).where(WorkSegment.id == ho.segment_id).with_for_update()
    )
    db.expire(ho)
    ho = db.get(Handover, ho_id)  # 锁后重读

    if ho.status == "signed":
        conflict("ALREADY_SIGNED", "该交接单已签收，不能重复签收")
    if ho.status == "cancelled":
        conflict("HANDOVER_CANCELLED", "该交接单已因分段边界更正作废，请按新区间重新发起")
    if ho.status == "blocked":
        conflict("INSPECTION_WITHDRAWN",
                 ho.block_reason or "该交接单因检验结论撤回已被永久阻断，请重新发起交接")

    blockers = handover_blockers(db, ho)
    if blockers["withdrawn"]:
        ho.status = "blocked"
        ho.block_reason = "快照中的检验结论已撤回/变更，旧签收被阻止"
        db.commit()
        conflict("INSPECTION_WITHDRAWN",
                 "检验结论已撤回，旧签收被阻止；请按最新检验重新发起交接",
                 blockers=blockers)
    if blockers["overlaps"]:
        conflict("ALREADY_RECEIVED",
                 "同一区段已被其他下游接收方签收，每段每工序责任唯一",
                 blockers=blockers)
    if not blockers["can_sign"]:
        conflict("HANDOVER_NOT_READY",
                 "接收方核对未通过：存在缺检验/接口未结论/未闭缺陷等阻塞项",
                 blockers=blockers)

    ho.status = "signed"
    ho.sign_note = sign_note
    ho.signed_by = user.id
    ho.signed_at = now_dt()
    ho.lock_version += 1
    db.add(ResponsibilityEvent(
        segment_id=ho.segment_id, lot_id=ho.lot_id,
        start_m=ho.start_m, end_m=ho.end_m,
        trade=ho.to_trade, contractor_id=ho.to_contractor_id,
        event_kind="handover",
        detail=f"{TRADE_LABELS[ho.from_trade]}→{TRADE_LABELS[ho.to_trade]} 交接单 "
               f"{ho.code} 双方核对完成并签收；{TRADE_LABELS[ho.to_trade]}承包商"
               f"取得该范围作业面与接收保管责任",
        handover_id=ho.id, operator_id=user.id,
    ))
    db.commit()
    db.refresh(ho)
    return ho


# ---------------------------------------------------------------- 实际作业


def record_actual_work(db: Session, seg: WorkSegment, *, trade: str | None,
                       contractor_id: int | None, start_m: int, end_m: int,
                       worked_at: datetime | None, note: str,
                       user: User) -> ActualWork:
    if end_m <= start_m:
        conflict("BAD_RANGE", "实际作业区间非法")
    road = db.get(Road, seg.road_id) if seg.road_id else None
    road_len = road.length_m if road else 10_000_000
    if start_m < 0 or end_m > road_len:
        conflict("BAD_RANGE", f"实际作业区间超出道路范围 0–{road_len}m")
    t = trade or "pave"
    c = resolve_contractor(db, user, contractor_id, t)

    # 门禁 1：批准的占道范围（同一项目不自动授权进入跨界范围，须先批新增范围）
    approved = grant_union_for_road(db, seg.road_id)
    occ_gaps = gaps_within(start_m, end_m, approved) if approved else [(start_m, end_m)]
    if occ_gaps:
        conflict(
            "OUTSIDE_OCCUPANCY",
            "实际作业范围超出已批准占道范围；跨界施工须先取得新增范围批准，"
            "不因属于同一项目就自动有权进入",
            approved_ranges=[[s, e] for s, e in approved],
            outside=[[s, e] for s, e in occ_gaps],
        )

    # 门禁 2：作业面可接收/可开工范围
    startable = startable_union(db, seg.id, t)
    face_gaps = gaps_within(start_m, end_m, startable)
    crossings = interface_crossing_block(db, seg.id, start_m, end_m)
    if face_gaps or crossings:
        reasons = []
        recv = received_union(db, seg.id, t)
        not_recv = gaps_within(start_m, end_m, recv)
        if not_recv:
            reasons.append({
                "code": "NOT_RECEIVED",
                "ranges": [[s, e] for s, e in not_recv],
                "message": "这些区段尚未由下游签收接收，不能开工",
            })
        blocked = intersect_iv(face_gaps, blocking_union(db, seg.id, t))
        if blocked:
            reasons.append({
                "code": "DEFECT_OR_STOP",
                "ranges": [[s, e] for s, e in blocked],
                "message": "这些区段被未闭缺陷影响或处于停工/待处置状态",
            })
        conflict(
            "FACE_NOT_READY",
            "作业面不具备开工条件：只能在已接收且未被阻挡的具体区段内作业，"
            "不能以面积完成比例替代",
            startable=[[s, e] for s, e in startable],
            face_gaps=[[s, e] for s, e in face_gaps],
            reasons=reasons,
            interface_blocks=crossings,
        )

    w = ActualWork(
        segment_id=seg.id, trade=t, contractor_id=c.id,
        start_m=start_m, end_m=end_m, worked_at=worked_at or now_dt(),
        note=note, created_by=user.id,
    )
    dup = db.scalar(select(ActualWork).where(
        ActualWork.segment_id == seg.id, ActualWork.trade == t,
        ActualWork.contractor_id == c.id,
        ActualWork.start_m == start_m, ActualWork.end_m == end_m,
    ))
    if dup:
        conflict("DUPLICATE_ACTUAL_WORK", "同一实际作业范围已登记，请勿重复提交；"
                                          "实际作业事实只增不改")
    db.add(w)
    db.commit()
    db.refresh(w)
    return w


def decide_work_case(db: Session, wc: WorkCase, decision: str, note: str,
                     user: User) -> WorkCase:
    if decision not in ("stop", "continue"):
        conflict("BAD_DECISION", "处置结论只能是 stop（停工）或 continue（续工）")
    # 对外状态：stop 决策落为 stopped（与阻挡查询状态集合一致）
    wc.status = "stopped" if decision == "stop" else "continue"
    wc.decision_note = note or ("评估后附条件续工" if decision == "continue" else "立即停工待处理")
    wc.decided_by = user.id
    wc.decided_at = now_dt()
    db.commit()
    db.refresh(wc)
    return wc


# ---------------------------------------------------------------- 边界更正


def correct_boundary(db: Session, seg: WorkSegment, *, old_boundary_m: int | None,
                     new_boundary_m: int, reason: str, user: User,
                     confirm_responsibility_change: bool = False) -> BoundaryCorrection:
    lots = sorted(seg.lots, key=lambda x: x.ordinal)
    if len(lots) < 2:
        conflict("NO_BOUNDARY", "该施工段没有可更正的内部分段边界")

    left = right = None
    if old_boundary_m is not None:
        for i in range(len(lots) - 1):
            if lots[i].end_m == old_boundary_m and lots[i + 1].start_m == old_boundary_m:
                left, right = lots[i], lots[i + 1]
                break
    else:
        for i in range(len(lots) - 1):
            if lots[i].end_m == lots[i + 1].start_m:
                left, right = lots[i], lots[i + 1]
                old_boundary_m = lots[i].end_m
                break
    if left is None or right is None or old_boundary_m is None:
        conflict("BOUNDARY_NOT_FOUND", "找不到指定的相邻分段公共边界")
    if not (left.start_m < new_boundary_m < right.end_m):
        conflict("BAD_NEW_BOUNDARY",
                 f"新边界必须严格位于 {left.start_m} 与 {right.end_m} 之间，且不能产生空段")
    if new_boundary_m == old_boundary_m:
        conflict("BOUNDARY_UNCHANGED", "新边界与原边界相同，无需更正")

    strip = (min(old_boundary_m, new_boundary_m), max(old_boundary_m, new_boundary_m))
    affected_h = db.scalars(select(Handover).where(
        Handover.segment_id == seg.id, Handover.status == "signed",
        Handover.start_m < strip[1], Handover.end_m > strip[0],
    )).all()
    if affected_h and not confirm_responsibility_change:
        conflict(
            "BOUNDARY_RESPONSIBILITY_CONFIRM",
            "边界条带内已有签收交接单；更正将改变分段归属并留下责任变更记录，"
            "须显式确认 confirm_responsibility_change=true",
            affected_handovers=[{"id": h.id, "code": h.code,
                                 "range": [h.start_m, h.end_m]} for h in affected_h],
            strip=list(strip),
        )

    corr = BoundaryCorrection(
        segment_id=seg.id, left_lot_id=left.id, right_lot_id=right.id,
        old_boundary_m=old_boundary_m, new_boundary_m=new_boundary_m,
        reason=reason or "现场复测更正分段边界",
        responsibility_confirmed=bool(affected_h and confirm_responsibility_change),
        operator_id=user.id,
    )
    db.add(corr)

    left.end_m = new_boundary_m
    right.start_m = new_boundary_m
    left.boundary_rev += 1
    right.boundary_rev += 1

    # 未签收的交接单快照区间已失效，作废并要求按新边界重新发起（防止旧单签收错范围）
    pending = db.scalars(select(Handover).where(
        Handover.segment_id == seg.id, Handover.status == "submitted",
        Handover.lot_id.in_([left.id, right.id]),
    )).all()
    for h in pending:
        h.status = "cancelled"
        h.block_reason = f"分段边界由 {old_boundary_m} 更正为 {new_boundary_m}，原交接范围失效"

    if affected_h and confirm_responsibility_change:
        db.add(ResponsibilityEvent(
            segment_id=seg.id, start_m=strip[0], end_m=strip[1],
            trade="segment", contractor_id=None, event_kind="correction",
            detail=f"分段边界 {old_boundary_m}→{new_boundary_m}：{reason}；"
                   f"跨边界条带责任随更正重新明确，原签收单作为历史保留",
            operator_id=user.id,
        ))
    db.commit()
    db.refresh(corr)
    return corr


# ---------------------------------------------------------------- 完工提交（含迟到记录）


def create_completion(db: Session, seg: WorkSegment, *, contractor_id: int | None,
                      trade_hint: str | None = None,
                      lot_id: int | None, start_m: int | None, end_m: int | None,
                      completed_at: datetime | None, note: str,
                      inspections: list[dict], materials: list[dict],
                      defects: list[dict], user: User) -> CompletionSubmission:
    lot = db.get(HandoverLot, lot_id) if lot_id else None
    if lot:
        s, e = lot.start_m, lot.end_m
    elif start_m is not None and end_m is not None:
        s, e = start_m, end_m
    else:
        # 未指定区段/坐标时，按整个施工段报验
        s, e = seg.start_m, seg.end_m
    if e <= s:
        conflict("BAD_RANGE", "完成范围区间非法")

    # 承包商/工序：优先显式承包商，其次按当前用户所属承包商，最后按显式工序/默认基层
    any_c = None
    if contractor_id:
        any_c = get_contractor(db, contractor_id)
        trade = any_c.trade  # type: ignore[union-attr]
    else:
        own = contractor_for_user(db, user)
        if own:
            any_c, trade = own, own.trade
        elif trade_hint in TRADE_CHAIN:
            trade = trade_hint
            any_c = default_contractor(db, trade)
        else:
            trade = "base"
            any_c = default_contractor(db, trade)
    c: Contractor = any_c  # type: ignore[assignment]

    # 迟到判定：该工序范围已经 signed 交接出去（或承包商已撤场）后又来完工记录
    outgoing = outgoing_union(db, seg.id, trade)
    already = covers(outgoing, s, e)
    late = already or c.status == "demobilized"

    sub = CompletionSubmission(
        code=new_code("WG"),
        segment_id=seg.id, lot_id=lot.id if lot else None,
        contractor_id=c.id, trade=trade, start_m=s, end_m=e,
        completed_at=completed_at or now_dt(), note=note,
        disposition="late" if late else "applied",
        late_reason=("该范围责任已交接/承包商已撤场，迟到完工记录仅留痕，"
                     "不改变责任与已验收范围" if late else ""),
        created_by=user.id,
    )
    db.add(sub)
    db.flush()

    for spec in inspections:
        insp = Inspection(
            submission_id=sub.id, segment_id=seg.id,
            lot_id=lot.id if lot else None, contractor_id=c.id, trade=trade,
            start_m=spec.get("start_m") or s, end_m=spec.get("end_m") or e,
            kind=spec["kind"], report_no=spec.get("report_no", ""),
            result=spec.get("result", "pass"),
            inspected_at=spec.get("inspected_at") or sub.completed_at,
            inspector_name=spec.get("inspector_name", ""),
            # 迟到包内检验一律 ignored，绝不能成为验收/签收依据
            status="ignored" if late else "valid",
        )
        db.add(insp)

    for m in materials:
        db.add(MaterialDoc(
            submission_id=sub.id, segment_id=seg.id, contractor_id=c.id,
            name=m["name"], doc_no=m.get("doc_no", ""),
        ))

    for dspec in defects:
        if late:
            # 迟到包中的缺陷仍可登记为线索，但不自动驱动当前责任阻挡？
            # 题目要求新缺陷只影响依赖区段；这里允许登记，来源标注 late 包。
            pass
        raise_defect(
            db,
            segment_id=seg.id,
            lot_id=lot.id if lot else None,
            trade=trade,
            responsible_contractor_id=c.id,
            title=dspec["title"],
            description=dspec.get("description", dspec.get("desc", "")),
            severity=dspec.get("severity", "major"),
            start_m=dspec.get("start_m") or s,
            end_m=dspec.get("end_m") or e,
            source="completion",
            user=user,
            commit=False,
        )

    db.commit()
    db.refresh(sub)
    return sub


def add_inspection(db: Session, seg: WorkSegment, *, trade: str, lot_id: int | None,
                   kind: str, result: str, report_no: str,
                   inspector_name: str, inspected_at: datetime | None,
                   start_m: int | None, end_m: int | None,
                   user: User) -> Inspection:
    lot = db.get(HandoverLot, lot_id) if lot_id else None
    s = start_m if start_m is not None else (lot.start_m if lot else seg.start_m)
    e = end_m if end_m is not None else (lot.end_m if lot else seg.end_m)
    if trade not in TRADE_CHAIN:
        conflict("BAD_TRADE", "工序只能是 base/pave/mark")
    insp = Inspection(
        segment_id=seg.id, lot_id=lot_id, trade=trade,
        contractor_id=contractor_for_user(db, user).id if contractor_for_user(db, user) else None,
        start_m=s, end_m=e, kind=kind, result=result, report_no=report_no,
        inspector_name=inspector_name, inspected_at=inspected_at or now_dt(),
        status="valid",
    )
    db.add(insp)
    db.commit()
    db.refresh(insp)
    return insp


# ---------------------------------------------------------------- 撤场条件


def demob_precheck(db: Session, c: Contractor) -> dict:
    blockers: list[dict] = []

    open_defects = db.scalars(select(Defect).where(
        Defect.responsible_contractor_id == c.id, Defect.status == "open"
    )).all()
    if open_defects:
        blockers.append({
            "code": "OPEN_DEFECTS",
            "message": f"有 {len(open_defects)} 项归属该承包商的未闭缺陷",
            "items": [{"code": d.code, "title": d.title,
                       "range": [d.start_m, d.end_m]} for d in open_defects],
        })

    pending_cases = db.scalars(select(WorkCase).where(
        WorkCase.status.in_(["pending", "stopped"])
    )).all()
    # 只卡本承包商：实际作业条带相交，或处置单缺陷明确归属该承包商
    own_actual = actual_union_by_contractor(db, c.id)
    related_cases = []
    for w in pending_cases:
        if intersect_iv([(w.start_m, w.end_m)], own_actual):
            related_cases.append(w)
        elif w.defect_id:
            d = db.get(Defect, w.defect_id)
            if d and d.responsible_contractor_id == c.id:
                related_cases.append(w)
    if related_cases:
        blockers.append({
            "code": "OPEN_WORK_CASES",
            "message": f"有 {len(related_cases)} 项停/续工处置未结论或仍处于停工状态",
            "items": [{"code": w.code, "status": w.status,
                       "range": [w.start_m, w.end_m]} for w in related_cases],
        })

    # 已提交完成范围必须全部交接给下一工序（标线为最终验收）
    comps = db.scalars(select(CompletionSubmission).where(
        CompletionSubmission.contractor_id == c.id,
        CompletionSubmission.disposition == "applied",
    )).all()
    done_iv = merge_iv([(x.start_m, x.end_m) for x in comps])
    if done_iv:
        if c.trade == "mark":
            # 逐段检查最终验收范围是否覆盖标线完成范围
            fas = db.scalars(select(FinalAcceptance)).all()
            fa_iv: list[tuple[int, int]] = []
            for f in fas:
                fseg = db.get(WorkSegment, f.segment_id)
                if fseg:
                    fa_iv.append((fseg.start_m, fseg.end_m))
            not_final: list[tuple[int, int]] = []
            for s, e in done_iv:
                not_final.extend(gaps_within(s, e, merge_iv(fa_iv)))
            if not_final:
                blockers.append({
                    "code": "FINAL_ACCEPTANCE_MISSING",
                    "message": "标线完成范围尚未取得整个施工段最终验收",
                    "items": [{"range": [s, e]} for s, e in merge_iv(not_final)],
                })
        else:
            out_iv: list[tuple[int, int]] = []
            for seg_id in {x.segment_id for x in comps}:
                out_iv.extend(outgoing_union(db, seg_id, c.trade))
            missing = subtract_iv(done_iv, merge_iv(out_iv))
            if missing:
                blockers.append({
                    "code": "PENDING_HANDOVER",
                    "message": "仍有已完成范围未交接给下游承包商，责任未转移",
                    "items": [{"range": [s, e]} for s, e in missing],
                })

    # 资料齐套
    mats = db.scalars(select(MaterialDoc).where(
        MaterialDoc.contractor_id == c.id
    )).all()
    mat_names = {m.name for m in mats}
    missing_docs = [n for n in REQUIRED_MATERIALS.get(c.trade, []) if n not in mat_names]
    if missing_docs:
        blockers.append({
            "code": "MISSING_MATERIALS",
            "message": "现场/质保资料未齐套",
            "items": [{"name": n} for n in missing_docs],
        })

    return {"can_demobilize": not blockers, "blockers": blockers}


def actual_union_by_contractor(db: Session, contractor_id: int
                               ) -> list[tuple[int, int]]:
    rows = db.scalars(select(ActualWork).where(
        ActualWork.contractor_id == contractor_id
    )).all()
    return merge_iv([(w.start_m, w.end_m) for w in rows])


def demobilize(db: Session, c: Contractor, note: str, user: User):
    pre = demob_precheck(db, c)
    if not pre["can_demobilize"]:
        conflict("DEMOB_BLOCKED", "撤场条件未满足", blockers=pre["blockers"])
    if c.status == "demobilized":
        conflict("ALREADY_DEMOBILIZED", "该承包商已完成撤场登记")
    rec = Demobilization(
        code=new_code("CM"), contractor_id=c.id,
        blockers_snapshot=json.dumps([], ensure_ascii=False),
        note=note, approved_by=user.id,
    )
    db.add(rec)
    c.status = "demobilized"
    db.add(ResponsibilityEvent(
        segment_id=None, start_m=0, end_m=0, trade=c.trade, contractor_id=c.id,
        event_kind="demobilization",
        detail=f"{c.name} 完成全部区段交接/验收、缺陷闭环与资料齐套，准予撤场",
        operator_id=user.id,
    ))
    db.commit()
    return rec


def final_accept_segment(db: Session, seg: WorkSegment, note: str, user: User):
    from ..handover_models import FinalAcceptance
    existing = db.scalar(select(FinalAcceptance).where(
        FinalAcceptance.segment_id == seg.id
    ))
    if existing:
        conflict("ALREADY_FINAL", "该施工段已有最终验收记录")
    # 条件：标线必需检验全覆盖 + pave→mark 交接覆盖全段 + 无未闭严重缺陷压段
    acc = accepted_union(db, seg.id, "mark")
    gaps = gaps_within(seg.start_m, seg.end_m, acc)
    if gaps:
        conflict("MARK_NOT_ACCEPTED", "标线检验未全覆盖，不能最终验收",
                 gaps=[[s, e] for s, e in gaps])
    recv_mark = received_union(db, seg.id, "mark")
    gaps2 = gaps_within(seg.start_m, seg.end_m, recv_mark)
    if gaps2:
        conflict("MARK_NOT_HANDED", "铺面→标线交接未覆盖全段",
                 gaps=[[s, e] for s, e in gaps2])
    open_d = db.scalars(select(Defect).where(
        Defect.segment_id == seg.id, Defect.status == "open"
    )).all()
    if open_d:
        conflict("OPEN_DEFECTS", "该段仍有未闭缺陷，不能最终验收",
                 defects=[{"code": d.code, "title": d.title} for d in open_d])
    fa = FinalAcceptance(
        code=new_code("ZS"), segment_id=seg.id, reviewer_id=user.id, note=note,
    )
    db.add(fa)
    seg.status = "completed"
    db.add(ResponsibilityEvent(
        segment_id=seg.id, start_m=seg.start_m, end_m=seg.end_m,
        trade="mark", contractor_id=None, event_kind="final_accept",
        detail=f"施工段 {seg.code} 通过最终验收，质量与交接责任记录统一封存",
        operator_id=user.id,
    ))
    db.commit()
    return fa
