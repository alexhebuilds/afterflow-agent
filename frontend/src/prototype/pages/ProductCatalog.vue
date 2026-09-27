<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, ChevronLeft, ChevronRight, Grid2X2, List, Search, ShieldCheck } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { useCatalogStore } from '../catalog'

const PAGE_SIZE = 24
const catalog = useCatalogStore()
const query = ref('')
const category = ref('全部')
const view = ref<'grid' | 'list'>('grid')
const page = ref(1)

const categories = computed(() => [
  { name: '全部', count: catalog.manifest?.counts.products ?? catalog.products.length },
  ...(catalog.manifest?.categories ?? []),
])
const filtered = computed(() => catalog.products.filter(product => {
  const matchesCategory = category.value === '全部' || product.category === category.value
  const keyword = query.value.trim().toLowerCase()
  const matchesQuery = !keyword || [
    product.name,
    product.model,
    product.category,
    product.subcategory ?? '',
  ].some(value => value.toLowerCase().includes(keyword))
  return matchesCategory && matchesQuery
}))
const totalPages = computed(() => Math.max(1, Math.ceil(filtered.value.length / PAGE_SIZE)))
const visibleProducts = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return filtered.value.slice(start, start + PAGE_SIZE)
})

watch([query, category], () => {
  page.value = 1
})
</script>

<template>
  <div class="pt-page">
    <header class="pt-page-heading">
      <div>
        <p class="pt-kicker">PRODUCT ARCHIVE</p>
        <h1>产品与资料</h1>
        <p>查阅 eufy 官方产品目录、说明书、教程与支持文章。浏览本身不会建立售后服务。</p>
      </div>
      <div class="pt-support-note">
        <ShieldCheck :size="19" />
        <span>完整服务流程当前适配<br><strong>S1 Pro · T2080</strong></span>
      </div>
    </header>

    <div class="pt-catalog-summary">
      <span><strong>{{ catalog.manifest?.counts.products.toLocaleString() ?? '—' }}</strong> 个公开产品</span>
      <span><strong>{{ catalog.manifest?.counts.resources.toLocaleString() ?? '—' }}</strong> 条支持资料</span>
      <span>快照时间 {{ catalog.manifest?.collected_at_utc.slice(0, 10) ?? '加载中' }}</span>
    </div>

    <div class="pt-filter-bar">
      <label class="pt-search-field">
        <Search :size="18" />
        <span class="pt-sr-only">搜索产品</span>
        <input v-model="query" placeholder="搜索产品名称、型号或品类">
      </label>
      <label class="pt-category-select">
        <span class="pt-sr-only">产品分类</span>
        <select v-model="category">
          <option v-for="item in categories" :key="item.name" :value="item.name">
            {{ item.name }}（{{ item.count }}）
          </option>
        </select>
      </label>
      <div class="pt-icon-segment" aria-label="浏览方式">
        <button :class="{ active: view === 'grid' }" aria-label="网格视图" title="网格视图" @click="view = 'grid'"><Grid2X2 :size="18" /></button>
        <button :class="{ active: view === 'list' }" aria-label="列表视图" title="列表视图" @click="view = 'list'"><List :size="19" /></button>
      </div>
    </div>

    <div v-if="catalog.loading" class="pt-empty-state">
      <h2>正在加载产品目录</h2>
      <p>读取已校验的 eufy 官方支持站快照。</p>
    </div>
    <div v-else-if="catalog.error && !catalog.products.length" class="pt-empty-state error-state">
      <h2>产品目录加载失败</h2>
      <p>{{ catalog.error }}</p>
      <button class="pt-button secondary" @click="catalog.boot()">重新加载</button>
    </div>
    <template v-else-if="visibleProducts.length">
      <div class="pt-results-meta">
        <span>找到 {{ filtered.length }} 个产品</span>
        <span>第 {{ page }} / {{ totalPages }} 页</span>
      </div>
      <div class="pt-product-grid" :class="{ 'is-list': view === 'list' }">
        <RouterLink v-for="product in visibleProducts" :key="product.product_id" :to="`/prototype/products/${product.product_id}`" class="pt-product-card">
          <div class="pt-product-image">
            <img :src="product.image_url" :alt="product.name">
            <span v-if="product.service_supported" class="pt-support-flag">完整服务适配</span>
            <span v-else class="pt-resource-flag">资料可查</span>
          </div>
          <div class="pt-product-info">
            <p>{{ product.category }} · {{ product.model }}</p>
            <h2>{{ product.name }}</h2>
            <strong>{{ product.subcategory || `${product.support_counts.downloads + product.support_counts.articles + product.support_counts.videos} 条关联资料` }}</strong>
            <span>查看产品档案 <ArrowRight :size="16" /></span>
          </div>
        </RouterLink>
      </div>
      <nav v-if="totalPages > 1" class="pt-pagination" aria-label="产品分页">
        <button class="pt-icon-button" :disabled="page === 1" aria-label="上一页" @click="page--"><ChevronLeft :size="18" /></button>
        <span>{{ page }} / {{ totalPages }}</span>
        <button class="pt-icon-button" :disabled="page === totalPages" aria-label="下一页" @click="page++"><ChevronRight :size="18" /></button>
      </nav>
    </template>
    <div v-else class="pt-empty-state">
      <Search :size="28" />
      <h2>没有匹配的产品</h2>
      <p>调整关键词或切换品类后重试。</p>
      <button class="pt-button secondary" @click="query = ''; category = '全部'">清除筛选</button>
    </div>
  </div>
</template>
