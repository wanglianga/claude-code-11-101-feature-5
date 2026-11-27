# 高速养护占道作业协同平台（101 题交付）

面向高速养护调度员、现场员、班组与复核员的占道作业申请、现场布控、人员进退场与恢复通车确认平台。
**所有道路、桩号、入口、规则与控制设备均为虚构模拟资料，不连接任何真实交通设施。**

技术栈：Vue 3 + Vite、FastAPI + SQLAlchemy、PostgreSQL 18；交付 Dockerfile / docker-compose。

---

## 1. 一键启动（Docker Compose）

```bash
cd /workspace/101-feature-5
docker compose up --build
```

启动后：

| 入口 | 地址 |
| --- | --- |
| 平台前端（Nginx） | http://localhost:8080 |
| 后端 API | http://localhost:8000/api/health |
| Swagger / OpenAPI | http://localhost:8000/docs |
| PostgreSQL | 127.0.0.1:5433（库/用户/密码 `highway101` / `ccdev` / `ccdev`） |

后端首次启动自动建表并写入虚构演示数据；调度员登录后可在右上角“重置演示数据”。

> 说明：本交付环境容器内没有 docker CLI，因此 Compose 镜像构建未在开发容器中实际执行；
> 已用 `python -c "yaml.safe_load(open('docker-compose.yml'))"` 校验编排文件语法，
> 应用本身均通过本机预装运行时 + 本机 PostgreSQL 真实验证（见第 6 节）。

---

## 2. 本地开发启动（不使用 Docker）

容器内已预装 Python 3.12.10、Node 22.14.0、PostgreSQL 18.1，且 PG 已在 `127.0.0.1:5432` 运行（管理员账号 `ccdev/ccdev`）。

```bash
# 1) 准备数据库（只需一次；ccdev 为超级用户）
PGPASSWORD=ccdev /opt/postgresql-18/bin/psql -h 127.0.0.1 -U ccdev -d ccdev \
  -c "CREATE DATABASE highway101;"   # 已存在则忽略报错

# 2) 后端
cd /workspace/101-feature-5/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/python -m app.seed --reset          # 建表 + 种子（含施工中的 C 任务）
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3) 前端（另开一个终端）
cd /workspace/101-feature-5/frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
/opt/node-22/bin/npm run dev
# 打开 http://127.0.0.1:5180 （/api 自动代理到 127.0.0.1:8000）
```

如当前用户对 `~/.npm` 无写权限（本评测容器即如此），追加 `--cache /tmp/npm-cache101`。

---

## 3. 测试账号（密码均为 `test1234`）

| 角色 | 账号 | 姓名 | 职责 |
| --- | --- | --- | --- |
| 调度员 | `dispatcher` | 周敏 | 批准/驳回申请、选择控制组织方式、临时撤销、重新核发、重置演示 |
| 现场员 | `field` | 石磊 | 接单布控，逐项确认警示/隔离/入口告知，操作布控模拟器 |
| 班组长（一班） | `crew` | 王强 | A/B 班组签到、人员清点、设备撤离、撤场登记 |
| 班组长（三班） | `crew3` | 陈丽 | C（第三车道）班组 |
| 复核员 | `reviewer` | 郑衡 | 通车前核查并签发（必须是另一个人，不能是批准调度员） |
| 基层承包商 | `hbase` | 赵培基 | 云岭基层工程有限公司，提交基层完成范围/检验/资料 |
| 铺面承包商 | `hpave` | 陆青 | 黑亮铺装工程有限公司，接收基层面并实际铺面 |
| 第二铺面单位 | `hpave2` | 唐捷 | 宏途第二摊铺项目部，专用于“两个下游同时接同一区段” |
| 标线承包商 | `hmark` | 白画 | 顺标标线工程有限公司，最终标线与撤场 |

> 承包商账号为 feature-5 新增；现场员 `field`、调度员 `dispatcher` 也可在“🤝 跨承包商分段交接”页代办全部操作。

登录页可点击账号卡片快速填充。

---

## 4. 题目业务规则与本平台设计

### 4.1 虚构路段与资料

