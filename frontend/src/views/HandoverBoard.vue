<template>
  <div>
    <!-- 顶部说明与操作 -->
    <div class="card">
      <div class="card-title">
        <div>
          <h3>🤝 跨承包商分段交接（基层 → 铺面 → 标线）</h3>
          <div class="sub">
            按<b>可独立验收的坐标区段</b>组织交接：已验收、下游已接收、允许开工与实际作业分别计算，
            不以工单关闭或面积比例代替具体区段。共同接口未形成双方合格结论前不得穿越。
          </div>
        </div>
        <div class="row">
          <button class="btn sm" @click="load(false)">刷新</button>
          <button class="btn sm amber" :disabled="running" @click="runScenarios">
            {{ running ? '剧本执行中…' : '🧪 五大验证剧本一键自检' }}
          </button>
        </div>
      </div>

      <div class="grid cols-4" v-if="data">
        <div class="kpi"><div class="v">{{ data.segments.length }}</div><div class="k">交接施工段</div></div>
        <div class="kpi"><div class="v" style="color:var(--red)">{{ fc.open_defects }}</div><div class="k">未闭缺陷（局部影响）</div></div>
        <div class="kpi"><div class="v" style="color:var(--amber)">{{ fc.open_work_cases }}</div><div class="k">待处置/停工工单</div></div>
        <div class="kpi"><div class="v" style="color:var(--purple)">{{ fc.demobilized_main }}/{{ fc.main_total }}</div><div class="k">主承包商已撤场</div></div>
      </div>

      <div v-if="errorBox" class="alert red" style="margin-top:12px">
        <div class="row">
          <b>⛔ {{ errorBox.title }}</b>
          <span class="tag red" v-if="errorBox.code">{{ errorBox.code }}</span>
          <span class="spacer"></span>
          <button class="btn sm ghost" @click="errorBox = null">关闭</button>
        </div>
        <BlockerDetail :d="errorBox.raw" />
      </div>
    </div>

    <!-- 剧本自检报告 -->
    <div class="card" v-if="report">
      <div class="card-title">
        <h3>🧪 验证剧本自检报告 <span class="tag" :class="report.all_ok ? 'green' : 'red'">
          {{ report.all_ok ? '全部符合预期' : '存在失败步骤' }}</span></h3>
        <span class="sub">每次执行都会新建带 scenario 标记的隔离施工段，不影响主演示数据</span>
      </div>
      <div class="scn-grid">
        <div v-for="s in report.scenarios" :key="s.key" class="scn" :class="s.ok ? 'ok' : 'bad'">
          <div class="scn-head">{{ s.ok ? '✅' : '❌' }} {{ s.title }}</div>
          <div v-for="(st, i) in s.steps" :key="i" class="scn-step" :class="st.ok ? 'ok' : 'bad'">
            {{ st.ok ? '✓' : '✗' }} {{ st.name }}
            <span class="muted" v-if="st.detail">（{{ st.detail }}）</span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="!data" class="card muted">交接数据加载中…（需后端 /api/handover/board）</div>

    <template v-else>
      <!-- 新建施工段 -->
      <div class="card">
        <div class="card-title"><h3>➕ 新建交接施工段 / 划分区段</h3>
          <span class="sub">坐标为沿虚构 G99-XN 道路的米制桩号；分界点用逗号分隔，如 1500</span></div>
        <div class="row" style="align-items:flex-end">
          <div class="field" style="min-width:220px"><label>名称</label>
            <input class="input" v-model="newSeg.name" placeholder="例：K1+000–K2+000 流水段" /></div>
          <div class="field" style="width:130px"><label>起点 m</label>
            <input class="input" type="number" v-model.number="newSeg.start_m" /></div>
          <div class="field" style="width:130px"><label>终点 m</label>
            <input class="input" type="number" v-model.number="newSeg.end_m" /></div>
          <div class="field" style="width:200px"><label>分界点（逗号分隔）</label>
            <input class="input" v-model="newSeg.boundariesText" placeholder="1500" /></div>
          <button class="btn primary" @click="createSegment">创建并批准初始占道</button>
        </div>
      </div>

      <!-- 每个施工段 -->
      <div class="card seg-card" v-for="seg in data.segments" :key="seg.id">
        <div class="card-title">
          <div>
            <h3>{{ seg.code }} · {{ seg.name }}
              <span class="tag blue">{{ seg.start_label }}–{{ seg.end_label }}（{{ seg.length_m }}m）</span>
              <span class="tag green" v-if="seg.status === 'completed'">已最终验收</span>
              <span class="tag amber" v-else>推进中</span>
              <span class="tag purple" v-if="seg.demo_tag === 'main'">题眼主演示</span>
            </h3>
          </div>
          <div class="row">
            <button class="btn sm success" v-if="!seg.final_acceptance" @click="finalAccept(seg)">最终验收</button>
            <span class="tag green" v-else>最终验收 {{ seg.final_acceptance.code }}</span>
          </div>
        </div>

        <!-- 整段 vs 分段对比 -->
        <div class="cmp">
          <div><b>交接组织对比：</b></div>
          <div class="cmp-item">分段方式：<b class="mono">{{ seg.comparison.first_ready_at || '—' }}</b> 西半即可先接收，
            共 <b>{{ seg.comparison.segmented_handovers }}</b> 张交接单</div>
          <div class="cmp-item">整段方式：须等到 <b class="mono">{{ seg.comparison.whole_ready_at || '—' }}</b> 全部合格，
            仅 <b>{{ seg.comparison.whole_handovers }}</b> 张交接单</div>
          <div class="muted small">{{ seg.comparison.note }}</div>
        </div>

        <HandoverChart :seg="seg" />

        <div class="grid cols-2" style="margin-top:14px">
          <!-- 交接单与签收 -->
          <div class="sub-card">
            <h4>📄 交接单与接收签收</h4>
            <div class="row" style="margin-bottom:8px">
              <select class="input" style="width:auto" v-model="form(seg).lotId">
                <option :value="null">整段 {{ seg.start_m }}–{{ seg.end_m }}</option>
                <option v-for="l in seg.lots" :key="l.id" :value="l.id">{{ l.code }} {{ l.name }}</option>
              </select>
              <select class="input" style="width:230px" v-model="form(seg).hoToCid">
                <option value="">默认铺面主承包商</option>
                <option v-for="c in paveContractors" :key="c.id" :value="c.id">{{ c.name }}</option>
              </select>
              <button class="btn sm primary" @click="createHo(seg, 'segmented')">发起分段交接</button>
              <button class="btn sm" @click="createHo(seg, 'whole')">发起整段交接</button>
            </div>

            <div v-for="ho in seg.handovers" :key="ho.id" class="ho" :class="ho.status">
              <div class="row">
                <b>{{ ho.code }}</b>
                <span class="tag" :class="hoStatusClass(ho.status)">{{ hoStatusLabel(ho.status) }}</span>
                <span class="tag blue">{{ ho.mode === 'whole' ? '整段' : '分段' }}</span>
                <span class="muted small">{{ ho.from_trade_label }} → {{ ho.to_trade_label }}</span>
                <span class="muted small mono">{{ ho.start_label }}–{{ ho.end_label }}</span>
                <span class="spacer"></span>
                <button v-if="ho.status === 'submitted'" class="btn sm success" @click="signHo(ho)">
                  接收方核对并签收
                </button>
              </div>
              <div class="small muted">移交：{{ ho.from_contractor || '—' }} ／ 接收：{{ ho.to_contractor }}</div>
              <div class="alert red" v-if="ho.status === 'blocked'">⛔ {{ ho.block_reason }}</div>
              <BlockerDetail v-if="ho.blockers && !ho.blockers.can_sign" :d="{ blockers: ho.blockers }" />
              <div class="small green" v-if="ho.status === 'signed'">
                ✓ {{ ho.sign_note || '已签收' }}（{{ ho.signed_at }}）
              </div>
              <div class="small muted" v-if="ho.status === 'cancelled'">{{ ho.block_reason }}</div>
            </div>
            <div v-if="!seg.handovers.length" class="muted small">尚无交接单。</div>
          </div>

          <!-- 共同接口 -->
          <div class="sub-card">
            <h4>🔗 共同接口检查结论（双方）</h4>
            <div class="row" style="margin-bottom:8px">
              <input class="input" style="width:110px" type="number" v-model.number="form(seg).ifaceChain" placeholder="桩号m" />
              <input class="input" style="width:200px" v-model="form(seg).ifaceName" placeholder="接口名称" />
              <button class="btn sm primary" @click="addInterface(seg)">登记共同接口</button>
            </div>
            <div v-for="ip in seg.interfaces" :key="ip.id" class="iface">
              <div class="row">
                <b>{{ ip.code }}</b>
                <span>{{ ip.name }}</span>
                <span class="tag" :class="ip.status === 'passed' ? 'green' : ip.status === 'failed' ? 'red' : 'amber'">
                  {{ ip.status === 'passed' ? '双方合格' : ip.status === 'failed' ? '不合格' : '结论未齐' }}
                </span>
                <span class="muted small mono">{{ ip.chainage_label }}（影响条带 ±{{ ip.influence_m }}m）</span>
              </div>
              <div v-for="c in ip.conclusions" :key="c.id" class="small conclusion">
                <span class="tag" :class="c.result === 'pass' ? 'green' : 'red'">
                  {{ c.side === 'a' ? '甲方' : '乙方' }}·{{ c.result === 'pass' ? '合格' : '不合格' }}
                </span>
                {{ c.party_name || c.contractor || '—' }} {{ c.inspector_name ? '/ ' + c.inspector_name : '' }}：{{ c.note }}
              </div>
              <div class="row" style="margin-top:6px">
                <select class="input" style="width:90px" v-model="cform(ip).side">
                  <option value="a">甲方 a</option><option value="b">乙方 b</option>
                </select>
                <select class="input" style="width:100px" v-model="cform(ip).result">
                  <option value="pass">合格</option><option value="fail">不合格</option>
                </select>
                <input class="input" style="width:170px" v-model="cform(ip).partyName" placeholder="单位/方名" />
                <input class="input" style="flex:1;min-width:160px" v-model="cform(ip).note" placeholder="检查结论说明" />
                <button class="btn sm" @click="addConclusion(ip)">提交结论</button>
              </div>
            </div>
            <div v-if="!seg.interfaces.length" class="muted small">尚无共同接口；分段接缝/工序交接面必须留双方结论。</div>
          </div>

          <!-- 报验与检验 -->
          <div class="sub-card">
            <h4>🧪 承包商报验：完成范围 + 检验 + 资料</h4>
            <div class="row" style="margin-bottom:8px">
              <select class="input" style="width:150px" v-model="form(seg).compTrade">
                <option value="base">基层</option><option value="pave">铺面</option><option value="mark">标线</option>
              </select>
              <select class="input" style="width:210px" v-model="form(seg).lotId">
                <option :value="null">整段范围</option>
                <option v-for="l in seg.lots" :key="l.id" :value="l.id">{{ l.code }} {{ l.name }}</option>
              </select>
              <button class="btn sm primary" @click="submitCompletion(seg, 'full')">带齐必需检验/资料报验</button>
              <button class="btn sm amber" @click="submitCompletion(seg, 'missing')">故意缺一份检验报验</button>
            </div>

            <div v-for="c in seg.completions" :key="c.id" class="comp">
              <div class="row">
                <b>{{ c.code }}</b>
                <span class="tag blue">{{ c.trade_label }}</span>
                <span class="muted small mono">{{ c.range_label }}</span>
                <span class="tag amber" v-if="c.disposition === 'late'">迟到记录·不应用</span>
                <span class="spacer"></span>
                <span class="muted small">{{ c.completed_at }}</span>
              </div>
              <div class="small" v-if="c.late_reason">⚠️ {{ c.late_reason }}</div>
              <div class="pill-list" style="margin:5px 0">
                <span v-for="i in c.inspections" :key="i.id" class="tag"
                      :class="inspClass(i)">
                  {{ i.kind_label }} {{ i.result === 'pass' ? '合格' : '不合格' }}
                  <template v-if="i.status === 'withdrawn'">·已撤回 v{{ i.version }}</template>
                  <template v-else-if="i.status === 'ignored'">·ignored</template>
                  <template v-else>·v{{ i.version }}</template>
                  <a v-if="i.status === 'valid'" class="withdraw-x"
                     @click="withdraw(i)"> 撤回</a>
                </span>
                <span v-for="m in c.materials" :key="m.id" class="tag">📎 {{ m.name }}</span>
              </div>
            </div>

            <!-- 后补检验 -->
            <ExtraInspectionForm :seg="seg" :meta="data.meta" @done="load" @error="showError" />
          </div>

          <!-- 实际作业 + 跨界授权 -->
          <div class="sub-card">
            <h4>🚜 实际作业范围（事实只增不减）</h4>
            <div class="row" style="margin-bottom:8px">
              <select class="input" style="width:120px" v-model="form(seg).actualTrade">
                <option value="pave">铺面</option><option value="mark">标线</option>
              </select>
              <input class="input" style="width:120px" type="number" v-model.number="form(seg).actualS" placeholder="起m" />
              <input class="input" style="width:120px" type="number" v-model.number="form(seg).actualE" placeholder="止m" />
              <button class="btn sm primary" @click="addActual(seg)">登记实际作业</button>
            </div>
            <div v-for="w in seg.actual_works" :key="w.id" class="small actual-line">
              🚧 <b>{{ w.trade_label }}</b> {{ w.contractor }}
              <span class="mono">{{ w.range_label }}</span>
              <span class="muted">{{ w.worked_at }}</span> <span>{{ w.note }}</span>
            </div>
            <div v-if="!seg.actual_works.length" class="muted small">尚无实际作业记录。</div>

            <div class="divider"></div>
            <h4 class="small">批准新增占道范围（跨界施工前置）</h4>
            <div class="row">
              <input class="input" style="width:120px" type="number" v-model.number="form(seg).grantS" />
              <input class="input" style="width:120px" type="number" v-model.number="form(seg).grantE" />
              <input class="input" style="width:220px" v-model="form(seg).grantReason" />
              <button class="btn sm" @click="addGrant(seg)">批准新增范围</button>
            </div>
          </div>

          <!-- 边界更正 -->
          <div class="sub-card">
            <h4>📐 分段边界更正</h4>
            <div class="row">
              <select class="input" style="width:170px" v-model="form(seg).corrOld">
                <option value="">选择原公共边界</option>
                <option v-for="b in boundaries(seg)" :key="b" :value="b">{{ chain(b) }}</option>
              </select>
              <input class="input" style="width:130px" type="number" v-model.number="form(seg).corrNew" placeholder="新边界m" />
              <input class="input" style="flex:1;min-width:180px" v-model="form(seg).corrReason" />
              <label class="small row" style="gap:4px">
                <input type="checkbox" v-model="form(seg).corrConfirm" /> 确认跨条带责任变更
              </label>
              <button class="btn sm amber" @click="correctBoundary(seg)">更正边界</button>
            </div>
            <div v-for="c in seg.corrections" :key="c.id" class="small corr-line">
              📐 {{ c.old_label }} → {{ c.new_label }}（{{ c.reason }}）
              <span class="tag purple" v-if="c.responsibility_confirmed">已确认责任变更</span>
              <span class="muted">{{ c.operator_name }} {{ c.created_at }}</span>
            </div>
            <div class="divider"></div>
            <h4 class="small">📝 主动责任变更登记</h4>
            <div class="row">
              <select class="input" style="width:110px" v-model="form(seg).rcTrade">
                <option value="base">基层</option><option value="pave">铺面</option><option value="mark">标线</option>
              </select>
              <select class="input" style="width:200px" v-model="form(seg).rcCid">
                <option value="">选择承接承包商</option>
                <option v-for="c in data.contractors.filter(x=>x.trade===form(seg).rcTrade)"
                        :key="c.id" :value="c.id">{{ c.name }}</option>
              </select>
              <input class="input" style="width:100px" type="number" v-model.number="form(seg).rcS" placeholder="起m" />
              <input class="input" style="width:100px" type="number" v-model.number="form(seg).rcE" placeholder="止m" />
            </div>
            <div class="row" style="margin-top:6px">
              <input class="input" style="flex:1;min-width:200px" v-model="form(seg).rcReason"
                     placeholder="责任变更原因，如：原单位设备故障，剩余区段改由另一项目部承接" />
              <button class="btn sm amber" @click="responsibilityChange(seg)">登记责任变更</button>
            </div>
          </div>

          <!-- 缺陷与停续工 -->
          <div class="sub-card">
            <h4>⚠️ 未闭缺陷、影响与停/续工处置</h4>
            <div class="row" style="margin-bottom:8px">
              <input class="input" style="flex:1;min-width:180px" v-model="form(seg).defectTitle" placeholder="缺陷标题，如：接口粘接失效" />
              <input class="input" style="width:110px" type="number" v-model.number="form(seg).defectS" />
              <input class="input" style="width:110px" type="number" v-model.number="form(seg).defectE" />
              <button class="btn sm danger" @click="addDefect(seg)">登记缺陷</button>
            </div>
            <div v-for="d in seg.defects" :key="d.id" class="defect" :class="d.status">
              <div class="row">
                <b>{{ d.code }}</b>
                <span class="tag" :class="d.severity === 'major' ? 'red' : 'amber'">{{ d.severity === 'major' ? '严重' : '一般' }}</span>
                <span class="tag" :class="d.status === 'open' ? 'red' : 'green'">{{ d.status === 'open' ? '未闭' : '已闭环' }}</span>
                <span>{{ d.title }}</span>
                <span class="muted small mono">{{ d.range_label }}</span>
                <span class="spacer"></span>
                <button v-if="d.status === 'open'" class="btn sm success" @click="closeDefect(d)">缺陷复检闭环</button>
              </div>
              <div v-for="im in d.impacts" :key="im.id" class="small impact-line">
                影响 → <b>{{ im.trade_label }}</b> <span class="mono">[{{ im.range[0] }},{{ im.range[1] }}]</span>：{{ im.reason }}
              </div>
              <div v-for="w in d.work_cases" :key="w.id" class="workcase">
                <span class="tag" :class="w.status === 'pending' ? 'amber' : w.status === 'stopped' ? 'red' : 'green'">
                  {{ w.code }} {{ w.status === 'pending' ? '待处置' : w.status === 'stopped' ? '停工中' : '已批准续工' }}
                </span>
                <span class="small mono">[{{ w.range[0] }},{{ w.range[1] }}]</span>
                <span class="small muted" v-if="w.decision_note">{{ w.decision_note }}</span>
                <span class="spacer"></span>
                <button v-if="w.status !== 'stopped'" class="btn sm danger" @click="decide(w, 'stop')">下停工令</button>
                <button v-if="w.status !== 'continue'" class="btn sm success" @click="decide(w, 'continue')">评估后续工</button>
              </div>
            </div>
            <div v-if="!seg.defects.length" class="muted small">暂无缺陷。新缺陷只阻挡有依赖的区段与接口，不冻结全项目。</div>
          </div>
        </div>
      </div>

      <!-- 承包商撤场条件 -->
      <div class="card">
        <div class="card-title"><h3>🏁 承包商撤场条件核对</h3>
          <span class="sub">未闭缺陷、未交接完成范围、未处置停工令或资料缺失都会阻止撤场</span></div>
        <div class="grid cols-3">
          <div v-for="c in data.contractors" :key="c.id" class="contractor">
            <div class="row">
              <b>{{ c.name }}</b>
              <span class="tag blue">{{ c.trade_label }}</span>
              <span class="tag green" v-if="c.status === 'demobilized'">已撤场</span>
            </div>
            <div class="small muted">账号 {{ c.account_username || '—' }} ／ {{ c.leader_name }} {{ c.phone }}</div>
            <div v-if="c.demob_precheck?.can_demobilize" class="alert green" style="margin:6px 0">✓ 撤场条件满足</div>
            <div v-for="(bl, i) in (c.demob_precheck?.blockers || [])" :key="i" class="alert red" style="margin:6px 0">
              <b>{{ bl.message }}</b>
              <ul><li v-for="(it, j) in bl.items || []" :key="j" class="mono small">{{ blockerItem(it) }}</li></ul>
            </div>
            <button class="btn sm" :disabled="c.status === 'demobilized'" @click="demob(c)">登记撤场</button>
          </div>
        </div>
      </div>

      <!-- 责任台账 -->
      <div class="card">
        <div class="card-title"><h3>📜 责任变更台账（只追加）</h3></div>
        <table class="tbl">
          <thead><tr><th>时间</th><th>类型</th><th>工序</th><th>责任单位</th><th>范围</th><th>记录 / 操作人</th></tr></thead>
          <tbody>
            <tr v-for="e in data.events" :key="e.id">
              <td class="small mono">{{ e.created_at }}</td>
              <td><span class="tag purple">{{ eventLabel(e.event_kind) }}</span></td>
              <td>{{ e.trade_label }}</td>
              <td>{{ e.contractor || '—' }}</td>
              <td class="mono small">{{ e.range ? e.range[0] + '–' + e.range[1] : '—' }}</td>
              <td class="small">{{ e.detail }}<div class="muted" v-if="e.operator_name">操作：{{ e.operator_name }}</div></td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, h, onMounted, onUnmounted, reactive, ref } from 'vue'
