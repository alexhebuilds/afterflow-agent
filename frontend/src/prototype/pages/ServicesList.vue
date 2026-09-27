<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, CirclePlus, ClipboardList, Filter, Search } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StartServiceDialog from '../components/StartServiceDialog.vue'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const filter = ref<'active' | 'mine' | 'closed'>('active')
const query = ref('')
const dialogOpen = ref(false)

const filtered = computed(() => store.services.filter(service => {
  const statusMatch =
    filter.value === 'active' ? !['completed', 'cancelled'].includes(service.status) :
      filter.value === 'mine' ? service.status === 'waiting_user' :
        ['completed', 'cancelled'].includes(service.status)
  const term = query.value.trim().toLowerCase()
  return statusMatch && (!term || [service.title, service.service_ref, service.next_action].some(value => value.toLowerCase().includes(term)))
}))
</script>

<template>
  <div class="pt-page">
    <header class="pt-page-heading">
      <div>
        <p class="pt-kicker">MY SERVICES</p>
        <h1>我的服务</h1>
        <p>每条记录对应一个独立问题，优先展示当前状态和你需要做的下一步。</p>
      </div>
      <button class="pt-button primary" @click="dialogOpen = true"><CirclePlus :size="18" /> 新建独立问题</button>
    </header>

    <div class="pt-service-controls">
      <div class="pt-segmented" aria-label="服务状态">
        <button :class="{ active: filter === 'active' }" @click="filter = 'active'">进行中</button>
        <button :class="{ active: filter === 'mine' }" @click="filter = 'mine'">需我处理</button>
        <button :class="{ active: filter === 'closed' }" @click="filter = 'closed'">已结束</button>
      </div>
      <label class="pt-search-field">
        <Search :size="17" />
        <span class="pt-sr-only">搜索我的服务</span>
        <input v-model="query" placeholder="搜索问题或服务编号">
      </label>
    </div>

    <div v-if="filtered.length" class="pt-services-table">
      <div class="pt-table-head">
        <span>服务与设备</span><span>并行诉求</span><span>当前状态</span><span>更新时间</span><span></span>
      </div>
      <RouterLink v-for="service in filtered" :key="service.service_ref" :to="`/prototype/services/${service.service_ref}`" class="pt-service-table-row">
        <div>
          <small>{{ service.service_ref }}</small>
          <strong>{{ service.title }}</strong>
          <span>{{ catalog.productById(service.product_id)?.name }} · {{ catalog.productById(service.product_id)?.model }}</span>
        </div>
        <div class="pt-request-stack">
          <span v-for="request in service.requests" :key="request.request_id">{{ request.title }}</span>
        </div>
        <div>
          <StatusBadge :status="service.status" />
          <p>{{ service.next_action }}</p>
        </div>
        <time>{{ service.updated_at }}</time>
        <ArrowRight :size="18" />
      </RouterLink>
    </div>

    <div v-else class="pt-empty-state">
      <Filter :size="28" />
      <h2>当前筛选下没有服务</h2>
      <p>切换状态、清除关键词，或明确发起一个新的独立问题。</p>
      <button class="pt-button secondary" @click="query = ''; filter = 'active'">清除筛选</button>
    </div>

    <div class="pt-privacy-note">
      <ClipboardList :size="18" />
      <p><strong>服务记录只对当前身份可见。</strong> 本原型使用本地示例身份，不代表真实登录或对象权限验证。</p>
    </div>

    <StartServiceDialog :open="dialogOpen" source="我的服务" @close="dialogOpen = false" />
  </div>
</template>
