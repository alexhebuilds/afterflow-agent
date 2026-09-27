<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, BarChart3, Download, Timer, UsersRound } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const range = ref('all')
const status = ref('all')
const visibleServices = computed(() => store.services.filter(service => status.value === 'all' || service.status === status.value))
const activeCount = computed(() => store.services.filter(service => !['completed', 'cancelled'].includes(service.status)).length)
const userActionCount = computed(() => store.services.filter(service => service.status === 'waiting_user').length)
const humanCount = computed(() => store.services.filter(service => service.handoff_requested || service.assigned_to).length)
const requestCounts = computed(() => {
  const counts = new Map<string, number>()
  store.services.flatMap(service => service.requests).forEach(request => counts.set(request.title, (counts.get(request.title) ?? 0) + 1))
  return [...counts.entries()].sort((a, b) => b[1] - a[1])
})
</script>

<template>
  <div class="pt-admin-page pt-analytics-page">
    <header class="pt-admin-heading">
      <div><p class="pt-kicker">SERVICE ANALYTICS</p><h1>服务分析</h1><p>仅统计当前浏览器中的原型记录，不代表真实业务效果。</p></div>
      <div class="pt-admin-actions">
        <select v-model="range" aria-label="时间范围"><option value="all">全部示例时间</option><option value="7d">最近 7 天</option><option value="30d">最近 30 天</option></select>
        <button class="pt-button secondary" @click="store.exportData()"><Download :size="17" /> 导出摘要</button>
      </div>
    </header>

    <section class="pt-metric-grid">
      <article><span><BarChart3 :size="19" /> 当前记录</span><strong>{{ store.services.length }}</strong><p>包含进行中与已结束服务</p></article>
      <article><span><Timer :size="19" /> 进行中</span><strong>{{ activeCount }}</strong><p>仍有至少一项诉求未决</p></article>
      <article><span><ArrowRight :size="19" /> 待买家</span><strong>{{ userActionCount }}</strong><p>下一步需要买家反馈或确认</p></article>
      <article><span><UsersRound :size="19" /> 人工参与</span><strong>{{ humanCount }}</strong><p>请求或已经由工作人员接手</p></article>
    </section>

    <div class="pt-analytics-grid">
      <section class="pt-chart-panel">
        <div><p class="pt-kicker">REQUEST DISTRIBUTION</p><h2>诉求分布</h2></div>
        <div class="pt-bar-chart">
          <div v-for="[label, count] in requestCounts" :key="label">
            <span>{{ label }}</span>
            <div><i :style="{ width: `${Math.max(18, count / Math.max(...requestCounts.map(item => item[1])) * 100)}%` }"></i></div>
            <b>{{ count }}</b>
          </div>
          <small>样本量较小，仅用于验证图表布局和筛选联动。</small>
        </div>
      </section>

      <section class="pt-chart-panel">
        <div><p class="pt-kicker">NEXT ACTION</p><h2>当前待办构成</h2></div>
        <div class="pt-donut-wrap">
          <div class="pt-donut" :style="{ '--buyer': `${userActionCount / Math.max(activeCount, 1) * 100}%` }"><span><b>{{ activeCount }}</b>进行中</span></div>
          <ul><li><i class="buyer"></i>待买家操作 <b>{{ userActionCount }}</b></li><li><i></i>系统或人工处理中 <b>{{ activeCount - userActionCount }}</b></li></ul>
        </div>
      </section>
    </div>

    <section class="pt-analysis-table">
      <div class="pt-section-title">
        <div><p class="pt-kicker">DRILL DOWN</p><h2>相关服务</h2></div>
        <select v-model="status" aria-label="筛选服务状态"><option value="all">全部状态</option><option value="waiting_user">待买家</option><option value="processing">处理中</option><option value="completed">已完成</option></select>
      </div>
      <RouterLink v-for="service in visibleServices" :key="service.service_ref" :to="`/prototype/staff/services?service=${service.service_ref}`">
        <span>{{ service.service_ref }}</span><strong>{{ service.title }}</strong><StatusBadge :status="service.status" /><time>{{ service.updated_at }}</time><ArrowRight :size="16" />
      </RouterLink>
    </section>
  </div>
</template>
