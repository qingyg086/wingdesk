<template>
  <button class="open-guide" @click="open"><AppIcon name="book" />政策指南</button>
  <dialog ref="dialog" aria-labelledby="policy-heading" @close="cancel">
    <header>
      <div><h2 id="policy-heading">出行政策指南</h2><p>翼枢模拟条款 · 实际出行请向承运人和机场核实</p></div>
      <button aria-label="关闭政策指南" class="icon-button" @click="dialog?.close()"><AppIcon name="close" /></button>
    </header>
    <nav aria-label="指南功能">
      <button :aria-pressed="!calculator" @click="calculator = false">查阅政策</button>
      <button :aria-pressed="calculator" @click="calculator = true">行李与保险试算</button>
    </nav>
    <section v-if="calculator" class="cost">
      <h3>新订单附加费用</h3>
      <p>同一订单可合并免费托运件数，保险按每名乘客收取一次。</p>
      <div class="fields">
        <label>订票会员等级<select v-model="tier">
          <option value="regular">普通会员</option><option value="silver">银卡会员</option><option value="gold">金卡会员</option>
        </select></label>
        <label>舱位<select v-model="cabin"><option value="basic_economy">基础经济舱</option><option value="economy">经济舱</option><option value="business">商务舱</option></select></label>
        <label>乘客人数<select v-model="people"><option v-for="n in 5" :key="n" :value="n">{{ n }} 人</option></select></label>
        <label>整单托运行李件数<input v-model.number="bags" type="number" min="0" max="999" step="1" /></label>
      </div>
      <label class="switch"><input v-model="insured" type="checkbox" />全单购买旅行保险</label>
      <div aria-live="polite">
        <div v-if="quote" class="totals">
          <p>每人免费 {{ quote.per_person }} 件，整单免费 {{ quote.allowance }} 件</p>
          <div><span>超额托运 · {{ quote.paid }} 件</span><strong>${{ quote.bag_fee }}</strong></div>
          <div><span>旅行保险 · {{ insured ? people : 0 }} 人</span><strong>${{ quote.insurance_fee }}</strong></div>
          <div class="sum"><span>附加费合计（美元）</span><b>${{ quote.total }}</b></div>
        </div>
        <p v-else class="notice">{{ estimateError || '正在试算…' }}</p>
      </div>
      <p class="hint">不含机票、特殊行李和机场另收费项目。试算不改变订单，最终金额以确认卡为准。</p>
    </section>
    <section v-else>
      <div class="filters">
        <label><AppIcon name="search" /><input v-model.trim="keyword" type="search" aria-label="搜索政策" placeholder="搜索行李直挂、改签、证件、发票…" /></label>
        <select v-model="topic" aria-label="选择政策主题">
          <option value="">全部主题</option><option v-for="title in topics" :key="title">{{ title }}</option>
        </select>
      </div>
      <div v-if="error" role="alert" class="notice">{{ error }} <button class="text-button" @click="open">重试</button></div>
      <div v-else-if="!items.length" class="notice">正在加载…</div>
      <template v-else>
        <div class="count" aria-live="polite">{{ topics.length }} 个主题 · {{ results.length }} 条相关条款
          <button v-if="topic || keyword" class="text-button" @click="topic = keyword = ''">清除筛选</button>
        </div>
        <div :key="keyword + topic" class="list">
          <p v-if="!results.length" class="notice">未找到对应条款，请尝试更短的关键词或切换主题。</p>
          <details v-for="item in results" :key="item.id" :open="results.length === 1">
            <summary><span>{{ item.section }}<small>{{ item.title }}</small></span><AppIcon name="chevron" /></summary>
            <div class="body" v-html="render(item.body)"></div>
          </details>
        </div>
      </template>
    </section>
  </dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

type Section = { title: string; section: string; body: string; id: string }
type Quote = { per_person: number; allowance: number; paid: number; bag_fee: number; insurance_fee: number; total: number }
const props = defineProps<{ render: (text: string) => string; membership: string }>()
const emit = defineEmits<{ expired: [] }>()
const dialog = ref<HTMLDialogElement>()
const items = ref<Section[]>([])
const keyword = ref(''), topic = ref(''), error = ref('')
const calculator = ref(false)
const tier = ref(props.membership), cabin = ref('economy'), people = ref(1), bags = ref(1), insured = ref(false)
const quote = ref<Quote>(), estimateError = ref('')
const topics = computed(() => [...new Set(items.value.map(s => s.title))])
const results = computed(() => {
  const words = keyword.value.toLowerCase().split(/\s+/)
  return items.value.filter(s => (!topic.value || s.title === topic.value)
    && words.every(w => (s.title + ' ' + s.section + ' ' + s.body).toLowerCase().includes(w)))
    .sort((a, b) => Number(b.section.includes(keyword.value)) - Number(a.section.includes(keyword.value)))
})
async function read(path: string) {
  const res = await fetch('/api/policies' + path, { headers: { 'X-WingDesk': '1' } })
  if (res.status === 401) emit('expired')
  if (!res.ok) throw new Error()
  return res.json()
}
let current = 0
function cancel() { ++current; calculator.value = false }
async function open() {
  if (!dialog.value?.open) dialog.value?.showModal()
  if (items.value.length) return
  error.value = ''
  try { items.value = (await read('')).sections }
  catch { error.value = '无法加载政策。' }
}
watch([calculator, tier, cabin, people, bags, insured], async () => {
  const id = ++current
  quote.value = undefined
  estimateError.value = ''
  if (!calculator.value) return
  if (!Number.isInteger(bags.value) || bags.value < 0 || bags.value > 999) {
    estimateError.value = '请输入 0 至 999 之间的整数件数。'
    return
  }
  const params = new URLSearchParams({ membership: tier.value, cabin: cabin.value,
    passengers: String(people.value), bags: String(bags.value), insured: String(insured.value) })
  try {
    const data = await read('/estimate?' + params)
    if (id === current) quote.value = data
  } catch {
    if (id === current) estimateError.value = '试算暂时不可用，请稍后再试。'
  }
})
defineExpose({ open })
</script>