import api, { errText } from '../api.js'
import { toast } from '../toast.js'
import HandoverChart from '../components/HandoverChart.vue'

const props = defineProps({ ssrData: { type: Object, default: null } })

const data = ref(props.ssrData)
const report = ref(null)
const running = ref(false)
const errorBox = ref(null)
const F = reactive({})
const CF = reactive({})
let timer = null

const newSeg = reactive({ name: '新建跨承包商交接段', start_m: 300, end_m: 700, boundariesText: '500' })

const fc = computed(() => data.value?.final_conditions || {})
const paveContractors = computed(() => (data.value?.contractors || []).filter((c) => c.trade === 'pave'))

async function load(silent = true) {
  try {
    const { data: d } = await api.get('/api/handover/board')
    data.value = d
  } catch (e) {
    if (!silent) showError(e, '加载交接看板失败')
  }
}
onMounted(() => {
  if (!props.ssrData) load(false)
  timer = setInterval(() => load(true), 5000)
})
onUnmounted(() => timer && clearInterval(timer))

function showError(e, title) {
  const d = e?.response?.data?.detail
  if (d && typeof d === 'object') errorBox.value = { title: d.message || title || errText(e), code: d.code, raw: d }
  else errorBox.value = { title: (typeof d === 'string' && d) || title || errText(e), code: '', raw: null }
}

