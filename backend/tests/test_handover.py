"""feature-5 跨承包商分段交接场景测试。

覆盖题面点名的五个验证剧本 + 撤回/已施工影响 + 四层范围 + 撤场条件：
1. 西半已接收后东半接口失败（局部影响，西半内部仍可施工）
2. 两个下游同时接同一区段（HTTP 顺序 + 数据库线程并发行锁，唯一责任）
3. 分段边界更正（更正留痕、未签旧单作废、已签后更正须确认责任变更）
4. 缺一份检验（签收 409，补齐后可签）
5. 旧承包商迟到完工记录（late 留痕，检验 ignored，责任/验收不变）
另含：检验撤回阻止旧签收；已实际铺面后撤回 → 缺陷影响 + 停续工处置且不可回滚；
跨界施工先批新增占道；全工序链 + 最终验收 + 各承包商撤场。
"""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import User
from app.services import handover as hv


# ---------------------------------------------------------------- 辅助


def hboard(client):
    r = client.get("/api/handover/board")
    assert r.status_code == 200, r.text
    return r.json()


def contractors(b):
    return {c["code"]: c for c in b["contractors"]}


def make_segment(client, h, start, end, boundaries=None, name="测试交接段"):
    r = client.post("/api/handover/segments", headers=h, json={
        "name": name, "start_m": start, "end_m": end, "lane_no": 1,
        "road_id": 1, "boundaries": boundaries or [],
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


def get_segment(client, seg_id):
    return next(s for s in hboard(client)["segments"] if s["id"] == seg_id)


def lot_ids(seg):
    return [l["id"] for l in seg["lots"]]


def base_inspections():
    return [
        {"kind": "compaction", "report_no": "R-YS", "result": "pass"},
        {"kind": "deflection", "report_no": "R-WC", "result": "pass"},
    ]


def base_materials():
    return [{"name": n} for n in
            ["基层配合比通知单", "水泥剂量记录", "压实度现场记录"]]


def submit_base(client, h, seg_id, lot_id=None, **kw):
    body = {"segment_id": seg_id, "lot_id": lot_id,
            "inspections": base_inspections(), "materials": base_materials()}
    body.update(kw)
    r = client.post("/api/handover/completions", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def make_ho(client, h, seg_id, lot_id=None, mode="segmented", to_cid=None):
    r = client.post("/api/handover/handovers", headers=h, json={
        "segment_id": seg_id, "lot_id": lot_id, "mode": mode,
        "to_contractor_id": to_cid,
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


def sign(client, h, ho_id):
    return client.post(f"/api/handover/handovers/{ho_id}/sign",
                       headers=h, json={"sign_note": "核对无误"})


def ranges(seg, lane):
    return [(r["start"], r["end"]) for r in seg["lanes"][lane]]


# ---------------------------------------------------------------- 种子看板


def test_seed_four_lanes_and_example_times(client, auth):
    b = hboard(client)
    assert len(b["contractors"]) == 4
    codes = {c["code"] for c in b["contractors"]}
    assert {"HV-BASE", "HV-PAVE", "HV-PAVE2", "HV-MARK"} <= codes

    main = next(s for s in b["segments"] if s["code"] == "JD-2026-05")
    # 批准占道 900–2100 / 已验收基层 1000–2000 / 下游已接收 1000–1500 / 实际铺面 1020–1420
    assert ranges(main, "approved") == [(900, 2100)]
    assert ranges(main, "accepted_base") == [(1000, 2000)]
    assert ranges(main, "received_pave") == [(1000, 1500)]
    assert ranges(main, "actual_pave") == [(1020, 1420)]
    assert ranges(main, "startable_pave") == [(1000, 1500)]
    # 10:00 西半 / 14:00 东半
    cmp_ = main["comparison"]
    assert cmp_["first_ready_at"].endswith("10:00")
    assert cmp_["whole_ready_at"].endswith("14:00")
    assert cmp_["segmented_handovers"] == 2 and cmp_["whole_handovers"] == 1

    # 承包商账号可登录
    assert auth.login("hpave")["Authorization"].startswith("Bearer ")


# ---------------------------------------------------------------- 剧本 1


def test_west_received_then_east_interface_fails(client, auth):
    h = auth("field")
    sid = make_segment(client, h, 3000, 4000, [3500], "剧本1·接口失败")
    seg = get_segment(client, sid)
    west, east = lot_ids(seg)

    # 10:00 西半先合格、先交接（此时东半尚未完成，接口不构成西半签收前置）
    submit_base(client, h, sid, west)

    r = client.post("/api/handover/interfaces", headers=h, json={
        "segment_id": sid, "chainage_m": 3500,
        "lot_left_id": west, "lot_right_id": east, "name": "中接缝",
    })
    assert r.status_code == 200, r.text
    jid = r.json()["id"]

    ho_w = make_ho(client, h, sid, west)
    assert sign(client, h, ho_w).status_code == 200

    # 14:00 东半才检验合格
    submit_base(client, h, sid, east)

    seg = get_segment(client, sid)
    assert ranges(seg, "startable_pave") == [(3000, 3500)]

    # 未穿越接口的内部作业可以；穿越 3500 被接口门禁拦截
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 3450, "end_m": 3550,
    })
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "FACE_NOT_READY"
    assert r.json()["detail"]["interface_blocks"]

    # 双方结论：一方合格、一方不合格 → 接口 failed 并生成缺陷
    assert client.post(f"/api/handover/interfaces/{jid}/conclusions", headers=h,
                       json={"side": "a", "result": "pass", "party_name": "基层"}
                       ).status_code == 200
    r = client.post(f"/api/handover/interfaces/{jid}/conclusions", headers=h,
                   json={"side": "b", "result": "fail", "party_name": "铺面",
                         "note": "接缝粘接不合格"})
    assert r.status_code == 200 and r.json()["status"] == "failed"
    dcode = r.json()["defect_code"]
    assert dcode

    # 东半签收被接口/缺陷阻挡
    ho_e = make_ho(client, h, sid, east)
    r = sign(client, h, ho_e)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "HANDOVER_NOT_READY"
    bl = r.json()["detail"]["blockers"]
    assert bl["interfaces"] and bl["defects"]

    # 影响局部化：缺陷条带 3475–3525 只吃掉西半边缘 3475–3500，西半内部仍可开工
    seg = get_segment(client, sid)
    assert ranges(seg, "startable_pave") == [(3000, 3475)]

    # 西半内部实际铺面不受影响（项目没有被整体冻结）
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 3100, "end_m": 3400,
    })
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 剧本 2


def test_two_downstream_receive_same_range_unique(client, auth):
    h = auth("dispatcher")
    sid = make_segment(client, h, 2200, 2500, [], "剧本2·双重接收")
    b = hboard(client)
    c1 = contractors(b)["HV-PAVE"]["id"]
    c2 = contractors(b)["HV-PAVE2"]["id"]
    submit_base(client, h, sid)

    ho1 = make_ho(client, h, sid, to_cid=c1)
    ho2 = make_ho(client, h, sid, to_cid=c2)
    assert sign(client, h, ho1).status_code == 200
    r = sign(client, h, ho2)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "ALREADY_RECEIVED"

    seg = get_segment(client, sid)
    assert ranges(seg, "received_pave") == [(2200, 2500)]
    signed = [x for x in seg["handovers"] if x["status"] == "signed"]
    assert len(signed) == 1 and signed[0]["to_contractor_id"] == c1


def test_concurrent_sign_row_lock(client, auth):
    """真并发：两个线程各持独立会话同时签收，段级行锁保证仅一个成功。"""
    h = auth("dispatcher")
    sid = make_segment(client, h, 600, 900, [], "剧本2·并发签收")
    b = hboard(client)
    c1 = contractors(b)["HV-PAVE"]["id"]
    c2 = contractors(b)["HV-PAVE2"]["id"]
    submit_base(client, h, sid)
    ho1 = make_ho(client, h, sid, to_cid=c1)
    ho2 = make_ho(client, h, sid, to_cid=c2)

    barrier = threading.Barrier(2)
    outcomes: list[tuple] = []

    def worker(hid):
        db = SessionLocal()
        try:
            u = db.query(User).filter_by(username="dispatcher").first()
            barrier.wait(timeout=10)
            try:
                hv.sign_handover(db, hid, u, "并发签收")
                outcomes.append(("ok", hid))
            except HTTPException as e:
                outcomes.append(("err", e.detail.get("code") if isinstance(e.detail, dict) else str(e)))
        finally:
            db.close()

    t1 = threading.Thread(target=worker, args=(ho1,))
    t2 = threading.Thread(target=worker, args=(ho2,))
    t1.start(); t2.start(); t1.join(); t2.join()

    oks = [o for o in outcomes if o[0] == "ok"]
    errs = [o for o in outcomes if o[0] == "err"]
    assert len(oks) == 1, outcomes
    assert len(errs) == 1 and errs[0][1] in ("ALREADY_RECEIVED", "HANDOVER_NOT_READY")

    seg = get_segment(client, sid)
    assert len([x for x in seg["handovers"] if x["status"] == "signed"]) == 1


# ---------------------------------------------------------------- 剧本 3


def test_boundary_correction(client, auth):
    h = auth("field")
    sid = make_segment(client, h, 1200, 1800, [1500], "剧本3·边界更正")
    seg = get_segment(client, sid)
    left, right = lot_ids(seg)

    # 签收前更正：直接成功并留痕
    r = client.post(f"/api/handover/segments/{sid}/correct-boundary", headers=h, json={
        "old_boundary_m": 1500, "new_boundary_m": 1520, "reason": "复测接缝实际在 K1+520",
    })
    assert r.status_code == 200, r.text
    seg = get_segment(client, sid)
    lots = seg["lots"]
    assert (lots[0]["start_m"], lots[0]["end_m"]) == (1200, 1520)
    assert (lots[1]["start_m"], lots[1]["end_m"]) == (1520, 1800)
    assert seg["corrections"][0]["new_boundary_m"] == 1520

    # 按更正后区段报验+签收
    submit_base(client, h, sid, left)
    ho = make_ho(client, h, sid, left)
    assert sign(client, h, ho).status_code == 200

    # 再发起右半未签交接单
    ho_r = make_ho(client, h, sid, right)

    # 已签左半覆盖条带：把边界 1520 左移到 1490，未确认责任变更 → 409
    r = client.post(f"/api/handover/segments/{sid}/correct-boundary", headers=h, json={
        "old_boundary_m": 1520, "new_boundary_m": 1490,
    })
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "BOUNDARY_RESPONSIBILITY_CONFIRM"

    # 显式确认后成功；右半未签旧单被作废
    r = client.post(f"/api/handover/segments/{sid}/correct-boundary", headers=h, json={
        "old_boundary_m": 1520, "new_boundary_m": 1490,
        "confirm_responsibility_change": True, "reason": "设计澄清",
    })
    assert r.status_code == 200, r.text
    seg = get_segment(client, sid)
    assert (seg["lots"][0]["end_m"], seg["lots"][1]["start_m"]) == (1490, 1490)
    assert any(c["responsibility_confirmed"] for c in seg["corrections"])
    right_ho = next(x for x in seg["handovers"] if x["id"] == ho_r)
    assert right_ho["status"] == "cancelled"


# ---------------------------------------------------------------- 剧本 4


def test_missing_one_inspection_blocks_then_supplement(client, auth):
    h = auth("field")
    sid = make_segment(client, h, 800, 1100, [], "剧本4·缺检验")
    # 只交压实度，缺弯沉
    r = client.post("/api/handover/completions", headers=h, json={
        "segment_id": sid,
        "inspections": [{"kind": "compaction", "report_no": "R1"}],
        "materials": base_materials(),
    })
    assert r.status_code == 200
    ho = make_ho(client, h, sid)
    r = sign(client, h, ho)
    assert r.status_code == 409
    bl = r.json()["detail"]["blockers"]
    assert any(x["kind"] == "deflection" for x in bl["missing_inspections"])

    # 补一份弯沉检验 → 同一交接单可签（缺检验属于可补正条件）
    r = client.post("/api/handover/inspections", headers=h, json={
        "segment_id": sid, "trade": "base", "kind": "deflection",
        "report_no": "WC-SUPPL", "inspector_name": "监理·秦检",
    })
    assert r.status_code == 200, r.text
    assert sign(client, h, ho).status_code == 200


# ---------------------------------------------------------------- 剧本 5


def test_late_completion_record_from_old_contractor(client, auth):
    h = auth("field")
    sid = make_segment(client, h, 1400, 1700, [], "剧本5·迟到完工")
    submit_base(client, h, sid)
    ho = make_ho(client, h, sid)
    assert sign(client, h, ho).status_code == 200

    # 责任已交接后，旧承包商“迟到”的完工包
    r = submit_base(client, h, sid, note="迟到的完工记录",
                    completed_at="2026-01-01T09:00:00")
    assert r["disposition"] == "late"
    seg = get_segment(client, sid)
    late_comp = next(c for c in seg["completions"] if c["disposition"] == "late")
    assert late_comp["late_reason"]
    assert all(i["status"] == "ignored" for i in late_comp["inspections"])
    # 已验收/已接收范围不被迟到记录改变
    assert ranges(seg, "accepted_base") == [(1400, 1700)]
    assert ranges(seg, "received_pave") == [(1400, 1700)]


# ---------------------------------------------------------------- 撤回 + 已施工影响


def test_withdraw_blocks_old_signature_and_after_paving_creates_case(client, auth):
    h = auth("dispatcher")
    sid = make_segment(client, h, 5200, 5600, [], "撤回与已施工影响")
    submit_base(client, h, sid)
    seg = get_segment(client, sid)
    insp_id = seg["completions"][0]["inspections"][0]["id"]

    # 先发起交接单但不签，随后撤回检验 → 旧单永久阻断
    ho_old = make_ho(client, h, sid)
    r = client.post(f"/api/handover/inspections/{insp_id}/withdraw", headers=h,
                    json={"reason": "报告编号存疑，检测机构复核中"})
    assert r.status_code == 200
    r = sign(client, h, ho_old)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "INSPECTION_WITHDRAWN"
    assert sign(client, h, ho_old).status_code == 409  # 已 blocked

    # 补新检验 + 新交接单，正常签收并实际铺面
    client.post("/api/handover/inspections", headers=h, json={
        "segment_id": sid, "trade": "base", "kind": "compaction",
        "report_no": "R-NEW",
    })
    ho2 = make_ho(client, h, sid)
    assert sign(client, h, ho2).status_code == 200
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 5220, "end_m": 5580,
    })
    assert r.status_code == 200, r.text

    # 撤回另一份（弯沉）合格结论：已签收不回滚，生成缺陷影响 + 待处置工单
    seg = get_segment(client, sid)
    deflection = next(i for c in seg["completions"] for i in c["inspections"]
                      if i["kind"] == "deflection")
    r = client.post(f"/api/handover/inspections/{deflection['id']}/withdraw",
                    headers=h, json={"reason": "弯沉数据异常"})
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["defect_code"] and info["impacts"]
    assert any(x["actual_work_exists"] for x in info["impacts"])

    seg = get_segment(client, sid)
    d = next(x for x in seg["defects"] if x["code"] == info["defect_code"])
    assert d["work_cases"] and d["work_cases"][0]["status"] == "pending"
    case_id = d["work_cases"][0]["id"]
    # 实际作业事实仍在，没有被改回“尚未施工”
    assert len(seg["actual_works"]) == 1
    assert seg["handovers"] and all(x["status"] != "submitted" for x in seg["handovers"]
                                    if x["id"] == ho2)
    # 待处置期间可开工范围被清空
    assert ranges(seg, "startable_pave") == []

    # 下停工令 → 仍不可开工
    assert client.post(f"/api/handover/work-cases/{case_id}/decide", headers=h,
                       json={"decision": "stop", "note": "停工复检"}).status_code == 200
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 5230, "end_m": 5260,
    })
    assert r.status_code == 409

    # 评估后续工 → 阻挡解除（缺陷仍未闭，仍影响撤场）
    assert client.post(f"/api/handover/work-cases/{case_id}/decide", headers=h,
                       json={"decision": "continue", "note": "设计验算通过，限速续工"}
                       ).status_code == 200
    seg = get_segment(client, sid)
    assert ranges(seg, "startable_pave") == [(5200, 5600)]
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 5230, "end_m": 5260,
    })
    assert r.status_code == 200, r.text
    # 实际作业记录只增不减
    assert len(get_segment(client, sid)["actual_works"]) == 2


