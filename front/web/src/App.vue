<template>
  <Desk v-if="account" :key="account.nonce" :account="account" :demo="demo !== null" @logout="logout" @expired="reset('登录已失效，请重新登录。')" />
  <main v-else class="login">
    <form @submit.prevent="login">
      <div class="signature"><img src="/favicon.svg" width="48" height="48" alt="">翼枢 <span>WingDesk</span></div>
      <h1>登录旅客账户</h1>
      <p>查看行程，办理订票和退改签。</p>
      <div v-if="demo" class="demo-login">
        <strong>演示模式</strong>
        <p>已填好演示账号，直接登录即可。模型回复为预设内容，查航班、写订单和规则校验都会真实执行。</p>
      </div>
      <label>旅客账号<input v-model.trim="username" required maxlength="32" autocomplete="username" placeholder="请输入旅客账号"></label>
      <label>密码<input type="password" required v-model="password" maxlength="128" autocomplete="current-password" placeholder="请输入密码"></label>
      <div role="alert" v-if="error">{{ error }}</div>
      <button class="primary-button" :disabled="busy">{{ busy ? '正在验证…' : '登录' }}</button>
    </form>
  </main>
  <div role="alert" v-if="account && error" class="auth-error">{{ error }}</div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import Desk from './Desk.vue'

const account = ref<{ name: string; initials: string; tier: string; membership: string; nonce: string } | null>(null)
const demo = ref<{ username: string; password: string } | null>(null)
const username = ref(''), password = ref(''), busy = ref(true), error = ref('')
const headers = { 'X-WingDesk': '1', 'Content-Type': 'application/json' }
const tiers: Record<string, string> = { gold: '金卡会员', silver: '银卡会员', regular: '普通会员' }
const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('wingdesk.auth') : null
if (channel) channel.onmessage = () => reset('登录状态已变更，请刷新页面。')

function reset(message = '') {
  account.value = null
  error.value = message
  fillDemoAccount()
  try {
    sessionStorage.removeItem('wingdesk.history')
    sessionStorage.removeItem('wingdesk.page')
  } catch { /* private browsing */ }
}
// 演示账号只由演示模式的后端下发，正式部署时这里为空。
function fillDemoAccount() {
  username.value = demo.value?.username ?? username.value
  password.value = demo.value?.password ?? ''
}
async function loadDemo() {
  try { demo.value = (await (await fetch('/api/health', { cache: 'no-store' })).json()).demo ?? null } catch { /* 登录页照常可用 */ }
}
async function loadProfile() {
  const res = await fetch('/api/auth/me', { headers, cache: 'no-store' })
  if (res.status === 401) { reset(); return false }
  if (!res.ok) throw new Error()
  const p = await res.json()
  account.value = {
    name: p.first_name + ' ' + p.last_name, initials: p.first_name[0] + p.last_name[0],
    membership: p.membership, tier: tiers[p.membership] ?? '旅客', nonce: p.nonce,
  }
  return true
}
async function login() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const res = await fetch('/api/auth/login', { method: 'POST', headers,
      body: JSON.stringify({ username: username.value, password: password.value }) })
    if (res.status === 429) error.value = '尝试次数过多，请稍后再试。'
    else if (res.status === 401 || res.status === 422) error.value = '账号或密码错误。'
    else if (!res.ok || !(await loadProfile())) throw new Error()
    else channel?.postMessage('login')
  } catch { error.value = '无法登录，请检查网络或联系管理员。' }
  finally { fillDemoAccount(); busy.value = false }
}
async function logout() {
  if (!account.value) return
  try {
    const res = await fetch('/api/auth/logout', { method: 'POST', headers: { ...headers, 'X-Session': account.value.nonce } })
    if (!res.ok && res.status !== 401 && res.status !== 403) throw new Error()
    reset()
    channel?.postMessage('logout')
  } catch { error.value = '退出失败，请检查网络并重试。' }
}
onMounted(async () => {
  await loadDemo()
  fillDemoAccount()
  try { await loadProfile() } catch { error.value = '服务暂时不可用，请稍后再试。' }
  finally { busy.value = false }
})
</script>

<style scoped>
.login { min-height: 100dvh; display: grid; place-items: center; padding: 24px; background: linear-gradient(145deg, #e3f0f1, #f9f7f2); overflow: auto; }
form { width: min(100%, 410px); padding: clamp(24px, 5vw, 42px); background: white; border: 1px solid #d7e5e8; border-radius: 18px; box-shadow: 0 20px 65px #18364d16; }
.signature { display: flex; align-items: center; gap: 8px; font-size: 19px; font-weight: 700; color: #163448; }
.signature span, p { color: #526f80; font-size: 14px; }
h1 { font-size: 25px; margin: 34px 0 6px; }
p { margin: 0 0 27px; }
label { display: block; font-size: 14px; margin-top: 18px; }
input { padding: 12px; margin-top: 8px; width: 100%; border: 1px solid #c9d8dd; border-radius: 7px; font-size: 16px; }
.demo-login { margin-top: -6px; padding: 12px 14px; border: 1px solid #e6d9b8; border-radius: 8px; background: #fdf9ee; color: #6b5a2b; font-size: 13px; }
.demo-login p { margin: 3px 0 0; color: inherit; font-size: 13px; }
button { width: 100%; font-size: 16px; margin-top: 24px; height: 46px; }
[role=alert] { color: #a73333; font-size: 14px; margin-top: 14px; }
.auth-error { position: fixed; top: 10px; left: 50%; transform: translateX(-50%); background: white; padding: 10px; }
</style>