async function call(fn, okMsg) {
  errorBox.value = null
  try {
    const r = await fn()
    if (okMsg) toast(okMsg, 'success')
    await load()
    return r
  } catch (e) {
    showError(e)
    await load()
    throw e
  }
}

function form(seg) {
  if (!F[seg.id]) {
    const b0 = boundaries(seg)[0] ?? null
    F[seg.id] = {
      lotId: seg.lots?.[0]?.id ?? null,
      compTrade: 'base',
      hoToCid: '',
      actualTrade: 'pave',
      actualS: seg.start_m + 20,
      actualE: Math.min(seg.start_m + 80, seg.end_m),
      ifaceChain: b0 ?? seg.start_m + Math.round((seg.end_m - seg.start_m) / 2),
      ifaceName: '分段共同接口',
      corrOld: b0 === null ? '' : b0,
      corrNew: b0 !== null ? b0 + 20 : null,
      corrReason: '现场复测更正分段边界',
      corrConfirm: false,
      defectTitle: '',
      defectS: seg.start_m,
      defectE: seg.start_m + 30,
      defectTrade: 'base',
      grantS: seg.end_m,
      grantE: seg.end_m + 100,
      grantReason: '跨界施工前新增占道范围',
      rcTrade: 'pave',
      rcCid: '',
      rcS: seg.start_m,
      rcE: seg.end_m,
      rcReason: '',
    }
  }
  return F[seg.id]
}
function cform(ip) {
  if (!CF[ip.id]) CF[ip.id] = { side: 'b', result: 'pass', partyName: '', inspector: '', note: '' }
  return CF[ip.id]
}
function boundaries(seg) {
  const out = []
  for (let i = 0; i < seg.lots.length - 1; i++) {
    if (seg.lots[i].end_m === seg.lots[i + 1].start_m) out.push(seg.lots[i].end_m)
  }
  return out
}
function chain(m) { return `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}` }

