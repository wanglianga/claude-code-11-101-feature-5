<template>
  <div class="hv-chart svg-wrap">
    <svg :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`${seg.code} 四层范围图`">
      <defs>
        <pattern id="hv-hatch" width="8" height="8" patternTransform="rotate(45)"
                 patternUnits="userSpaceOnUse">
          <rect width="8" height="8" fill="rgba(185,28,28,0.08)" />
          <line x1="0" y1="0" x2="0" y2="8" stroke="rgba(185,28,28,0.45)" stroke-width="2" />
        </pattern>
      </defs>

      <!-- 区段分界 -->
      <g v-for="l in seg.lots" :key="'lot-' + l.id">
        <line :x1="x(l.end_m)" :x2="x(l.end_m)" :y1="top - 6" :y2="bodyBottom"
              stroke="#cbd5e1" stroke-width="1" stroke-dasharray="4 4" />
        <text :x="(x(l.start_m) + x(l.end_m)) / 2" :y="14" text-anchor="middle"
              font-size="11" fill="#475569" font-weight="700">{{ l.code }}</text>
      </g>

      <!-- 坐标轴 -->
      <g>
        <line :x1="labelW" :x2="W - padR" :y1="axisY" :y2="axisY" stroke="#94a3b8" />
        <g v-for="t in ticks" :key="'tick-' + t.m">
          <line :x1="x(t.m)" :x2="x(t.m)" :y1="axisY" :y2="axisY + 5" stroke="#94a3b8" />
          <text :x="x(t.m)" :y="axisY + 17" text-anchor="middle" font-size="10.5"
                fill="#64748b" class="mono">{{ t.label }}</text>
        </g>
      </g>

      <!-- 行标签与条带 -->
      <g v-for="(row, idx) in rows" :key="row.key">
        <text :x="labelW - 10" :y="rowY(idx) + barH / 2 + 4" text-anchor="end"
              font-size="11.5" fill="#334155" font-weight="600">{{ row.label }}</text>
        <rect :x="labelW" :y="rowY(idx)" :width="plotW" :height="barH" rx="5"
              fill="#f1f5f9" />
        <rect v-for="(rg, i) in (seg.lanes[row.key] || [])" :key="row.key + i"
              :x="x(rg.start)" :y="rowY(idx)"
              :width="Math.max(2, x(rg.end) - x(rg.start))" :height="barH" rx="5"
              :fill="row.color">
          <title>{{ row.label }} {{ rg.start_label }}–{{ rg.end_label }}（{{ rg.length }}m）</title>
        </rect>
        <template v-for="(rg, i) in (seg.lanes[row.key] || [])" :key="'t' + row.key + i">
          <text v-if="x(rg.end) - x(rg.start) > 54"
                :x="x(rg.start) + 6" :y="rowY(idx) + barH / 2 + 4" font-size="10.5"
                fill="#fff" font-weight="700">{{ rg.length }}m</text>
        </template>
      </g>

      <!-- 未闭缺陷影响条带（贯穿所有行） -->
      <g v-for="d in openDefects" :key="'def-' + d.id">
        <rect :x="x(d.range[0])" :y="top - 4"
              :width="Math.max(3, x(d.range[1]) - x(d.range[0]))"
              :height="bodyBottom - top + 4" fill="url(#hv-hatch)"
              stroke="#b91c1c" stroke-width="1" stroke-dasharray="3 2" rx="4">
          <title>未闭缺陷 {{ d.code }}：{{ d.title }}（{{ d.range_label }}）</title>
        </rect>
        <text :x="x(d.range[0]) + 3" :y="top + 10" font-size="10" fill="#991b1b"
              font-weight="800">{{ d.code }}</text>
      </g>

      <!-- 共同接口桩号 -->
      <g v-for="ip in seg.interfaces" :key="'ip-' + ip.id">
        <line :x1="x(ip.chainage_m)" :x2="x(ip.chainage_m)" :y1="top - 8"
              :y2="bodyBottom + 4" :stroke="ipColor(ip.status)" stroke-width="2"
              :stroke-dasharray="ip.status === 'passed' ? '0' : '6 3'" />
        <path :d="triangle(x(ip.chainage_m), top - 12)" :fill="ipColor(ip.status)" />
        <text :x="x(ip.chainage_m)" :y="bodyBottom + 18" text-anchor="middle"
              font-size="10.5" :fill="ipColor(ip.status)" font-weight="800">
          {{ ip.code }}·{{ ipStatusLabel(ip.status) }}
        </text>
        <title>{{ ip.name }}：{{ ipStatusLabel(ip.status) }}</title>
      </g>
    </svg>

    <div class="legend">
      <span><i style="background:#2563eb"></i>批准占道</span>
      <span><i style="background:#16a34a"></i>已验收</span>
      <span><i style="background:#7c3aed"></i>下游已接收</span>
      <span><i style="background:#0891b2"></i>允许开工</span>
      <span><i style="background:#ea580c"></i>实际作业</span>
      <span><i class="hatch"></i>未闭缺陷影响</span>
      <span><i class="line pending"></i>接口待双方结论</span>
      <span><i class="line failed"></i>接口不合格</span>
      <span><i class="line passed"></i>接口合格</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ seg: { type: Object, required: true } })

