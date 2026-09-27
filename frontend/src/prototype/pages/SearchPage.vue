<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, BookOpen, Boxes, ClipboardList, Search } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const query = ref('滚筒')
const scope = ref<'all' | 'public' | 'services'>('all')

const keyword = computed(() => query.value.trim().toLowerCase())
const products = computed(() => scope.value === 'services' ? [] : catalog.products.filter(product =>
  [product.name, product.model, product.category, product.subcategory ?? ''].some(value => value.toLowerCase().includes(keyword.value)),
).slice(0, 30))
const matchedResources = computed(() => scope.value === 'services' ? [] : catalog.resources.filter(resource =>
  [resource.title, resource.summary, resource.knowledge_type].some(value => value.toLowerCase().includes(keyword.value)),
))
const resources = computed(() => matchedResources.value.slice(0, 50))
const services = computed(() => scope.value === 'public' ? [] : store.services.filter(service =>
  [service.title, service.next_action, ...service.requests.map(item => item.title)].some(value => value.toLowerCase().includes(keyword.value)),
))
const total = computed(() => products.value.length + matchedResources.value.length + services.value.length)

onMounted(() => {
  void catalog.ensureResources()
})
</script>

<template>
  <div class="pt-page pt-search-page">
    <header class="pt-page-heading compact">
      <div>
        <p class="pt-kicker">UNIFIED SEARCH</p>
        <h1>搜索产品、资料与我的服务</h1>
        <p>公开产品资料与私人服务记录分组展示，服务内容不会进入公开知识库。</p>
      </div>
    </header>

    <label class="pt-search-command">
      <Search :size="22" />
      <span class="pt-sr-only">输入搜索内容</span>
      <input v-model="query" autofocus placeholder="输入产品、型号、问题或服务编号">
      <kbd>⌘ K</kbd>
    </label>

    <div class="pt-search-tools">
      <div class="pt-segmented" aria-label="搜索范围">
        <button :class="{ active: scope === 'all' }" @click="scope = 'all'">全部</button>
        <button :class="{ active: scope === 'public' }" @click="scope = 'public'">产品与资料</button>
        <button :class="{ active: scope === 'services' }" @click="scope = 'services'">我的服务</button>
      </div>
      <span v-if="keyword">{{ total }} 项结果</span>
    </div>

    <div v-if="!keyword" class="pt-search-suggestions">
      <p>常用搜索</p>
      <button v-for="item in ['滚筒异响', 'T2080 说明书', '保修政策', '回站失败']" :key="item" @click="query = item">{{ item }}</button>
    </div>

    <div v-else-if="total" class="pt-search-results">
      <section v-if="products.length">
        <h2><Boxes :size="20" /> 产品 <span>{{ products.length }}</span></h2>
        <RouterLink v-for="product in products" :key="product.product_id" :to="`/prototype/products/${product.product_id}`" class="pt-result-row">
          <img :src="product.image_url" alt="">
          <div>
            <p>{{ product.category }} · {{ product.model }}</p>
            <strong>{{ product.name }}</strong>
            <span>{{ product.subcategory || 'eufy 官方产品档案' }}</span>
          </div>
          <ArrowRight :size="17" />
        </RouterLink>
      </section>

      <section v-if="resources.length">
        <h2><BookOpen :size="20" /> 公开资料 <span>{{ matchedResources.length }}</span></h2>
        <button v-for="resource in resources" :key="resource.resource_id" class="pt-result-row" @click="catalog.openResource(resource.resource_id)">
          <span class="pt-result-index">{{ resource.resource_type.slice(0, 1).toUpperCase() }}</span>
          <div>
            <p>eufy 官方支持站 · {{ resource.knowledge_type }}</p>
            <strong>{{ resource.title }}</strong>
            <span>{{ resource.summary || '打开查看官方资料' }}</span>
          </div>
          <ArrowRight :size="17" />
        </button>
        <p v-if="matchedResources.length > resources.length" class="pt-results-footnote">仅展示前 {{ resources.length }} 条，请增加关键词缩小范围。</p>
      </section>

      <section v-if="services.length">
        <h2><ClipboardList :size="20" /> 我的服务 <span>{{ services.length }}</span></h2>
        <RouterLink v-for="service in services" :key="service.service_ref" :to="`/prototype/services/${service.service_ref}`" class="pt-result-row">
          <span class="pt-result-index">{{ service.service_ref.slice(-3) }}</span>
          <div>
            <p>{{ service.service_ref }}</p>
            <strong>{{ service.title }}</strong>
            <span>{{ service.next_action }}</span>
          </div>
          <StatusBadge :status="service.status" />
        </RouterLink>
      </section>
    </div>

    <div v-else class="pt-empty-state">
      <Search :size="28" />
      <h2>没有找到“{{ query }}”</h2>
      <p>尝试产品型号、功能名称或服务编号。</p>
      <button class="pt-button secondary" @click="query = ''">清空搜索</button>
    </div>
  </div>
</template>