async function runScenarios() {
  running.value = true
  try {
    const { data: d } = await api.post('/api/handover/scenarios/run', {})
    report.value = d
    toast(d.all_ok ? '六大剧本全部符合预期' : '有剧本步骤失败', d.all_ok ? 'success' : 'error')
    await load()
  } catch (e) {
    showError(e, '剧本自检执行失败')
  } finally {
    running.value = false
  }
}

async function createSegment() {
  const boundaries = String(newSeg.boundariesText || '')
    .split(/[,，]/).map((s) => parseInt(s.trim(), 10)).filter((n) => Number.isFinite(n))
  await call(() => api.post('/api/handover/segments', {
    name: newSeg.name, start_m: newSeg.start_m, end_m: newSeg.end_m, boundaries,
  }), '施工段已创建并批准初始占道')
}

async function submitCompletion(seg, kind) {
  const f = form(seg)
  const trade = f.compTrade
  const reqs = data.value.meta.required_inspections[trade] || []
  const mats = data.value.meta.required_materials[trade] || []
  const inspections = reqs
    .filter((_, i) => !(kind === 'missing' && i === reqs.length - 1))
    .map((r, i) => ({ kind: r.kind, report_no: `UI-${r.kind}-${Date.now()}-${i}` }))
  const materials = kind === 'missing' ? mats.map((name) => ({ name })) : mats.map((name) => ({ name }))
  try {
    await call(() => api.post('/api/handover/completions', {
      segment_id: seg.id, lot_id: f.lotId, trade, inspections, materials,
      note: kind === 'missing' ? '故意少一份检验，验证签收门禁' : '现场资料齐全',
    }), kind === 'missing' ? '已提交（缺一份检验），签收应被拦截' : '完成范围包已提交')
  } catch { /* errorBox shown */ }
}

