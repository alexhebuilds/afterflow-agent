<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Database, ExternalLink, Eye, FileText, PackageSearch, Search } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { useCatalogStore } from '../catalog'

const catalog = useCatalogStore()
const query = ref('')
const selectedId = ref('a085g00000GjKGLAA3')
const filtered = computed(() => catalog.products.filter(product => {
  const keyword = query.value.trim().toLowerCase()
  return !keyword || [product.name, product.model, product.category].some(value => value.toLowerCase().includes(keyword))
}))
const selected = computed(() => catalog.productById(selectedId.value) ?? filtered.value[0])
const resources = computed(() => selected.value ? catalog.resourcesForProduct(selected.value.product_id) : [])

watch(filtered, products => {
  if (!selected.value && products[0]) selectedId.value = products[0].product_id
})

onMounted(() => {
  void catalog.ensureResources()
})
</script>

<template>
  <div class="pt-admin-page">
    <header class="pt-admin-heading">
      <div>
        <p class="pt-kicker">PRODUCT ARCHIVE</p>
        <h1>产品档案</h1>
        <p>只读查看 eufy 官方支持站快照。业务适配状态由 TraceWeave 单独维护。</p>
      </div>
      <RouterLink v-if="selected" :to="`/prototype/products/${selected.product_id}`" class="pt-button secondary"><Eye :size="17" /> 预览买家页面</RouterLink>
    </header>

    <div class="pt-catalog-summary">
      <span><strong>{{ catalog.manifest?.counts.products ?? '—' }}</strong> 个产品</span>
      <span><strong>{{ catalog.manifest?.counts.resources ?? '—' }}</strong> 条资料</span>
      <span><Database :size="16" /> service.eufy.com 快照</span>
    </div>

    <div class="pt-admin-layout product-admin">
      <aside class="pt-admin-list">
        <label class="pt-search-field compact"><Search :size="16" /><span class="pt-sr-only">搜索产品</span><input v-model="query" placeholder="名称、型号或品类"></label>
        <button v-for="product in filtered" :key="product.product_id" :class="{ active: selected?.product_id === product.product_id }" @click="selectedId = product.product_id">
          <img :src="product.image_url" alt="">
          <div><strong>{{ product.name }}</strong><p>{{ product.model }} · {{ product.category }}</p><small>{{ product.service_supported ? '完整服务适配' : '仅资料浏览' }}</small></div>
        </button>
      </aside>

      <main v-if="selected" class="pt-product-editor">
        <section class="pt-product-editor-head">
          <img :src="selected.image_url" :alt="selected.name">
          <div>
            <p class="pt-kicker">{{ selected.category }} · {{ selected.model }}</p>
            <h2>{{ selected.name }}</h2>
            <p>{{ selected.subcategory || '官网未标注二级系列' }}</p>
            <a :href="selected.source_url" target="_blank" rel="noreferrer" class="pt-text-link">查看来源 <ExternalLink :size="15" /></a>
          </div>
        </section>

        <section class="pt-readonly-profile">
          <div><span>产品介绍</span><strong>{{ selected.description ? '已公开' : '官网未公开' }}</strong></div>
          <div><span>规格参数</span><strong>{{ selected.specs.length ? `${selected.specs.length} 项` : '官网未公开' }}</strong></div>
          <div><span>SN 说明</span><strong>{{ selected.sn_instructions ? '已公开' : '官网未公开' }}</strong></div>
          <div><span>包装清单</span><strong>{{ selected.box_contents?.length ? `${selected.box_contents.length} 项` : '官网未公开' }}</strong></div>
          <div><span>配件兼容</span><strong>{{ selected.accessory_product_ids.length ? `${selected.accessory_product_ids.length} 项` : '官网未公开' }}</strong></div>
          <div><span>完整服务流程</span><strong>{{ selected.service_supported ? '已适配' : '未适配' }}</strong></div>
        </section>

        <section class="pt-related-files">
          <div><p class="pt-kicker">LINKED RESOURCES</p><h3>关联资料 {{ resources.length }}</h3></div>
          <div v-if="catalog.resources_loading" class="pt-empty-state compact">正在加载资料索引...</div>
          <button v-for="resource in resources.slice(0, 30)" :key="resource.resource_id" @click="catalog.openResource(resource.resource_id)">
            <FileText :size="18" />
            <span><strong>{{ resource.title }}</strong><small>{{ resource.knowledge_type }} · {{ resource.resource_type }}</small></span>
            <Eye :size="16" />
          </button>
          <p v-if="resources.length > 30" class="pt-results-footnote">此处展示前 30 条，买家产品页可筛选并查看全部资料。</p>
          <RouterLink :to="`/prototype/products/${selected.product_id}`" class="pt-button secondary"><PackageSearch :size="17" /> 查看全部关联资料</RouterLink>
        </section>
      </main>
    </div>
  </div>
</template>
