"""五大验证剧本的服务层自检（供现场交接页“一键自检”调用）。

与 tests/test_handover.py、scripts/verify_api.py 覆盖同一组业务规则；
这里在隔离的 scenario 标记施工段上真实执行服务逻辑并逐步记录结果，
方便评审者打开页面即可看到每个剧本的通过/拦截结论。
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select

from ..handover_models import Contractor, OccupancyGrant, WorkSegment
from ..models import User
from . import handover as hv


class Recorder:
    def __init__(self, key: str, title: str):
        self.key = key
        self.title = title
        self.steps: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = ""):
        self.steps.append({"name": name, "ok": bool(ok), "detail": detail})

    def expect_error(self, code: str, name: str, fn):
        try:
            fn()
        except HTTPException as e:
            d = e.detail if isinstance(e.detail, dict) else {}
            got = d.get("code")
            self.check(name, got == code,
                       f"返回 {got}" + ("" if got == code else f"，期望 {code}"))
            return d
        except Exception as e:  # noqa: BLE001
            self.check(name, False, f"异常类型错误：{type(e).__name__}: {e}")
            return None
        else:
            self.check(name, False, "应当被规则拒绝，但操作成功")
            return None

    def result(self) -> dict:
        return {
            "key": self.key, "title": self.title,
            "ok": all(s["ok"] for s in self.steps),
            "steps": self.steps,
        }


def _world(db, user: User, start: int, end: int, boundaries: list[int] | None = None
           ) -> tuple[WorkSegment, dict]:
    seg = WorkSegment(code=hv.new_code("SCN"), name=f"剧本段 {start}-{end}",
                     road_id=1, lane_no=1, start_m=start, end_m=end,
                     demo_tag="scenario")
    db.add(seg)
    db.flush()
    bounds = [start, *(boundaries or []), end]
    lot_map = {}
    for i, (a, b) in enumerate(zip(bounds, bounds[1:]), 1):
        from ..handover_models import HandoverLot
        lot = HandoverLot(segment_id=seg.id, code=f"{seg.code}-L{i}",
                          name=f"区段{i}", ordinal=i, start_m=a, end_m=b)
        db.add(lot)
        db.flush()
        lot_map[i] = lot.id
    db.add(OccupancyGrant(code=hv.new_code("ZD"), road_id=1, segment_id=seg.id,
                          approval_no=f"SCN-{seg.code}", start_m=start, end_m=end,
                          grant_kind="initial", granted_by=user.id))
    for t in hv.TRADE_CHAIN:
        c = hv.default_contractor(db, t)
        from ..handover_models import ResponsibilityEvent
        db.add(ResponsibilityEvent(
            segment_id=seg.id, start_m=start, end_m=end, trade=t,
            contractor_id=c.id, event_kind="assign", operator_id=user.id))
    db.commit()
    return seg, lot_map


def _insp():
    return [
        {"kind": "compaction", "report_no": hv.new_code("YS")},
        {"kind": "deflection", "report_no": hv.new_code("WC")},
    ]


def _scn_west_east(db, user) -> dict:
    r = Recorder("west_east", "西半先接收，东半共同接口失败")
    try:
        seg, lots = _world(db, user, 3000, 3900, [3450])
        west, east = lots[1], lots[2]
        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=west, start_m=None, end_m=None,
                             completed_at=None, note="", inspections=_insp(),
                             materials=[], defects=[], user=user)
        from ..handover_models import InterfacePoint
        j = InterfacePoint(code=hv.new_code("JK"), segment_id=seg.id,
                           name="中接缝", chainage_m=3450,
                           lot_left_id=west, lot_right_id=east)
        db.add(j); db.commit()

        ho_w = hv.create_handover(db, seg, mode="segmented", start_m=3000, end_m=3450,
                                  to_contractor_id=None, lot_id=west, user=user)
        hv.sign_handover(db, ho_w.id, user)
        r.check("西半 10:00 检验合格后可先签收", ho_w.status == "signed")

        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=east, start_m=None, end_m=None,
                             completed_at=None, note="", inspections=_insp(),
                             materials=[], defects=[], user=user)

        r.expect_error("FACE_NOT_READY", "穿越未合格接口的实际铺面被拦截", lambda:
            hv.record_actual_work(db, seg, trade="pave", contractor_id=None,
                                  start_m=3400, end_m=3500, worked_at=None,
                                  note="", user=user))
        db.rollback()

        hv.add_interface_conclusion(db, j, side="a", result="pass", user=user)
        hv.add_interface_conclusion(db, j, side="b", result="fail", user=user,
                                    note="接口复检失败")
        db.refresh(j)
        r.check("双方结论出现不合格 → 接口 failed 并生成缺陷", j.status == "failed")

        ho_e = hv.create_handover(db, seg, mode="segmented", start_m=3450, end_m=3900,
                                  to_contractor_id=None, lot_id=east, user=user)
        r.expect_error("HANDOVER_NOT_READY", "东半签收被失败接口/缺陷阻挡", lambda:
            hv.sign_handover(db, ho_e.id, user))
        db.rollback()

        startable = hv.startable_union(db, seg.id, "pave")
        r.check("阻挡只吃掉接口影响条带，西半内部仍可开工",
                (3000, 3425) in startable and all(e <= 3425 for _, e in startable),
                detail=str(startable))
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def _scn_double(db, user) -> dict:
    r = Recorder("double_receive", "两个下游同时接同一区段，责任唯一")
    try:
        seg, _ = _world(db, user, 2200, 2500)
        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=None, start_m=2200, end_m=2500,
                             completed_at=None, note="", inspections=_insp(),
                             materials=[], defects=[], user=user)
        p1 = db.scalar(select(Contractor).where(Contractor.code == "HV-PAVE"))
        p2 = db.scalar(select(Contractor).where(Contractor.code == "HV-PAVE2"))
        h1 = hv.create_handover(db, seg, mode="segmented", start_m=2200, end_m=2500,
                                to_contractor_id=p1.id, lot_id=None, user=user)
        h2 = hv.create_handover(db, seg, mode="segmented", start_m=2200, end_m=2500,
                                to_contractor_id=p2.id, lot_id=None, user=user)
        hv.sign_handover(db, h1.id, user)
        r.check("第一个下游签收成功", h1.status == "signed")
        r.expect_error("ALREADY_RECEIVED", "第二个下游接收同一区段被 409 拒绝", lambda:
            hv.sign_handover(db, h2.id, user))
        db.rollback()
        signed = [x for x in hv.signed_handover_iv(db, seg.id, to_trade="pave")]
        r.check("该区段仅存在唯一 signed 接收责任", len(signed) == 1)
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def _scn_boundary(db, user) -> dict:
    r = Recorder("boundary", "分段边界更正")
    try:
        seg, lots = _world(db, user, 1200, 1800, [1500])
        left = db.get(__import__("app.handover_models", fromlist=["HandoverLot"]).HandoverLot,
                      lots[1])
        hv.correct_boundary(db, seg, old_boundary_m=1500, new_boundary_m=1520,
                            reason="复测", user=user)
        db.refresh(left)
        r.check("签收前边界可更正并留痕", left.end_m == 1520)

        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=left.id, start_m=None, end_m=None,
                             completed_at=None, note="", inspections=_insp(),
                             materials=[], defects=[], user=user)
        ho = hv.create_handover(db, seg, mode="segmented", start_m=1200, end_m=1520,
                                to_contractor_id=None, lot_id=left.id, user=user)
        hv.sign_handover(db, ho.id, user)

        r.expect_error("BOUNDARY_RESPONSIBILITY_CONFIRM",
                       "已签条带内再更正须显式确认责任变更", lambda:
            hv.correct_boundary(db, seg, old_boundary_m=1520, new_boundary_m=1490,
                                reason="再更正", user=user))
        db.rollback()
        corr = hv.correct_boundary(db, seg, old_boundary_m=1520, new_boundary_m=1490,
                                   reason="设计澄清", user=user,
                                   confirm_responsibility_change=True)
        r.check("确认后更正成功并写入责任变更", corr.responsibility_confirmed is True)
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def _scn_missing(db, user) -> dict:
    r = Recorder("missing_inspection", "缺一份检验不能签收")
    try:
        seg, _ = _world(db, user, 800, 1100)
        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=None, start_m=800, end_m=1100,
                             completed_at=None, note="",
                             inspections=[{"kind": "compaction", "report_no": "X1"}],
                             materials=[], defects=[], user=user)
        ho = hv.create_handover(db, seg, mode="whole", start_m=800, end_m=1100,
                                to_contractor_id=None, lot_id=None, user=user)
        d = r.expect_error("HANDOVER_NOT_READY", "缺弯沉检验时签收被阻止", lambda:
            hv.sign_handover(db, ho.id, user))
        db.rollback()
        kinds = [x["kind"] for x in (d or {}).get("blockers", {}).get("missing_inspections", [])]
        r.check("阻塞项明确指出缺少 deflection", "deflection" in kinds, detail=str(kinds))

        hv.add_inspection(db, seg, trade="base", lot_id=None, kind="deflection",
                          result="pass", report_no="WC-NEW", inspector_name="监理",
                          inspected_at=None, start_m=800, end_m=1100, user=user)
        hv.sign_handover(db, ho.id, user)
        r.check("补齐检验后同一交接单可签收", ho.status == "signed")
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def _scn_late(db, user) -> dict:
    r = Recorder("late_record", "旧承包商迟到完工记录")
    try:
        seg, _ = _world(db, user, 1400, 1700)
        hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                             lot_id=None, start_m=1400, end_m=1700,
                             completed_at=None, note="", inspections=_insp(),
                             materials=[], defects=[], user=user)
        ho = hv.create_handover(db, seg, mode="whole", start_m=1400, end_m=1700,
                                to_contractor_id=None, lot_id=None, user=user)
        hv.sign_handover(db, ho.id, user)
        late = hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                                    lot_id=None, start_m=1400, end_m=1700,
                                    completed_at=None, note="迟到", inspections=_insp(),
                                    materials=[], defects=[], user=user)
        r.check("责任交接后又到的完工包标记为 late", late.disposition == "late")
        r.check("迟到包内检验一律 ignored",
                all(i.status == "ignored" for i in late.inspections))
        r.check("已接收范围不被迟到记录改变",
                hv.received_union(db, seg.id, "pave") == [(1400, 1700)])
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def _scn_withdraw(db, user) -> dict:
    r = Recorder("withdraw_impact", "签署期撤回阻止旧签收；已铺面后撤回生成停续工处置")
    try:
        seg, _ = _world(db, user, 5200, 5600)
        sub = hv.create_completion(db, seg, contractor_id=None, trade_hint="base",
                                   lot_id=None, start_m=5200, end_m=5600,
                                   completed_at=None, note="", inspections=_insp(),
                                   materials=[], defects=[], user=user)
        insp0 = sub.inspections[0]
        ho_old = hv.create_handover(db, seg, mode="whole", start_m=5200, end_m=5600,
                                    to_contractor_id=None, lot_id=None, user=user)
        hv.withdraw_inspection(db, insp0, "报告存疑", user)
        r.expect_error("INSPECTION_WITHDRAWN", "签署期间撤回 → 旧签收被阻止", lambda:
            hv.sign_handover(db, ho_old.id, user))
        db.rollback()

        hv.add_inspection(db, seg, trade="base", lot_id=None, kind=insp0.kind,
                          result="pass", report_no="R-NEW", inspector_name="监理",
                          inspected_at=None, start_m=5200, end_m=5600, user=user)
        ho2 = hv.create_handover(db, seg, mode="whole", start_m=5200, end_m=5600,
                                 to_contractor_id=None, lot_id=None, user=user)
        hv.sign_handover(db, ho2.id, user)
        hv.record_actual_work(db, seg, trade="pave", contractor_id=None,
                              start_m=5220, end_m=5580, worked_at=None,
                              note="已实际铺面", user=user)

        insp1 = next(i for i in sub.inspections if i.id != insp0.id)
        info = hv.withdraw_inspection(db, insp1, "数据异常", user)
        r.check("已铺面部分撤回 → 生成缺陷影响", bool(info["defect_code"]))
        r.check("影响中标注 actual_work_exists",
                any(x["actual_work_exists"] for x in info["impacts"]))

        from ..handover_models import WorkCase
        wc = db.scalar(select(WorkCase).where(WorkCase.segment_id == seg.id))
        r.check("生成待处置停/续工工单", wc is not None and wc.status == "pending")
        hv.decide_work_case(db, wc, "stop", "停工复检", user)
        r.check("可下达停工处置", wc.status == "stopped")
        r.expect_error("FACE_NOT_READY", "停工期间新实际作业被拦截", lambda:
            hv.record_actual_work(db, seg, trade="pave", contractor_id=None,
                                  start_m=5230, end_m=5260, worked_at=None,
                                  note="", user=user))
        db.rollback()
        works = hv.actual_union(db, seg.id, "pave")
        r.check("实际铺面事实仍在，不能改回未施工", works == [(5220, 5580)])
    except Exception as e:  # noqa: BLE001
        r.check("剧本执行异常", False, f"{type(e).__name__}: {e}")
    return r.result()


def run_all_scenarios(db) -> dict:
    user = db.scalar(select(User).where(User.username == "dispatcher"))
    if user is None:
        user = db.scalar(select(User).limit(1))
    results = [
        _scn_west_east(db, user),
        _scn_double(db, user),
        _scn_boundary(db, user),
        _scn_missing(db, user),
        _scn_late(db, user),
        _scn_withdraw(db, user),
    ]
    return {"all_ok": all(x["ok"] for x in results), "scenarios": results}