async function createHo(seg, mode) {
  const f = form(seg)
  try {
    await call(() => api.post('/api/handover/handovers', {
      segment_id: seg.id,
      lot_id: mode === 'whole' ? null : f.lotId,
      mode,
      to_contractor_id: f.hoToCid ? Number(f.hoToCid) : null,
    }), '交接单已发起，等待接收方核对签收')
  } catch { /* shown */ }
}

async function signHo(ho) {
  try {
    await call(() => api.post(`/api/handover/handovers/${ho.id}/sign`, { sign_note: '接收方核对可施工条件无误' }), '签收成功，责任与作业面转移')
  } catch { /* shown */ }
}

async function withdraw(insp) {
  const reason = window.prompt('撤回该检验结论的原因（撤回会阻止引用它的旧签收）：', '检测数据复核中，结论暂撤回')
  if (reason === null) return
  try {
    await call(() => api.post(`/api/handover/inspections/${insp.id}/withdraw`, { reason }), '检验结论已撤回，并按是否已施工生成影响处置')
  } catch { /* shown */ }
}

async function addInterface(seg) {
  const f = form(seg)
  const b = boundaries(seg)
  let left = null; let right = null
  for (const l of seg.lots) {
    if (l.end_m === f.ifaceChain && b.includes(l.end_m)) left = l.id
    if (l.start_m === f.ifaceChain && b.includes(l.start_m)) right = l.id
  }
  try {
    await call(() => api.post('/api/handover/interfaces', {
      segment_id: seg.id, chainage_m: Number(f.ifaceChain), name: f.ifaceName || '共同接口',
      lot_left_id: left, lot_right_id: right,
    }), '接口已登记')
  } catch { /* shown */ }
}

