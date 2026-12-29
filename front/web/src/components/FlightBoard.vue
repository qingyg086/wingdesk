<template>
  <button class="launch" :disabled="disabled" @click="open"><AppIcon name="plane" />国内航班</button>
  <dialog ref="board" aria-labelledby="board-title" @close="cancelRequest">
    <header>
      <div><h2 id="board-title">国内直飞航班</h2>
        <p>{{ cities.length || '—' }} 个城市 · 北京时间 · 仿真数据，票价为美元</p>
      </div>
      <button aria-label="关闭航班列表" class="icon-button" @click="board?.close()"><AppIcon name="close" /></button>
    </header>
    <section v-if="network" class="filters">
      <label>出发城市<select v-model="origin" @change="changeOrigin"><option v-for="city in cities" :key="city">{{ city }}</option></select></label>
      <button aria-label="交换出发和到达城市" class="icon-button" @click="swap"><AppIcon name="exchange" /></button>
      <label>到达城市<select v-model="destination" @change="search"><option v-for="city in destinations" :key="city">{{ city }}</option></select></label>
      <label>出发日期<input v-model="day" type="date" :min="network.first" :max="network.last" @change="search" /></label>
      <label>舱位<select v-model="cabin"><option v-for="(label, key) in cabins" :key="key" :value="key">{{ label }}</option></select></label>
    </section>
    <div v-if="error" role="alert" class="notice">{{ error }} <button class="text-button" @click="open">重试</button></div>
    <p v-else-if="loading" class="notice" role="status">正在查询余票…</p>
    <p v-else-if="!flights.length" class="notice" role="status">当天暂无可订直飞航班，请更换日期或城市。</p>
    <template v-else>
      <div class="toolbar">
        <strong aria-live="polite">{{ origin }} → {{ destination }} · {{ flights.length }} 班</strong>
        <select v-model="order" aria-label="排序"><option value="time">起飞最早</option><option value="price">价格最低</option><option value="duration">用时最短</option></select>
      </div>
      <div class="results">
        <article v-for="f in sorted" :key="f.flight_number">
          <div class="number"><b>{{ f.flight_number }}</b><small>{{ f.aircraft }}</small></div>
          <div><b>{{ f.departure_time.slice(0, 5) }}</b><small>{{ short(f.origin_name) }} {{ f.origin_terminal }}</small></div>
          <div class="via">{{ duration(f.duration_min) }}<span></span>{{ f.origin }} → {{ f.destination }}</div>
          <div><b>{{ f.arrival_time.slice(0, 5) }}<sup v-if="f.arrival_time.endsWith('+1')">次日</sup></b><small>{{ short(f.destination_name) }} {{ f.destination_terminal }}</small></div>
          <div class="price"><b>${{ f.prices[cabin] }}</b><small>余 {{ f.available_seats[cabin] }} 张</small></div>
          <button class="choose" :disabled="disabled || !f.available_seats[cabin]" :aria-label="'选择 ' + f.flight_number" @click="choose(f)">选这班</button>
        </article>
      </div>
    </template>
    <footer>选定后将发送订票请求。确认前会重新核对票价和余座。</footer>
  </dialog>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'

defineProps<{ disabled: boolean }>()
const emit = defineEmits<{ choose: [text: string]; expired: [] }>()
const cabins = { basic_economy: '基础经济舱', economy: '经济舱', business: '商务舱' }
type Cabin = keyof typeof cabins
type Flight = {
  flight_number: string; aircraft: string; origin: string; destination: string
  origin_name: string; destination_name: string; origin_terminal: string; destination_terminal: string
  departure_time: string; arrival_time: string; duration_min: number
  prices: Record<Cabin, number>; available_seats: Record<Cabin, number>
}
type Network = { routes: Record<string, string[]>; first: string; last: string }
const board = ref<HTMLDialogElement>()
const network = ref<Network>()
const origin = ref('北京'), destination = ref('上海'), day = ref('')
const cabin = ref<Cabin>('economy'), order = ref('time')
const loading = ref(false), error = ref(''), flights = ref<Flight[]>([])
const cities = computed(() => Object.keys(network.value?.routes ?? {}).sort((a, b) => a.localeCompare(b, 'zh-CN')))
const destinations = computed(() => cities.value.filter(c => network.value?.routes[origin.value]?.includes(c)))
const sorted = computed(() => [...flights.value].sort((a, b) => {
  if (order.value === 'price') return a.prices[cabin.value] - b.prices[cabin.value]
  if (order.value === 'duration') return a.duration_min - b.duration_min
  return a.departure_time.localeCompare(b.departure_time)
}))
const short = (s: string) => s.replace(/(国际)?机场$/, '')
const duration = (n: number) => Math.floor(n / 60) + '小时' + (n % 60 ? n % 60 + '分' : '')