# ---------------------------------------------------------------- 跨界占道


def test_cross_boundary_needs_new_grant(client, auth):
    h = auth("dispatcher")
    # 选用远离种子占道批准带（900–2100 / 4400–5100）的坐标
    sid = make_segment(client, h, 200, 500, [], "跨界授权")
    submit_base(client, h, sid)
    ho = make_ho(client, h, sid)
    assert sign(client, h, ho).status_code == 200

    # 超出初始批准 [200,500]：先撞占道授权门禁
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 150, "end_m": 220,
    })
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "OUTSIDE_OCCUPANCY"
    assert r.json()["detail"]["outside"]

    # 批新增范围 [100,200] 后，占道不再拦截，但 [150,200] 未被下游接收 → 作业面门禁
    r = client.post("/api/handover/grants", headers=h, json={
        "segment_id": sid, "road_id": 1, "start_m": 100, "end_m": 200,
        "approval_no": "XZ-EXTRA-1", "reason": "向西侧新增 100m 占道",
    })
    assert r.status_code == 200
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 150, "end_m": 220,
    })
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "FACE_NOT_READY"

    # 已接收范围内正常作业
    r = client.post("/api/handover/actual-works", headers=h, json={
        "segment_id": sid, "trade": "pave", "start_m": 210, "end_m": 280,
    })
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 全链 + 撤场