async function addConclusion(ip) {
  const c = cform(ip)
  try {
    await call(() => api.post(`/api/handover/interfaces/${ip.id}/conclusions`, { ...c }), '接口结论已提交')
  } catch { /* shown */ }
}

async function addActual(seg) {
  const f = form(seg)
  try {
    await call(() => api.post('/api/handover/actual-works', {
      segment_id: seg.id, trade: f.actualTrade,
      start_m: Number(f.actualS), end_m: Number(f.actualE), note: '现场实际作业',
    }), '实际作业范围已登记')
  } catch { /* shown */ }
}

async function addGrant(seg) {
  const f = form(seg)
  try {
    await call(() => api.post('/api/handover/grants', {
      segment_id: seg.id, road_id: seg.road_id,
      start_m: Number(f.grantS), end_m: Number(f.grantE), reason: f.grantReason,
    }), '新增占道范围已批准')
  } catch { /* shown */ }
}

async function correctBoundary(seg) {
  const f = form(seg)
  try {
    await call(() => api.post(`/api/handover/segments/${seg.id}/correct-boundary`, {
      old_boundary_m: f.corrOld === '' ? null : Number(f.corrOld),
      new_boundary_m: Number(f.corrNew), reason: f.corrReason,
      confirm_responsibility_change: f.corrConfirm,
    }), '边界已更正并留痕')
  } catch { /* shown */ }
}