<style scoped>
.open-guide, nav button { border: none; border-radius: 8px; background: transparent; padding: 7px 10px; font-size: 13px; font-weight: 600; color: var(--accent); white-space: nowrap; }
.open-guide { display: inline-flex; gap: 6px; align-items: center; margin-right: 4px; }
.open-guide svg, summary svg, .filters svg { width: 16px; height: 16px; }
.open-guide:hover, nav button:hover { background: #eaf4f7; }
dialog { color: var(--ink); width: min(710px, 95vw); max-width: 96vw; max-height: 92dvh; border: 0; border-radius: 18px; padding: 0; box-shadow: 0 20px 75px #10243740; }
dialog::backdrop { background: #10243785; backdrop-filter: blur(3px); }
header, summary, .count, .totals div { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
header { padding: 20px 26px 16px; }
h2, h3, p { margin: 0; }
h2 { font-size: 20px; }
p, .count, label, small { color: #586f81; font-size: 12px; }
nav { display: flex; border-bottom: 1px solid var(--rule); padding: 0 26px; gap: 22px; }
nav button { color: #647684; padding: 9px 0; border-bottom: 2px solid transparent; border-radius: 0; }
nav button[aria-pressed=true] { color: var(--accent); border-color: currentColor; }
.filters, .fields { display: grid; gap: 12px; grid-template-columns: 1fr 35%; }
.filters { margin: 18px 26px 0; }
.filters label { position: relative; }
.filters svg { position: absolute; left: 11px; top: 12px; }
input:not([type=checkbox]), select { display: block; min-width: 0; width: 100%; background: white; border: 1px solid #cbd8e0; border-radius: 7px; height: 40px; color: var(--ink); font-size: 14px; padding: 0 10px; }
.filters input[type=search] { padding-left: 35px; }
.count { margin: 13px 26px 4px; min-height: 24px; }
.list { height: min(49dvh, 445px); overflow-y: auto; overscroll-behavior: contain; padding: 0 26px 16px; }
details { border-bottom: 1px solid var(--rule); }
summary { cursor: pointer; list-style: none; padding: 13px 0; font-weight: 600; }
summary::-webkit-details-marker { display: none; }
summary:hover, details[open] summary { color: var(--accent); }
details[open] summary svg { transform: rotate(90deg); }
small { margin-left: 10px; font-weight: 400; }
.body { background: #f3f8fa; border-radius: 9px; padding: 14px 17px; line-height: 1.9; margin-bottom: 14px; overflow-wrap: anywhere; }
.body :deep(p), .body :deep(ul) { margin: 0; }
.body :deep(ul) { padding-left: 18px; }
.body :deep(a) { color: var(--accent); }
.body :deep(table) { border-collapse: collapse; min-width: 420px; }
.body :deep(td), .body :deep(th) { border: 1px solid #d5e0e7; padding: 6px; }
.body :deep(.table-scroll) { overflow-x: auto; }
.cost { padding: 22px 26px; }
.fields { grid-template-columns: 1fr 1fr; margin: 16px 0; }
.fields label { min-width: 0; }
.fields select, .fields input { margin-top: 4px; }
.switch { display: flex; gap: 6px; align-items: center; font-size: 14px; }
.switch input { accent-color: var(--teal); width: 16px; height: 16px; }
.totals { margin-top: 16px; background: #f0f7f7; border-radius: 12px; padding: 15px 20px; }
.totals div { margin-top: 7px; }
.sum { padding-top: 8px; border-top: 1px solid #d2e5e4; color: #176762; }
.sum b { font-size: 22px; }
.hint { margin-top: 12px; }
.notice { padding: 36px 16px; text-align: center; }
@media (max-width: 650px) {
  .open-guide { padding: 6px; font-size: 12px; }
  .open-guide svg { display: none; }
  header, .cost { padding: 15px; }
  nav, .list { padding-inline: 15px; }
  .filters { margin: 14px 15px 0; grid-template-columns: minmax(0, 1fr); gap: 8px; }
  .count { margin-inline: 15px; }
  small { display: block; margin-left: 0; }
  .list { height: 46dvh; }
}
</style>