const labelW = 118
const padR = 24
const W = 1000
const barH = 16
const rowGap = 9
const top = 34
const axisY = 22
const rows = [
  { key: 'approved', label: '批准占道范围', color: '#2563eb' },
  { key: 'accepted_base', label: '已验收·基层', color: '#16a34a' },
  { key: 'accepted_pave', label: '已验收·铺面', color: '#22c55e' },
  { key: 'accepted_mark', label: '已验收·标线', color: '#4ade80' },
  { key: 'received_pave', label: '下游接收·铺面', color: '#7c3aed' },
  { key: 'received_mark', label: '下游接收·标线', color: '#6d28d9' },
  { key: 'startable_pave', label: '允许开工·铺面', color: '#0891b2' },
  { key: 'actual_pave', label: '实际作业·铺面', color: '#ea580c' },
  { key: 'actual_mark', label: '实际作业·标线', color: '#d97706' },
]
const H = top + rows.length * (barH + rowGap) + 34
const plotW = W - labelW - padR
const bodyBottom = computed(() => top + rows.length * (barH + rowGap) - rowGap)

const domain = computed(() => {
  let lo = props.seg.start_m
  let hi = props.seg.end_m
  for (const g of props.seg.grants || []) {
    lo = Math.min(lo, g.range[0]); hi = Math.max(hi, g.range[1])
  }
  const pad = Math.max(30, Math.round((hi - lo) * 0.04))
  return { lo: lo - pad, hi: hi + pad }
})

function x(m) {
  const { lo, hi } = domain.value
  return labelW + ((m - lo) / (hi - lo)) * plotW
}
function rowY(i) { return top + i * (barH + rowGap) }

function chainLabel(m) { return `K${Math.floor(m / 1000)}+${String(m % 1000).padStart(3, '0')}` }

const ticks = computed(() => {
  const { lo, hi } = domain.value
  const span = hi - lo
  const rawStep = span / 8
  const pow = 10 ** Math.floor(Math.log10(rawStep))
  const candidates = [1, 2, 5, 10].map((k) => k * pow).concat([50, 100, 200, 250, 500, 1000])
  const step = candidates.find((s) => s >= rawStep) || 1000
  const start = Math.ceil(lo / step) * step
  const out = []
  for (let m = start; m <= hi; m += step) out.push({ m, label: chainLabel(m) })
  return out
})

const openDefects = computed(() => (props.seg.defects || []).filter((d) => d.status === 'open'))

function ipColor(s) { return s === 'passed' ? '#16a34a' : s === 'failed' ? '#dc2626' : '#d97706' }
function ipStatusLabel(s) { return { passed: '双方合格', failed: '不合格', pending: '结论未齐' }[s] || s }
function triangle(cx, y) {
  return `M${cx - 6},${y + 10} L${cx + 6},${y + 10} L${cx},${y} Z`
}
</script>

<style scoped>
.hv-chart { background: #fbfdff; border: 1px solid var(--line); border-radius: 10px; padding: 8px 6px 0; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; padding: 8px 10px 10px; font-size: 12px; color: var(--ink-2); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 14px; height: 10px; border-radius: 3px; display: inline-block; background: #94a3b8; }
.legend i.hatch { background: repeating-linear-gradient(45deg, rgba(185,28,28,.25) 0 3px, rgba(185,28,28,.08) 3px 6px); border: 1px solid #b91c1c; }
.legend i.line { width: 16px; height: 0; border-top: 3px dashed #d97706; border-radius: 0; }
.legend i.line.failed { border-top-color: #dc2626; }
.legend i.line.passed { border-top-style: solid; border-top-color: #16a34a; }
</style>
