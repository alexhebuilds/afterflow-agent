<script setup lang="ts">
import { computed, onMounted } from 'vue'
import {
  BarChart3,
  BookOpen,
  Boxes,
  ClipboardList,
  Home,
  Layers3,
  LogIn,
  PackageSearch,
  Search,
  UserRound,
  Wrench,
} from '@lucide/vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import { useCatalogStore } from './catalog'
import ResourceDrawer from './components/ResourceDrawer.vue'
import StatusBadge from './components/StatusBadge.vue'
import { usePrototypeStore } from './store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const route = useRoute()
const staffArea = computed(() => route.path.startsWith('/prototype/staff'))
const displayedRole = computed(() => staffArea.value ? 'seller' : store.role)

const buyerNav = [
  { to: '/prototype', label: '服务首页', icon: Home },
  { to: '/prototype/products', label: '产品与资料', icon: Boxes },
  { to: '/prototype/services', label: '我的服务', icon: ClipboardList },
  { to: '/prototype/search', label: '搜索', icon: Search },
]

const staffNav = [
  { to: '/prototype/staff/services', label: '服务处理', icon: Wrench },
  { to: '/prototype/staff/knowledge', label: '知识管理', icon: BookOpen },
  { to: '/prototype/staff/products', label: '产品档案', icon: PackageSearch },
  { to: '/prototype/staff/analytics', label: '服务分析', icon: BarChart3 },
]

onMounted(() => {
  store.hydrate()
  void catalog.boot()
})
</script>

<template>
  <div class="pt-app" :class="{ 'is-staff': staffArea }">
    <a class="pt-skip" href="#prototype-content">跳到主要内容</a>

    <header class="pt-header">
      <RouterLink class="pt-brand" to="/prototype" aria-label="TraceWeave 原型首页">
        <span class="pt-brand-mark"><Layers3 :size="22" /></span>
        <span>TraceWeave<small>迹序 · 服务有迹可循</small></span>
      </RouterLink>

      <nav class="pt-desktop-nav" :aria-label="staffArea ? '工作人员导航' : '买家导航'">
        <RouterLink v-for="item in staffArea ? staffNav : buyerNav" :key="item.to" :to="item.to">
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="pt-header-actions">
        <RouterLink v-if="staffArea" to="/prototype" class="pt-text-link">返回买家端</RouterLink>
        <RouterLink v-else to="/prototype/orders" class="pt-text-link">订单与发票</RouterLink>
        <RouterLink v-if="store.role === 'seller' && !staffArea" to="/prototype/staff/services" class="pt-icon-text">
          <Wrench :size="16" /> 工作台
        </RouterLink>
        <RouterLink to="/prototype/login" class="pt-account-link">
          <UserRound v-if="displayedRole !== 'visitor'" :size="17" />
          <LogIn v-else :size="17" />
          <span>{{ displayedRole === 'visitor' ? '登录' : displayedRole === 'seller' ? '林然' : store.profile.name }}</span>
          <StatusBadge :status="displayedRole" />
        </RouterLink>
      </div>
    </header>

    <main id="prototype-content" tabindex="-1">
      <RouterView />
    </main>

    <footer class="pt-footer">
      <span>TraceWeave 迹序</span>
      <RouterLink to="/prototype/contact">联系支持</RouterLink>
      <RouterLink to="/prototype/account">账户与地址</RouterLink>
      <RouterLink to="/prototype/guide">原型说明</RouterLink>
    </footer>

    <nav class="pt-mobile-nav" aria-label="移动端主导航">
      <RouterLink v-for="item in staffArea ? staffNav.slice(0, 4) : buyerNav" :key="item.to" :to="item.to">
        <component :is="item.icon" :size="20" />
        <span>{{ item.label }}</span>
      </RouterLink>
    </nav>

    <ResourceDrawer />
    <div v-if="store.notice" class="pt-toast" role="status">
      {{ store.notice }}
      <button aria-label="关闭提示" @click="store.notice = ''">×</button>
    </div>
  </div>
</template>