async function responsibilityChange(seg) {
  const f = form(seg)
  if (!f.rcCid) { toast('请选择承接承包商', 'error'); return }
  if (!f.rcReason) { toast('请填写责任变更原因', 'error'); return }
  try {
    await call(() => api.post('/api/handover/responsibility-change', {
      segment_id: seg.id, trade: f.rcTrade, contractor_id: Number(f.rcCid),
      start_m: Number(f.rcS), end_m: Number(f.rcE), reason: f.rcReason,
    }), '责任变更已登记入台账')
    f.rcReason = ''
  } catch { /* shown */ }
}

async function addDefect(seg) {
  const f = form(seg)
  if (!f.defectTitle) { toast('请填写缺陷标题', 'error'); return }
  try {
    await call(() => api.post('/api/handover/defects', {
      segment_id: seg.id, title: f.defectTitle, trade: f.defectTrade,
      start_m: Number(f.defectS), end_m: Number(f.defectE),
    }), '缺陷已登记，影响范围已计算')
    f.defectTitle = ''
  } catch { /* shown */ }
}

async function closeDefect(d) {
  try { await call(() => api.post(`/api/handover/defects/${d.id}/close`, { close_note: '返工复检合格' }), '缺陷已闭环') } catch { /* */ }
}
async function decide(w, decision) {
  try {
    await call(() => api.post(`/api/handover/work-cases/${w.id}/decide`, {
      decision, note: decision === 'stop' ? '停工处置' : '评估通过，附条件续工',
    }), decision === 'stop' ? '已下停工令' : '已批准续工')
  } catch { /* */ }
}
async function finalAccept(seg) {
  try { await call(() => api.post(`/api/handover/segments/${seg.id}/final-acceptance`, { note: '全链资料齐全，最终验收' }), '最终验收通过') } catch { /* */ }
}
async function demob(c) {
  try { await call(() => api.post('/api/handover/demobilizations', { contractor_id: c.id, note: '撤场条件清结' }), `${c.name} 已登记撤场`) } catch { /* */ }
}

function hoStatusLabel(s) {
  return { submitted: '待签收', signed: '已签收', blocked: '检验撤回阻断', cancelled: '边界更正作废' }[s] || s
}
function hoStatusClass(s) {
  return { submitted: 'amber', signed: 'green', blocked: 'red', cancelled: '' }[s] || ''
}
function inspClass(i) {
  if (i.status === 'withdrawn' || i.status === 'ignored') return 'red'
  return i.result === 'pass' ? 'green' : 'red'
}
function eventLabel(k) {
  return {
    assign: '指派', handover_submit: '交接发起', handover: '交接签收',
    correction: '边界/责任更正', change: '责任变更', final_accept: '最终验收',
    demobilization: '撤场',
  }[k] || k
}
function blockerItem(it) {
  if (!it) return ''
  if (it.code && it.title) return `${it.code} ${it.title}`
  if (it.name) return it.name
  if (it.range) return `区间 ${it.range[0]}–${it.range[1]}`
  return JSON.stringify(it)
}

