"""跨承包商分段交接领域模型（feature-5）。

业务主线：基层(base) → 铺面(pave) → 标线(mark) 由不同承包商施工。
核心不是“工单关闭”，而是按坐标化、可独立验收的区段完成：
报验(完成范围+检验结论+资料+缺陷) → 双方共同接口结论 → 接收方核对签收
→ 下游在“已接收且未被缺陷/接口/停工令阻挡”的范围内实际作业。

所有表统一 hv_ 前缀，与既有占道许可域共存。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Contractor(Base):
    """承包商（按工序 trade 区分：base 基层 / pave 铺面 / mark 标线）。"""

    __tablename__ = "hv_contractors"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    trade: Mapped[str] = mapped_column(String(16), index=True)  # base/pave/mark
    leader_name: Mapped[str] = mapped_column(String(64), default="")
    phone: Mapped[str] = mapped_column(String(32), default="")
    # 对应登录账号 username（承包商账号体系仍落在 users 表）
    account_username: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # active 在册 / demobilized 已完成撤场登记
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WorkSegment(Base):
    """施工段：带坐标工作范围，内部按 基层→铺面→标线 工序链推进。"""

    __tablename__ = "hv_segments"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    road_id: Mapped[int | None] = mapped_column(ForeignKey("roads.id"), nullable=True, index=True)
    lane_no: Mapped[int] = mapped_column(Integer, default=1)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    # active 推进中 / completed 已最终验收
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    demo_tag: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    lots: Mapped[list["HandoverLot"]] = relationship(
        back_populates="segment", cascade="all, delete-orphan",
        order_by="HandoverLot.ordinal",
    )


class HandoverLot(Base):
    """可独立验收/交接的区段（交接粒度），如 1000–1500 西半、1500–2000 东半。"""

    __tablename__ = "hv_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    segment_id: Mapped[int] = mapped_column(
        ForeignKey("hv_segments.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200), default="")
    ordinal: Mapped[int] = mapped_column(Integer, default=1)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    boundary_rev: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    segment: Mapped[WorkSegment] = relationship(back_populates="lots")


class BoundaryCorrection(Base):
    """分段边界更正留痕：旧边界 → 新边界，不删除历史。"""

    __tablename__ = "hv_boundary_corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    left_lot_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_lots.id", ondelete="SET NULL"), nullable=True
    )
    right_lot_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_lots.id", ondelete="SET NULL"), nullable=True
    )
    old_boundary_m: Mapped[int] = mapped_column(Integer)
    new_boundary_m: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    # 是否同时确认了跨越条带的责任变更
    responsibility_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OccupancyGrant(Base):
    """批准的占道范围（含初始批准与“新增范围”）。与同一项目不构成自动进入授权。"""

    __tablename__ = "hv_occupancy_grants"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    road_id: Mapped[int | None] = mapped_column(ForeignKey("roads.id"), nullable=True, index=True)
    segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_segments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    approval_no: Mapped[str] = mapped_column(String(64), default="")
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    lane_no: Mapped[int] = mapped_column(Integer, default=1)
    # initial 初始批准 / additional 跨界新增范围
    grant_kind: Mapped[str] = mapped_column(String(16), default="initial")
    reason: Mapped[str] = mapped_column(Text, default="")
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CompletionSubmission(Base):
    """承包商提交的完成范围包：完成范围 + 检验结论 + 资料 + 未闭缺陷。

    disposition=late 表示“旧承包商迟到完工记录”：只留痕，不改变当前责任与可接收范围，
    其随附检验一律 ignored，不能作为验收依据。
    """

    __tablename__ = "hv_completions"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_lots.id", ondelete="SET NULL"), nullable=True, index=True
    )
    contractor_id: Mapped[int] = mapped_column(ForeignKey("hv_contractors.id"), index=True)
    trade: Mapped[str] = mapped_column(String(16), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    completed_at: Mapped[datetime] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(Text, default="")
    # applied 已受理 / late 迟到记录（不应用）
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    late_reason: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    inspections: Mapped[list["Inspection"]] = relationship(
        back_populates="submission", cascade="all, delete-orphan"
    )
    materials: Mapped[list["MaterialDoc"]] = relationship(
        back_populates="submission", cascade="all, delete-orphan"
    )


class Inspection(Base):
    """检验结论（如压实度/弯沉、平整度/厚度、逆反射）。

    status: valid 有效 / withdrawn 已撤回 / ignored 迟到包内检验（不得作为依据）。
    交接单创建时快照 id+version；撤回后旧签收一律被阻止。
    """

    __tablename__ = "hv_inspections"

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_completions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    contractor_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_contractors.id"), nullable=True
    )
    trade: Mapped[str] = mapped_column(String(16), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    report_no: Mapped[str] = mapped_column(String(64), default="")
    # pass 合格 / fail 不合格（结论本身有效，但结果不合格）
    result: Mapped[str] = mapped_column(String(8), default="pass")
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    inspector_name: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="valid", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    withdraw_reason: Mapped[str] = mapped_column(Text, default="")
    withdrawn_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    submission: Mapped[CompletionSubmission | None] = relationship(back_populates="inspections")


class MaterialDoc(Base):
    """现场资料 / 质保资料条目。"""

    __tablename__ = "hv_materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_completions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    contractor_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_contractors.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200))
    doc_no: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    submission: Mapped[CompletionSubmission | None] = relationship(back_populates="materials")


class Defect(Base):
    """未闭缺陷。只阻挡/影响有依赖的区段与接口，不冻结全项目。"""

    __tablename__ = "hv_defects"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    responsible_contractor_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_contractors.id"), nullable=True, index=True
    )
    # manual 人工登记 / interface 接口不合格 / inspection 检验撤回 / completion 报验
    source: Mapped[str] = mapped_column(String(24), default="manual")
    source_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 缺陷产生的工序（base/pave/mark），用于按依赖链计算影响
    trade: Mapped[str] = mapped_column(String(16), default="base", index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # minor 一般 / major 严重（major 自动阻挡可开工范围）
    severity: Mapped[str] = mapped_column(String(16), default="major")
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    # open 未闭 / closed 已闭环
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    raised_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    raised_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    close_note: Mapped[str] = mapped_column(Text, default="")
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    impacts: Mapped[list["DefectImpact"]] = relationship(
        back_populates="defect", cascade="all, delete-orphan"
    )


class DefectImpact(Base):
    """缺陷影响分析：受影响的下游工序区段，以及那里是否已经实际施工。"""

    __tablename__ = "hv_defect_impacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    defect_id: Mapped[int] = mapped_column(
        ForeignKey("hv_defects.id", ondelete="CASCADE"), index=True
    )
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    trade: Mapped[str] = mapped_column(String(16), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    actual_work_exists: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    defect: Mapped[Defect] = relationship(back_populates="impacts")


class WorkCase(Base):
    """停/续工处置单：缺陷影响到已实际施工部分时必须给出停工或续工结论。"""

    __tablename__ = "hv_work_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    defect_id: Mapped[int | None] = mapped_column(ForeignKey("hv_defects.id"), nullable=True)
    impact_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_defect_impacts.id", ondelete="SET NULL"), nullable=True
    )
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    trade: Mapped[str] = mapped_column(String(16), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    # pending 待处置 / stopped 停工 / continue 评估后续工（附条件）
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class InterfacePoint(Base):
    """共同接口（相邻分段接缝 / 交接共同面），双方都要留下检查结论。"""

    __tablename__ = "hv_interfaces"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    chainage_m: Mapped[int] = mapped_column(Integer, index=True)
    # lot_joint 分段接缝 / handover 工序交接面
    kind: Mapped[str] = mapped_column(String(24), default="lot_joint")
    lot_left_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    lot_right_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    # 接口不合格时生成缺陷的影响条带半宽（米）
    influence_m: Mapped[int] = mapped_column(Integer, default=25)
    # pending 结论未齐 / passed 双方合格 / failed 至少一方不合格
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    conclusions: Mapped[list["InterfaceConclusion"]] = relationship(
        back_populates="interface", cascade="all, delete-orphan",
        order_by="InterfaceConclusion.id",
    )


class InterfaceConclusion(Base):
    """接口某一方（a/b）的检查结论；可多次复检，以每方最新结论为准。"""

    __tablename__ = "hv_interface_conclusions"

    id: Mapped[int] = mapped_column(primary_key=True)
    interface_id: Mapped[int] = mapped_column(
        ForeignKey("hv_interfaces.id", ondelete="CASCADE"), index=True
    )
    side: Mapped[str] = mapped_column(String(4))  # a / b
    contractor_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_contractors.id"), nullable=True
    )
    party_name: Mapped[str] = mapped_column(String(128), default="")
    inspector_name: Mapped[str] = mapped_column(String(64), default="")
    result: Mapped[str] = mapped_column(String(8))  # pass / fail
    note: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    interface: Mapped[InterfacePoint] = relationship(back_populates="conclusions")


class Handover(Base):
    """跨承包商交接单（整段 mode=whole 或分段 mode=segmented）。

    创建时快照检验结论；签收时做全部硬规则校验。lock_version 配合段级行锁，
    保证“两个下游同时接同一区段”只有一个成功。
    """

    __tablename__ = "hv_handovers"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="segmented")  # whole/segmented
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    from_trade: Mapped[str] = mapped_column(String(16))
    to_trade: Mapped[str] = mapped_column(String(16), index=True)
    from_contractor_id: Mapped[int] = mapped_column(ForeignKey("hv_contractors.id"))
    to_contractor_id: Mapped[int] = mapped_column(ForeignKey("hv_contractors.id"), index=True)
    # submitted 待签收 / signed 已签收 / blocked 因检验撤回永久阻断 / cancelled 边界更正作废
    status: Mapped[str] = mapped_column(String(16), default="submitted", index=True)
    block_reason: Mapped[str] = mapped_column(Text, default="")
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    # JSON: [{"id": 1, "version": 1, "kind": "compaction"}]
    inspection_snapshot: Mapped[str] = mapped_column(Text, default="[]")
    submit_note: Mapped[str] = mapped_column(Text, default="")
    sign_note: Mapped[str] = mapped_column(Text, default="")
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    signed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ActualWork(Base):
    """下游实际作业范围（事实记录，只增不改不删——不能改回“尚未施工”）。"""

    __tablename__ = "hv_actual_works"
    __table_args__ = (
        UniqueConstraint("segment_id", "trade", "contractor_id", "start_m", "end_m",
                         name="uq_actual_work_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    segment_id: Mapped[int] = mapped_column(ForeignKey("hv_segments.id"), index=True)
    trade: Mapped[str] = mapped_column(String(16), index=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("hv_contractors.id"), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    worked_at: Mapped[datetime] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ResponsibilityEvent(Base):
    """责任变更台账（只追加）：指派/交接/边界更正/主动变更/最终验收/撤场。"""

    __tablename__ = "hv_responsibility_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_segments.id"), nullable=True, index=True
    )
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("hv_lots.id"), nullable=True)
    start_m: Mapped[int] = mapped_column(Integer, default=0)
    end_m: Mapped[int] = mapped_column(Integer, default=0)
    # base/pave/mark，或 segment（分段边界类）
    trade: Mapped[str] = mapped_column(String(16), index=True)
    contractor_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_contractors.id"), nullable=True, index=True
    )
    event_kind: Mapped[str] = mapped_column(String(24), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    handover_id: Mapped[int | None] = mapped_column(
        ForeignKey("hv_handovers.id"), nullable=True
    )
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Demobilization(Base):
    """承包商撤场登记；存在未闭缺陷/未交接范围/未处置停工令时不得登记。"""

    __tablename__ = "hv_demobilizations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    contractor_id: Mapped[int] = mapped_column(
        ForeignKey("hv_contractors.id"), unique=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="approved")
    blockers_snapshot: Mapped[str] = mapped_column(Text, default="[]")
    note: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class FinalAcceptance(Base):
    """整个施工段最终验收（标线完成后），是标线承包商撤场的前置条件。"""

    __tablename__ = "hv_final_acceptances"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    segment_id: Mapped[int] = mapped_column(
        ForeignKey("hv_segments.id"), unique=True, index=True
    )
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