let request = 0
function cancelRequest() { request++ }
async function load(refresh: boolean) {
  const id = ++request
  loading.value = true
  error.value = ''
  flights.value = []
  async function read(path: string) {
    const response = await fetch('/api/flights' + path, { headers: { 'X-WingDesk': '1' } })
    if (response.status === 401 && request === id) emit('expired')
    if (!response.ok) throw new Error()
    return response.json()
  }
  try {
    if (refresh) {
      const data: Network = await read('/network')
      if (id !== request) return
      if (!data.last || !data.routes[origin.value]) { error.value = '暂无航班数据，请检查航线是否已导入。'; return }
      network.value = data
      if (day.value < data.first || day.value > data.last) day.value = data.first
    }
    if (!network.value || !day.value || day.value < network.value.first || day.value > network.value.last) {
      error.value = '请选择可预订范围内的日期。'
      return
    }
    const params = new URLSearchParams({ origin: origin.value, destination: destination.value, date: day.value })
    const rows = await read('?' + params)
    if (id === request) flights.value = rows
  } catch {
    if (id === request) error.value = '暂时无法获取航班，请稍后重试。'
  } finally {
    if (id === request) loading.value = false
  }
}
function open() { if (!board.value?.open) board.value?.showModal(); void load(true) }
function search() { void load(false) }
function changeOrigin() {
  if (!destinations.value.includes(destination.value)) destination.value = destinations.value[0] ?? ''
  search()
}
function swap() {
  const prev = origin.value
  origin.value = destination.value
  destination.value = prev
  changeOrigin()
}
function choose(f: Flight) {
  board.value?.close()
  emit('choose', '帮我订 ' + day.value + ' 从 ' + f.origin + ' 到 ' + f.destination + ' 的 ' + f.flight_number + ' ' + cabins[cabin.value])
}
</script>

<style scoped>
.launch, .choose { display: inline-flex; align-items: center; justify-content: center; gap: 6px; font-size: 13px; font-weight: 600; border-radius: 8px; padding: 7px 12px; color: white; background: var(--accent); border: 0; white-space: nowrap; }
.launch { background: #eaf4f7; color: var(--accent); margin-right: 6px; }
.launch svg { width: 16px; height: 16px; }
.launch:hover, .choose:hover { background: var(--navy); color: white; }
dialog { width: min(850px, 96vw); max-width: 96vw; max-height: 90dvh; padding: 0; border: none; border-radius: 18px; color: var(--ink); box-shadow: 0 22px 80px #10243740; }
dialog::backdrop { background: #10243785; backdrop-filter: blur(3px); }
header, .toolbar, article { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
header { padding: 22px 26px 16px; }
h2, p { margin: 0; }
h2 { font-size: 20px; }
p, footer, small, label, .via { font-size: 12px; color: #596f81; }
.filters { display: grid; grid-template-columns: 1fr auto 1fr 1.35fr 1fr; gap: 10px; align-items: end; background: #f1f6f9; padding: 14px 26px 18px; }
label { min-width: 0; }
select, input { display: block; width: 100%; min-width: 0; height: 38px; border-radius: 7px; border: 1px solid #cbd8e0; padding: 0 9px; margin-top: 4px; background: white; color: var(--navy); font-size: 14px; }
.toolbar { padding: 10px 26px; border-bottom: 1px solid var(--rule); }
.toolbar select { width: auto; margin: 0; height: 32px; border: 0; font-size: 13px; color: var(--accent); }
.results { max-height: min(48dvh, 364px); overflow-y: auto; padding: 0 26px; }
article { display: grid; grid-template-columns: 1fr 1.35fr 1.5fr 1.35fr .8fr auto; min-height: 91px; padding: 16px 0; border-bottom: 1px solid var(--rule); font-variant-numeric: tabular-nums; }
b { font-size: 21px; }
.number b { font-size: 15px; }
small { display: block; }
.price { text-align: right; color: var(--teal); }
sup { font-size: 10px; color: var(--accent); }
.via { font-size: 11px; text-align: center; }
.via + div { text-align: right; }
.via span { display: block; width: 96px; height: 1px; background: #b3c7d3; margin: 5px auto; max-width: 100%; }
footer, .notice { text-align: center; padding: 13px; background: var(--paper); }
.notice { padding: 44px 12px; }
@media (max-width: 720px) {
  .launch { padding: 6px 8px; font-size: 12px; }
  header, .toolbar, .filters { padding: 12px 14px; }
  .filters { grid-template-columns: 1fr 36px 1fr; gap: 5px; }
  .filters label:nth-last-child(2) { grid-column: span 2; }
  .results { padding: 0 14px; max-height: none; }
  article { grid-template-columns: 1fr auto 1fr; gap: 10px 4px; padding: 14px 0; }
  .number, .price, .choose { grid-row: 2; }
  .price { text-align: center; }
  .choose { justify-self: end; }
  .via span { width: 70px; }
  small { font-size: 11px; }
}
</style>