- 道路 `G99-XN 云岭高速`，云州→北岭东行单向，全长 6000m，每条单向道路 **3 条车道**。
- 7 个虚构入口：K0+800 青溪、**K1+820 石门坳（题眼）**、K2+100 长坡、K2+500 大桥匝道、K2+750 松林、K3+020 回龙、K4+050 竹箐。
- 四份种子申请：
  - **A = YG-2026-001**：一车道 K2+000–K2+400；
  - **B = YG-2026-002**：一车道 K2+600–K2+900；
  - **C = YG-2026-003**：三车道 K3+800–K4+200，种子数据已推进到“施工中”，首屏即可见第三车道同时被封闭；
  - **D = YG-2026-004**：三车道 K1+900–K2+200，与 A 同位置重叠，用于验证“同一位置最多封闭一条”的批准拦截。

### 4.2 控制组织方式：两种都实现，默认选择“精确分段 + 引用计数”

| 方式 | A 实际控制 | B 实际控制 | 联合长度 | 共享段 | K1+820 入口 |
| --- | --- | --- | --- | --- | --- |
| **精确分段（默认选用）** | 1850–2550 | 2450–3050 | **1200m**（1850–3050） | 2450–2550（100m） | 1850 > 1820，**不纳入** |
| **100m 单元向外取整** | 1800–2600（U18–U25） | 2400–3100（U24–U31） | **1300m**（1800–3100） | 2400–2600（200m） | 外包起点 1800 ≤ 1820，**必须告知确认** |

**为什么选精确分段作为主方式**：本题的核心矛盾是多份占道任务共用一段防护时的引用与解除责任。
按所有生效修订的端点把路段切成原子区段（A/B 得到 1850–2450、**2450–2550 共享**、2550–3050），
每个区段维护对“许可 + 控制修订”的有效引用（`control_zones` / `zone_refs`），可以精确回答：

- 实际封闭范围是哪些区段、各被谁引用；
- A 先撤而 B 未退时，共享段引用数仍为 2，不能随 A 解除，也不能生成 A 的恢复通车确认；
- 连通的共享关系构成“联合通车组”，必须组内全部撤场后由复核员一次签发联合确认。

同时平台完整支持**百米外包模式**（新建/批准时可切换，设备按 `U18` 等固定单元编号命名），
因为固定单元便于现场按既有编号操作，代价是向外取整会多封闭出入口——K1+820 入口在两种模式下的差异已在接口与 UI 中落地。

**“实际封闭入口一个不漏”**：入口告知清单按“组织后的实际控制区间”生成，而不是按最小理论边界。
因此百米外包模式下 K1+820 的 E02 一定会出现在告知与逐项确认清单中。

### 4.3 状态机与强制门禁

```
submitted ──调度员批准──▶ approved(R1，生成清单/设备/区段引用)
   │                        │  所有警示/隔离/入口告知确认生效
   └─驳回─▶ rejected         ▼
                          active（班组签到，人员/设备在册）
                             │ 全员清点退场 + 设备撤离
                             ▼
                          withdrawn ──联合组全部 withdrawn──▶ reviewer 签发 opening ──▶ opened（区段释放、解除指令下发）

approved/active/withdrawn ──临时撤销──▶ revoked（当前修订 cancelled，引用重算）
revoked ──重新核发──▶ approved（R+1，清单全部重新确认；旧 R 回执一律 stale）
```

硬规则（后端强制，不只是前端按钮）：

1. 作业区间与生效中申请重叠 → 批准/重新核发返回 409（同一位置最多封闭一条车道；防护区间允许重叠以产生共享控制）。
2. 签到开工必须当前许可有效 **且** 当前修订全部必需控制项 `confirmed`，否则 409 并列出缺失项。
3. 撤场必须在场人员为 0、在场设备为 0，否则 409 并列出具体人员姓名/设备。
4. 联合通车核查：通过共享有效引用求连通组；组内任一许可未 `withdrawn` 或仍有人/设备/缺确认 → `can_open=false`，
   **不创建 `OpeningConfirmation` 记录**；复核员不能是组内任一许可的批准人。
5. 所有指令/回执携带 `permit_id + revision_no`；回执按 `receipt_no` 唯一做幂等（重复 → `duplicate`，状态不变），
   修订不是当前有效修订 → `stale`（只留痕，绝不应用、绝不重开旧许可）。

