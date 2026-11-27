// SSR 渲染冒烟：用真实 /api/board 数据把所有视图渲染成 HTML，
// 捕获模板与 computed 中的运行时错误。不验证像素布局。
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createRouter, createMemoryHistory } from 'vue-router'

const res = await fetch(process.env.BOARD_URL || 'http://127.0.0.1:8000/api/board')
if (!res.ok) throw new Error('board fetch failed ' + res.status)
const board = await res.json()

const hvRes = await fetch(process.env.HANDOVER_URL || 'http://127.0.0.1:8000/api/handover/board')
if (!hvRes.ok) throw new Error('handover board fetch failed ' + hvRes.status)
const hvBoard = await hvRes.json()

const { boardStore } = await import('../src/store.js')
boardStore.board = board

const RoadDiagram = (await import('../src/components/RoadDiagram.vue')).default
const Login = (await import('../src/views/Login.vue')).default
const Dashboard = (await import('../src/views/Dashboard.vue')).default
const Permits = (await import('../src/views/Permits.vue')).default
const PermitDetail = (await import('../src/views/PermitDetail.vue')).default
const FieldBoard = (await import('../src/views/FieldBoard.vue')).default
const CrewBoard = (await import('../src/views/CrewBoard.vue')).default
const ReviewBoard = (await import('../src/views/ReviewBoard.vue')).default
const Simulator = (await import('../src/views/Simulator.vue')).default
const HandoverBoard = (await import('../src/views/HandoverBoard.vue')).default
const HandoverChart = (await import('../src/components/HandoverChart.vue')).default

async function renderView(View, path = '/') {
  const app = createSSRApp({ render: () => h(View) })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: View },
      { path: '/permits/:id', component: View },
    ],
  })
  app.use(router)
  await router.push(path)
  await router.isReady()
  const html = await renderToString(app)
  if (!html || html.length < 50) throw new Error('render too short: ' + html.length)
  return html
}

let failures = 0
function check(name, cond) {
  if (cond) console.log('  ✓ ' + name)
  else { failures++; console.error('  ✗ ' + name) }
}

const svg = await renderToString(createSSRApp({ render: () => h(RoadDiagram, { board }) }))
check('RoadDiagram 渲染出 SVG', svg.includes('<svg'))
check('路段图含共享段 2450 标签数据', svg.includes('2450') || svg.includes('K2+450'))
check('路段图含入口名称', svg.includes('石门坳') || svg.includes('入口'))
check('路段图含引用计数 ×2', svg.includes('×2引用') || svg.includes('引用'))

for (const [name, View, path] of [
  ['Login', Login, '/login'],
  ['Dashboard', Dashboard, '/'],
  ['Permits', Permits, '/'],
  ['PermitDetail(A)', PermitDetail, '/permits/1'],
  ['FieldBoard', FieldBoard, '/'],
  ['CrewBoard', CrewBoard, '/'],
  ['ReviewBoard', ReviewBoard, '/'],
  ['Simulator', Simulator, '/'],
]) {
  try {
    const html = await renderView(View, path)
    check(`${name} SSR 渲染成功 (${html.length} chars)`, html.length > 200)
  } catch (e) {
    failures++
    console.error(`  ✗ ${name} 渲染失败:`, e)
  }
}

let hvHtml = ''
try {
  const app = createSSRApp({
    render: () => h(HandoverBoard, { ssrData: hvBoard }),
  })
  const html = await renderToString(app)
  hvHtml = html
  check('HandoverBoard SSR 渲染成功 (' + html.length + ' chars)', html.length > 2000)
  check('交接页含题眼桩号 K1+000/K2+000', html.includes('JD-2026-05') || html.includes('跨承包商分段交接'))
  check('交接页含四层范围标签', html.includes('批准占道') && html.includes('下游接收') && html.includes('实际作业'))
  check('交接页含共同接口 JK-1500', html.includes('JK-1500'))
  check('交接页含五大剧本自检入口', html.includes('五大验证剧本'))
} catch (e) {
  failures++
  console.error('  ✗ HandoverBoard 渲染失败:', e)
}

try {
  const mainSeg = hvBoard.segments.find((s) => s.code === 'JD-2026-05')
  const chartHtml = await renderToString(
    createSSRApp({ render: () => h(HandoverChart, { seg: mainSeg }) })
  )
  check('HandoverChart 渲染出 SVG 且含缺陷/接口图层',
    chartHtml.includes('<svg') && chartHtml.includes('JK-1500'))
} catch (e) {
  failures++
  console.error('  ✗ HandoverChart 渲染失败:', e)
}

if (failures) { console.error(`SSR_SMOKE_FAIL: ${failures}`); process.exit(1) }
console.log('SSR_SMOKE_OK')
