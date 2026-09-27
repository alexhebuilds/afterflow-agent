<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'
import { ArrowUpRight, Layers, LogOut } from '@lucide/vue'
import { usePortal } from './live/store'
const portal = usePortal()
const route = useRoute()
const router = useRouter()
const workbench = computed(() => ['/agent', '/operations'].includes(route.path))
const prototype = computed(() => route.path.startsWith('/prototype'))
async function logout() {
  try { await portal.logout(); await router.push('/') }
  catch (e) { portal.notify((e as Error).message) }
}
</script>

<template>
  <RouterView v-if="prototype" />
  <template v-else>
    <a class="skip" href="#content">跳到主要内容</a>
    <header class="site-header">
      <RouterLink to="/" class="brand" aria-label="TraceWeave 首页">
        <Layers :size="27" :stroke-width="1.6" />
        <span>TraceWeave<small>迹序 · 服务有迹可循</small></span>
      </RouterLink>
      <nav aria-label="主导航">
        <template v-if="workbench && portal.identity?.role === 'seller'">
          <RouterLink to="/agent">服务处理</RouterLink>
          <RouterLink to="/operations">知识与分析</RouterLink>
        </template>
        <template v-else>
          <RouterLink to="/" exact-active-class="selected">服务首页</RouterLink>
          <RouterLink to="/support/services">我的服务</RouterLink>
          <RouterLink to="/support/products">产品与资料</RouterLink>
        </template>
      </nav>
      <div class="identity">
        <RouterLink v-if="portal.identity?.role === 'seller' && !workbench" to="/agent" class="text-link">卖家工作台 <ArrowUpRight :size="14" /></RouterLink>
        <RouterLink v-if="portal.identity?.role === 'visitor'" to="/login" class="button small">登录 / 注册</RouterLink>
        <template v-else-if="portal.identity">
          <span>{{ portal.identity.name }}<small>{{ portal.identity.role === 'seller' ? '工作人员' : '买家' }}</small></span>
          <button class="icon-button" aria-label="退出登录" @click="logout"><LogOut :size="17" /></button>
        </template>
      </div>
    </header>
    <main id="content" :class="{ workbench }">
      <div v-if="portal.error" class="empty page">
        <h1>暂时无法连接服务</h1><p>{{ portal.error }}</p><button class="button primary" @click="portal.boot">重新连接</button>
      </div>
      <div v-else-if="!portal.ready" class="empty page" role="status">正在连接服务…</div>
      <RouterView v-else />
    </main>
    <footer class="site-footer"><span>TraceWeave / AI Support</span><RouterLink to="/support/contact">联系支持</RouterLink><RouterLink to="/support/orders">订单与质保</RouterLink><RouterLink v-if="portal.identity?.role !== 'seller'" to="/agent">工作人员入口</RouterLink></footer>
    <div v-if="portal.notice" class="toast" role="status">{{ portal.notice }}<button aria-label="关闭提示" @click="portal.notice = ''">×</button></div>
  </template>
</template>