### 4.4 可延迟、拒绝、重传的布控模拟器

“📡 布控模拟器”页与每个布控条目内联控件支持：

- 每台虚构设备设置 `自动成功 / 自动拒绝 / 人工触发` 与 0–30s 延迟（后端守护线程到时用独立会话回回执）；
- 对每条指令“立即/延迟回成功、回拒绝”；
- 对任一回执或指令“重传同一回执” → 验证幂等 `duplicate`；
- “注入迟到/旧修订回执”：任选许可与修订号（如撤销重核后的 R1、幽灵 R99），可延迟 3s，验证 `stale`。

---

## 4A. 跨承包商分段交接（feature-5 新增）

基层、铺面、标线由不同承包商施工。调度员不能把“前一家工单关闭”当成整段已交给下一家；
本特性以**带坐标的施工段 + 可独立验收区段（lot）+ 工序链 base→pave→mark** 为核心，
所有规则由后端强制（`app/services/handover.py`），并在“🤝 跨承包商分段交接”页全部可操作。

### 4A.1 题眼算例（种子 `JD-2026-05`）

基层段 **K1+000–K2+000（1000–2000m）** 划分为两个可独立验收区段：

| 区段 | 检验合格 | 交接方式 | 下游开工 | 交接单 |
| --- | --- | --- | --- | --- |
| 西半 1000–1500 | **10:00** | 分段：10:20 先签收 | 西半 10:20 后即可铺面（种子已有实际铺面 1020–1420） | 1 张 |
| 东半 1500–2000 | **14:00** | 分段：共同接口 K1+500 双方结论齐后签收 | 东半随后开工 | 1 张 |
| 整段 1000–2000 | 14:00（等东半） | 整段：14:10 一次接收（对照段 `JD-2026-Z` 4500–5000 已种子化） | 最早 14:10 | 1 张 |

两种方式质量门槛相同：**必需检验一份不能缺、共同接口未形成双方合格结论不能穿越、未闭严重缺陷阻挡依赖区段**；
差异只在等待时间与交接单数量，页面“整段 vs 分段对比”卡按检验时间实时计算。

### 4A.2 四层范围分别显示（不允许互相替代）

交接页 SVG 与 `/api/handover/board` 的 `segments[].lanes` 分别给出：

1. **批准的占道范围** `approved`：来自 `hv_occupancy_grants`（初始批准 + “新增范围”）；
2. **已验收范围** `accepted_base/pave/mark`：该工序全部必需检验种类在区间上均有 `valid+pass` 结论；
3. **已被下游接收范围** `received_pave/mark`：存在 `signed` 交接单覆盖的区间；
4. **实际作业范围** `actual_pave/mark`：只增不改不删的事实记录。

另有 **允许开工范围** `startable_pave/mark` = 已接收 − 未闭环严重缺陷影响 − 待处置/停工令条带。
登记实际作业时后端依次强制：

- `OUTSIDE_OCCUPANCY`：超出批准占道范围 → 必须先批准“新增范围”，**同一项目不自动授权跨界进入**；
- `FACE_NOT_READY`：未被下游接收 / 被缺陷或停工令阻挡；若作业区间**穿越**未合格共同接口桩号，
  还会返回 `interface_blocks`（接口门禁，做到“不能为提早开工跳过共同接口测试”）。

系统只回答“具体哪一段可接收/可开工”，从不使用面积完成比例。

### 4A.3 五个规定验证剧本如何落地