def test_full_chain_unique_responsibility_and_demobilization(client, db, auth):
    h = auth("dispatcher")
    # 使用本用例专属承包商，与种子中尚未完结的东半交接解耦
    from app.handover_models import Contractor
    cb = Contractor(code="T-BASE", name="测试基层公司", trade="base")
    cp = Contractor(code="T-PAVE", name="测试铺面公司", trade="pave")
    cm = Contractor(code="T-MARK", name="测试标线公司", trade="mark")
    db.add_all([cb, cp, cm]); db.commit()
    cb_id, cp_id, cm_id = cb.id, cp.id, cm.id

    sid = make_segment(client, h, 4000, 4500, [], "全链撤场")

    # 基层 → 铺面
    submit_base(client, h, sid, contractor_id=cb_id)
    ho_bp = make_ho(client, h, sid, to_cid=cp_id)
    assert sign(client, h, ho_bp).status_code == 200

    # 铺面报验（含必需检验与资料）→ 交接标线
    r = client.post("/api/handover/completions", headers=h, json={
        "segment_id": sid, "contractor_id": cp_id,
        "inspections": [
            {"kind": "smoothness", "report_no": "PM-1"},
            {"kind": "thickness", "report_no": "TH-1"},
        ],
        "materials": [{"name": n} for n in
                       ["沥青混合料出厂合格证", "摊铺碾压温度记录"]],
    })
    assert r.status_code == 200, r.text
    ho_pm = make_ho(client, h, sid, to_cid=cm_id)
    assert sign(client, h, ho_pm).status_code == 200

    # 标线报验
    r = client.post("/api/handover/completions", headers=h, json={
        "segment_id": sid, "contractor_id": cm_id,
        "inspections": [
            {"kind": "retro", "report_no": "RT-1"},
            {"kind": "dimension", "report_no": "DM-1"},
        ],
        "materials": [{"name": "涂料/玻璃珠合格证"}, {"name": "标线放样复核记录"}],
    })
    assert r.status_code == 200, r.text

    # 最终验收前，标线承包商撤场应被 FINAL_ACCEPTANCE_MISSING 阻挡
    r = client.get(f"/api/handover/contractors/{cm_id}/demob-precheck", headers=h)
    assert any(x["code"] == "FINAL_ACCEPTANCE_MISSING" for x in r.json()["blockers"])

    # 有未闭缺陷时最终验收被挡
    r = client.post("/api/handover/defects", headers=h, json={
        "segment_id": sid, "title": "局部标线厚度不足",
        "start_m": 4100, "end_m": 4120, "trade": "mark",
        "responsible_contractor_id": cm_id,
    })
    assert r.status_code == 200
    did = r.json()["id"]
    r = client.post(f"/api/handover/segments/{sid}/final-acceptance", headers=h, json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "OPEN_DEFECTS"
    assert client.post(f"/api/handover/defects/{did}/close", headers=h,
                       json={}).status_code == 200

    # 最终验收通过
    r = client.post(f"/api/handover/segments/{sid}/final-acceptance", headers=h, json={
        "note": "全部资料齐全，质量合格",
    })
    assert r.status_code == 200, r.text

    # 三家承包商撤场预检全部通过并登记
    for cid in (cb_id, cp_id, cm_id):
        pre = client.get(f"/api/handover/contractors/{cid}/demob-precheck",
                         headers=h).json()
        assert pre["can_demobilize"], (cid, pre["blockers"])
        r = client.post("/api/handover/demobilizations", headers=h, json={
            "contractor_id": cid, "note": "资料/缺陷/交接全部清结",
        })
        assert r.status_code == 200, r.text

    b = hboard(client)
    assert all(next(c for c in b["contractors"] if c["id"] == cid)["status"]
               == "demobilized" for cid in (cb_id, cp_id, cm_id))
    seg = next(s for s in b["segments"] if s["id"] == sid)
    assert seg["status"] == "completed" and seg["final_acceptance"]

    # 责任台账包含 assign/handover/final/demobilization 各类变更
    kinds = {e["event_kind"] for e in b["events"]}
    assert {"assign", "handover", "final_accept", "demobilization"} <= kinds