// 结构化阻塞明细（内联函数式小组件，避免再开文件）
const BlockerDetail = (props2) => {
  const d = props2.d
  if (!d) return null
  const b = d.blockers || d
  const items = []
  for (const x of b.withdrawn || []) items.push(`检验结论 ${x.report_no || x.inspection_id} 已撤回/版本变更，旧签收被阻止，请重新发起交接`)
  for (const x of b.missing_inspections || []) items.push(`${x.label} 缺失，未覆盖区间 ${(x.gaps || []).map((g) => g[0] + '–' + g[1]).join('，')}`)
  for (const x of b.interfaces || []) items.push(x.message)
  for (const x of b.defects || []) items.push(x.message)
  for (const x of b.overlaps || []) items.push(x.message)
  for (const x of b.reasons || []) items.push(x.message + ' ' + (x.ranges || []).map((g) => g[0] + '–' + g[1]).join('，'))
  for (const x of b.interface_blocks || []) items.push(x.message)
  if (Array.isArray(b.outside) && b.outside.length) items.push('超出批准占道范围：' + b.outside.map((g) => g[0] + '–' + g[1]).join('，') + '；须先批准新增范围')
  if (!items.length && b.message && b.code) items.push(b.message)
  return h('ul', { class: 'blocker-list' }, items.map((t) => h('li', t)))
}
BlockerDetail.props = ['d']

// 后补检验小表单
const ExtraInspectionForm = {
  props: ['seg', 'meta'],
  emits: ['done', 'error'],
  setup(p, { emit }) {
    const trade = ref('base')
    const kind = ref('deflection')
    const reportNo = ref('')
    const kinds = computed(() => p.meta?.required_inspections?.[trade.value] || [])
    async function add() {
      try {
        await api.post('/api/handover/inspections', {
          segment_id: p.seg.id, trade: trade.value, kind: kind.value,
          report_no: reportNo.value || `BC-${Date.now()}`,
        })
        toast('检验已补登', 'success')
        reportNo.value = ''
        emit('done')
      } catch (e) { emit('error', e, '补登检验失败') }
    }
    return () => h('div', { class: 'row', style: 'margin-top:8px' }, [
      h('select', { class: 'input', style: 'width:120px', value: trade.value,
        onChange: (e) => { trade.value = e.target.value; kind.value = kinds.value[0]?.kind || '' } },
        [['base', '基层'], ['pave', '铺面'], ['mark', '标线']].map(([v, l]) => h('option', { value: v }, l))),
      h('select', { class: 'input', style: 'width:180px', value: kind.value,
        onChange: (e) => (kind.value = e.target.value) },
        kinds.value.map((k) => h('option', { value: k.kind }, k.label))),
      h('input', { class: 'input', style: 'width:170px', placeholder: '报告编号',
        value: reportNo.value, onInput: (e) => (reportNo.value = e.target.value) }),
      h('button', { class: 'btn sm', onClick: add }, '补登检验结论'),
    ])
  },
}
</script>

<style scoped>
.seg-card { border-left: 4px solid #1d4ed8; }
.cmp { background: #f8fafc; border: 1px solid var(--line); border-radius: 10px; padding: 10px 14px; margin-bottom: 12px; }
.cmp-item { font-size: 13px; margin: 2px 0; }
.sub-card { border: 1px solid var(--line); border-radius: 12px; padding: 13px 15px; background: #fff; }
.sub-card h4 { font-size: 14px; margin: 0 0 9px; }
.ho, .iface, .comp, .defect { border: 1px solid var(--line); border-radius: 10px; padding: 9px 11px; margin-bottom: 8px; background: #fcfdff; }
.ho.signed { border-color: #bbf7d0; background: #f0fdf4; }
.ho.blocked { border-color: #fecaca; background: #fef2f2; }
.ho.cancelled { opacity: .7; background: #f8fafc; }
.iface { background: #fffdf5; }
.conclusion { margin-top: 5px; }
.withdraw-x { color: var(--red); cursor: pointer; text-decoration: underline; margin-left: 4px; }
.actual-line, .corr-line, .impact-line { padding: 3px 0; }
.workcase { display: flex; align-items: center; gap: 8px; padding: 6px 8px; margin-top: 5px; background: #fff7ed; border-radius: 8px; flex-wrap: wrap; }
.defect.closed { opacity: .72; background: #f0fdf4; }
.contractor { border: 1px solid var(--line); border-radius: 12px; padding: 13px; background: #fcfdff; }
.scn-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); gap: 10px; }
.scn { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
.scn.ok { border-color: #bbf7d0; background: #f0fdf4; }
.scn.bad { border-color: #fecaca; background: #fef2f2; }
.scn-head { font-weight: 700; margin-bottom: 6px; }
.scn-step { font-size: 12.5px; padding: 2px 0; color: #7f1d1d; }
.scn-step.ok { color: #14532d; }
.blocker-list { margin: 6px 0 0; padding-left: 18px; }
.blocker-list li { margin: 2px 0; }
</style>