| 剧本 | 后端规则与接口 | 自动化验证 |
| --- | --- | --- |
| **西半已接收后东半接口失败** | 接口 K1+500 须甲乙双方结论；任一方不合格→`failed` 并在桩号 ±25m 生成接口缺陷，缺陷影响只与已接收区间求交；东半签收被 `HANDOVER_NOT_READY` 挡，西半内部仍 `startable` | pytest `test_west_received_then_east_interface_fails`；verify_api 第 12 节 |
| **两个下游同时接同一区段** | 签收先 `SELECT … hv_segments … FOR UPDATE` 锁施工段，锁后重算区间重叠；第二个得到 `409 ALREADY_RECEIVED`，每段每工序仅一条 signed 接收责任 | pytest 含**双线程独立会话** `test_concurrent_sign_row_lock`；verify_api 用 `ThreadPoolExecutor` 对真实 uvicorn 打并发 HTTP，断言一成一拒 |
| **分段边界更正** | `POST /segments/{id}/correct-boundary`：相邻 lot 同步移动、`boundary_rev+1`、写 `hv_boundary_corrections`；未签旧交接单作废（`cancelled`）；条带内已有 signed 单时必须 `confirm_responsibility_change=true` 并写责任变更台账 | pytest `test_boundary_correction` |
| **缺一份检验** | 每工序必需检验（基层：压实度+弯沉；铺面：平整度+厚度；标线：逆反射+尺寸/厚度）；签收体检返回 `missing_inspections[].gaps`，补齐后同一交接单可签 | pytest `test_missing_one_inspection_blocks_then_supplement` |
| **旧承包商迟到完工记录** | 范围已 signed 交出或承包商已撤场后再报验 → `disposition=late`，随附检验全部 `ignored`，不改变已验收/已接收/责任 | pytest `test_late_completion_record_from_old_contractor` |

另有两个题面硬规则的专门用例：

- **签署期间撤回检验**：交接单创建时快照 `[{id,version}]`；签收瞬间重校，撤回/改版即
  `INSPECTION_WITHDRAWN`，单据永久置 `blocked`，必须按新结论重新发起——**旧签收被阻止**；
- **已实际铺面后撤回/接口失败**：不回滚签收、不删除实际作业（**不能改回尚未施工**），
  而是生成 `Defect` + `DefectImpact`（标注 `actual_work_exists`）+ `WorkCase` 停/续工处置单；
  `pending/stopped` 阻挡开工，`continue`（评估后续工）放行但缺陷仍未闭、仍卡撤场。
  新缺陷只沿工序依赖链对“已接收区间”求交生成影响，不冻结全项目。

### 4A.4 唯一责任与最终撤场条件

- `hv_responsibility_events` 只追加记录 指派 / 交接发起 / 交接签收 / 边界责任更正 / 责任变更 / 最终验收 / 撤场；
- 同一区段同一 `to_trade` 不允许两张 signed 交接单（区间重叠 409），保证“每段各工序唯一责任”；
- `GET /contractors/{id}/demob-precheck` 与撤场接口强制：无归属该承包商的未闭缺陷、
  无关联待处置/停工工单、已完成范围全部交接下游（标线须有最终验收覆盖）、必需资料齐套；
  不满足返回 `DEMOB_BLOCKED` 与具体 blockers。

页面顶部“🧪 五大验证剧本一键自检”调用 `POST /api/handover/scenarios/run`，
在带 `scenario` 标记的隔离段上真实执行 **6 组 24 个逐步断言**（含撤回/停续工组）并回显报告。

---

## 5. 页面与操作走查

| 页面 | 内容 |
| --- | --- |
| 登录 | 五类测试账号一键填充 |
| 路段总览 | SVG 路段图：三车道、作业区、每份许可控制范围与理论边界、原子引用区段（紫色共享 ×N 引用）、入口标记及告知确认进度；1200/1300m 策略说明；KPI |
| 占道申请与审批 | 列表/状态筛选/新建（表单内实时预览防护与落入入口）；详情页批准选策略、驳回、临时撤销、重新核发 |
| 申请详情 | ①布控逐项确认 ②班组进退场 ③通车核查 ④修订时间线与本许可回执流 |
| 现场布控确认 | 跨许可的待确认清单、内联模拟器操作 |
| **跨承包商分段交接** | **四层范围 SVG（批准占道/已验收/下游接收/实际作业 + 可开工、缺陷条带、接口桩号）、整段vs分段对比、报验/检验撤回、交接单签收、双方接口结论、边界更正、实际作业、新增占道、缺陷影响与停续工、责任台账、撤场核对、六大剧本一键自检** |
| 班组进退场 | 签到、单人/一键清点退场、设备撤离、撤场门禁提示 |
| 复核通车 | 联合组核查表、共享段、阻塞的具体人员/动作、签发联合确认、历史确认表 |
| 布控模拟器 | 设备配置、指令队列、回执流、旧回执注入 |

