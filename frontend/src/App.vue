<script setup lang="ts">
import { computed, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import {
  ArrowUpRight,
  CircleUserRound,
  ClipboardList,
  House,
  LogOut,
  Package,
  Workflow,
} from '@lucide/vue'
import { useSpeech } from './live/speech'
import { usePortal } from './live/store'
const portal = usePortal()
const speech = useSpeech()
const route = useRoute()
const router = useRouter()
const workbench = computed(() => route.path.startsWith('/agent') || route.path.startsWith('/operations'))
const homeRoute = computed(() => portal.identity?.role === 'seller' ? '/agent' : '/')
const operationsSection = computed(() => route.query.view === 'analytics' ? 'analytics' : route.query.view === 'products' ? 'products' : 'knowledge')
const immersive = computed(() => /^\/support\/services\/[^/]+$/.test(route.path))
watch(() => route.fullPath, () => speech.stop())
async function logout() {
  try { await portal.logout(); await router.push('/') }
  catch (e) { portal.notify((e as Error).message) }
}
</script>

<template>
  <a class="skip" href="#content">跳到主要内容</a>
  <header v-if="!immersive" class="site-header" :class="{ 'staff-header': workbench }">
    <RouterLink :to="homeRoute" class="brand" :aria-label="workbench ? '返回工作人员服务队列' : 'TraceWeave 首页'">
      <span class="brand-mark"><Workflow :size="22" :stroke-width="1.9" /></span>
      <span class="brand-copy">TraceWeave<span class="brand-cn"> 迹序</span><small>{{ workbench ? '工作人员端' : '迹序 · AI Support' }}</small></span>
    </RouterLink>
    <nav aria-label="主导航">
      <template v-if="workbench && portal.identity?.role === 'seller'">
        <RouterLink to="/agent">服务处理</RouterLink>
        <RouterLink to="/operations" active-class="" exact-active-class="" :class="{ 'router-link-exact-active': route.path === '/operations' && operationsSection === 'knowledge' }">知识管理</RouterLink>
        <RouterLink to="/operations?view=analytics" active-class="" exact-active-class="" :class="{ 'router-link-exact-active': route.path === '/operations' && operationsSection === 'analytics' }">数据分析</RouterLink>
        <RouterLink to="/operations?view=products" active-class="" exact-active-class="" :class="{ 'router-link-exact-active': route.path === '/operations' && operationsSection === 'products' }">产品档案</RouterLink>
      </template>
      <template v-else>
        <RouterLink to="/" exact-active-class="selected">服务首页</RouterLink>
        <RouterLink to="/support">产品支持</RouterLink>
        <RouterLink to="/support/services">我的服务</RouterLink>
      </template>
    </nav>
    <div class="identity">
      <RouterLink v-if="portal.identity?.role === 'seller' && !workbench" to="/agent" class="text-link">工作人员端 <ArrowUpRight :size="14" /></RouterLink>
      <RouterLink v-if="portal.identity?.role === 'visitor'" to="/login" class="guest-avatar" aria-label="登录或注册"><CircleUserRound :size="24" /></RouterLink>
      <RouterLink v-if="portal.identity?.role === 'visitor'" to="/login" class="button small">登录 / 注册</RouterLink>
      <template v-else-if="portal.identity">
        <span class="identity-avatar" aria-hidden="true">{{ portal.identity.name.slice(0, 1) }}</span>
        <span class="identity-copy">{{ portal.identity.name }}<small>{{ portal.identity.role === 'seller' ? '售后客服 · 二线' : '买家' }}</small></span>
        <button class="icon-button" aria-label="退出登录" title="退出登录" @click="logout"><LogOut :size="17" /></button>
      </template>
    </div>
  </header>
  <main id="content" :class="{ workbench, immersive }">
    <div v-if="portal.error" class="empty page">
      <h1>暂时无法连接服务</h1><p>{{ portal.error }}</p><button class="button primary" @click="portal.boot">重新连接</button>
    </div>
    <div v-else-if="!portal.ready" class="empty page" role="status">正在连接服务…</div>
    <RouterView v-else />
  </main>
  <footer v-if="!workbench && !immersive" class="site-footer"><span>TraceWeave 迹序 · AI Support</span><RouterLink to="/legal/privacy">隐私说明</RouterLink><RouterLink to="/legal/terms">服务条款</RouterLink><RouterLink to="/support/contact#preferences">语言与地区</RouterLink></footer>
  <nav v-if="!workbench && !immersive" class="mobile-nav" aria-label="移动端主导航">
    <RouterLink to="/"><House :size="20" /><span>服务首页</span></RouterLink>
    <RouterLink to="/support"><Package :size="20" /><span>产品支持</span></RouterLink>
    <RouterLink to="/support/services"><ClipboardList :size="20" /><span>我的服务</span></RouterLink>
  </nav>
  <div v-if="portal.notice" class="toast" role="status">{{ portal.notice }}<button aria-label="关闭提示" @click="portal.notice = ''">×</button></div>
</template>