**题目五个验证点的手工路径**（建议按 `scripts/verify_api.py` 的顺序）：

1. **第三车道同时被另一任务封闭**：首屏 C 即在第三车道施工，路段图 K3+650–K4+350 为生效独占区段；
   批准 D 会被 409 拦截。
2. **许可临时撤销**：对任一 approved 许可“临时撤销”→ 班组签到被拒；模拟器注入 R1 解除回执显示 `stale`；
   调度员“重新核发”为 R2，旧 R1 回执仍 `stale`，新清单须全部重认。
3. **A 先撤 B 未退**：A 班组先“一键清点全部退场”（可先不点设备撤离观察设备阻塞）→ 撤场成功；
   复核页对 A 核查显示 `can_open=false`、B 仍施工、共享段 K2+450–K2+550 与所需动作；
   此时不能签发，路段图共享段仍为紫色 `×2引用`。
4. **入口确认未到**：批准 A 后，故意不确认“大桥匝道入口 E04”，班组签到会被 409 拒绝并列出该入口告知项；
   确认后即可开工。切换/新建百米外包任务可看到 K1+820 石门坳入口必须确认。
5. **旧解除回执晚到**：通车后在模拟器对 remove 指令回回执、再“重传”得到 `duplicate`；
   注入 R1/R99 旧解除回执得到 `stale`，A 始终保持“已恢复通车”，不会被重开。

---

## 6. 已实际执行的验证与结论

以下均在本容器内真实执行（PostgreSQL 18.1 @127.0.0.1:5432，库 `highway101` / `highway101_test`）：

### 6.1 后端自动化测试（真实 PostgreSQL 测试库 + FastAPI TestClient）

```bash
cd /workspace/101-feature-5/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101_test" \
  .venv/bin/python -m pytest tests/ -q
```

实际结果：**17 passed**（基线 7 + feature-5 交接域 10，2026-11-27 实跑）。其中：

- `tests/test_geometry.py`：1850–2550 / 2450–3050、精确联合 1200m、外包 1800–2600 / 2400–3100、
  联合 1300m、K1+820 差异、原子切分；
- `tests/test_scenarios.py`：一个完整 E2E 用例覆盖上述全部五个验证点 + 职责分离 403 + 百米外包 E02；
- `tests/test_handover.py`（feature-5 新增，10 用例）：种子四层范围与 10:00/14:00 算例、
  西半先接后东半接口失败的局部影响、双下游同段唯一接收（含双线程 `FOR UPDATE` 并发）、
  边界更正与旧单作废、缺检验拦截/补齐、迟到完工 late+ignored、撤回阻断旧签收、
  已铺面后撤回的缺陷影响与停续工处置（事实不可回滚）、跨界占道新增授权、
  全工序链 + 最终验收 + 三承包商撤场。

### 6.2 对真实运行服务的 70 项 HTTP 核验（含 feature-5 交接 20 项）

```bash
cd /workspace/101-feature-5/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --port 8000 &
/opt/python-3.12/bin/python3 /workspace/101-feature-5/scripts/verify_api.py http://127.0.0.1:8000
```

脚本先调用重置接口恢复基线，再走完全部流程。最近一次实际运行结果：

```
结果：70 通过，0 失败
```

前 50 项覆盖：几何数值、C 第三车道并行、D 冲突 409、模拟器拒绝/重做/延迟确认、入口缺失 409、
共享段引用数 2 与 1200m、撤销/重核/stale、人员 6 人与设备 5 台阻塞明细、A 先撤阻塞通车、
联合通车与区段释放、C 不受影响、duplicate 幂等、幽灵修订 stale、K1+820/E02 外包入清单。

第 12 节新增 20 项交接核验：题眼四层范围数值、10:00/14:00 对比、东半接口未齐 409→补乙方结论→签收、
接收范围扩为 1000–2000、`/scenarios/run` 六组 24 断言全 ok、HTTP 缺检验 409、
跨界 `OUTSIDE_OCCUPANCY`→新增范围后 `FACE_NOT_READY`、
**ThreadPoolExecutor 对真实服务并发签收的一成一拒与 signed 唯一**、迟到包 late/ignored。

### 6.3 前端验证

- `npm run build`（Vite 生产构建）实际成功，全部 SFC 编译通过（含新增 `HandoverBoard.vue` / `HandoverChart.vue`，2026-11-27 实跑）；
- `node scripts/ui-ssr-smoke.mjs` 用 Vite SSR + 真实 `/api/board` 与 `/api/handover/board`
  数据渲染全部 9 个视图、路段图与交接四层范围图，实际输出 **SSR_SMOKE_OK（18 项断言全过）**，
  新增断言覆盖 HandoverBoard 渲染、题眼桩号、四层范围标签、JK-1500 接口与剧本入口、HandoverChart SVG；
- `npm run dev` 实际启动，`http://127.0.0.1:5180/` 返回 200、SFC 经 Vite 转换 200、`/api/handover/board` 代理 200；
- 基线交付时曾用 Playwright + headless Chromium 做过真实点击走查（见下）；**feature-5 新页面本轮未跑浏览器像素级点击**，
  其点击链路改由“SSR 全量模板表达式 + `test_handover.py` HTTP 用例 + verify_api.py 真实 HTTP/并发”共同保证。

<details><summary>基线 Playwright 走查记录（0-1 交付，历史记录）</summary>

- `npm run dev` 实际启动，`http://127.0.0.1:5180/` 返回页面且 `/api/health` 代理正常；
- 另用 Playwright + headless Chromium 做了**真实点击走查**（评测容器无 sudo，通过 `apt-get download`
  本地解包补齐 `libatk/libgbm/libdrm` 等依赖、放置文泉驿字体后执行），实测通过的交互链：
  调度员登录看到 1200m/石门坳 → 批准 A 生成 8 项清单 → 现场员登录并把 8 项全部逐项确认 →
  班组长登录且签到按钮由禁用变可用 → 签到后直接撤场被红色门禁拦截（列出 6 名在场人员）→
  一键清点退场 → 5 台设备逐台登记撤离 → 撤场成功并出现“等待复核员通车确认” →
  复核员通车核查正确识别联合组/阻塞；全程 **0 个 JS 运行时错误**，各页面截图已人工核对布局。
  走查还真实暴露并促使修复了两个问题：控制条目关系缺少稳定排序导致刷新后顺序漂移、
  新增重叠申请时旧粗粒度区段未删除而与新原子区段重叠显示（修复为拓扑细化时删除重建，
  并补齐外键 `ON DELETE SET NULL/CASCADE`）。

</details>

---

## 7. 目录结构

```
/workspace/101-feature-5
├── docker-compose.yml          # db + backend + frontend(nginx) 一键启动
├── .env.example
├── scripts/verify_api.py       # 50 项 HTTP 场景核验（纯标准库）
├── backend/
│   ├── Dockerfile  requirements.txt
│   ├── app/
│   │   ├── main.py  config.py  db.py  models.py  handover_models.py  security.py
│   │   ├── serializers.py  handover_seed.py  seed.py
│   │   ├── routers/            # auth/permits/field/crew/review/simulator/board
│   │   │                       # + handover（跨承包商分段交接 22 端点）
│   │   └── services/           # geometry(纯函数) / zones(引用对账) /
│   │                           # receipts(幂等+判旧) / planning / workflow /
│   │                           # handover(区间计算+签收锁+影响/撤场规则) /
│   │                           # handover_board(聚合) / hv_scenarios(剧本自检)
│   └── tests/                  # pytest 7 项
└── frontend/
    ├── Dockerfile  nginx.conf  vite.config.js
    ├── scripts/ui-ssr-smoke.mjs + ssr-entry.js
    └── src/
        ├── App.vue AppLayout.vue router.js store.js api.js toast.js
        ├── components/RoadDiagram.vue ChecklistPanel.vue CrewPanel.vue OpeningPanel.vue
        │                   # + HandoverChart.vue（四层范围/缺陷/接口 SVG）
        └── views/              # Login/Dashboard/Permits/PermitDetail/Field/Crew/Review/Simulator
                                # + HandoverBoard（现场交接页 /#/handover）
```
