<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import {
  ArrowRight,
  Baby,
  BookOpen,
  BotMessageSquare,
  Box,
  Broom,
  Cctv,
  FileText,
  Headphones,
  Leaf,
  LockKeyhole,
  Package,
  RobotVacuum,
  Search,
  ShieldCheck,
} from '@lucide/vue'
import { api } from './store'
import type { ProductList, ProductSummary } from './types'

const router = useRouter()
const query = ref('')
const featuredProducts = ref<ProductSummary[]>([])
const categoryProducts = ref<Record<string, ProductSummary | undefined>>({})
const failedImages = ref<string[]>([])
const catalogLoading = ref(true)

const popularSearches = [
  { title: 'S1 Pro 充不上电', query: 'S1 Pro 充不上电' },
  { title: 'X10 Pro Omni 建图', query: 'X10 Pro Omni 建图' },
  { title: '更换电池', query: '更换电池' },
  { title: 'App 连接', query: 'App 连接' },
]

const supportSections = [
  { title: '产品', description: '按品类与型号查找', to: '/support/products', icon: Box },
  { title: '支持文章', description: '搜索故障与操作解答', to: '/support/search', icon: FileText },
  { title: '说明书', description: '核对语言与版本', to: '/support/manuals', icon: BookOpen },
  { title: '智能服务', description: '描述问题继续处理', to: '/support/start', icon: BotMessageSquare },
]

const categories = [
  { key: 'robovac', title: '扫地机器人', query: 'RoboVac', category: 'RoboVac', icon: RobotVacuum },
  { key: 'homevac', title: '手持吸尘器', query: 'HomeVac', category: 'HomeVac', icon: Broom },
  { key: 'camera', title: '安防摄像机', query: 'Battery Camera', category: 'Battery Camera', icon: Cctv },
  { key: 'lock', title: '智能门锁', query: 'Smart Lock', category: 'Smart Lock', icon: LockKeyhole },
  { key: 'baby', title: '智能育儿', query: 'Baby Monitor', category: 'Baby Monitor', icon: Baby },
  { key: 'accessories', title: '配件', query: 'Accessories', category: 'Accessories', icon: Package },
]

const featuredProductIds = [
  'a085g00000GjKGLAA3',
  'a085g00000BdaluAAB',
  'a08J1000000YA74IAG',
  'a08J1000000YPFQIA4',
]

function search() {
  const value = query.value.trim()
  void router.push({ path: '/support/search', query: value ? { q: value } : {} })
}

function imageAvailable(product?: ProductSummary) {
  return Boolean(product?.image_url && !failedImages.value.includes(product.product_id))
}

function markImageUnavailable(product?: ProductSummary) {
  if (product && !failedImages.value.includes(product.product_id)) {
    failedImages.value = [...failedImages.value, product.product_id]
  }
}

function supportDescription(product: ProductSummary) {
  const counts = product.support_counts
  const total = Object.values(counts).reduce((sum, count) => sum + Number(count || 0), 0)
  return total ? `${total} 项官方支持资料` : '查看产品支持资料'
}

onMounted(async () => {
  const requests = [
    ...featuredProductIds.map(id => api<ProductSummary>(`/products/${id}`)),
    ...categories.map(item => api<ProductList>(
      `/products?category=${encodeURIComponent(item.category)}&offset=0&limit=1`,
    )),
  ]
  const results = await Promise.allSettled(requests)
  featuredProducts.value = results
    .slice(0, featuredProductIds.length)
    .flatMap(result => result.status === 'fulfilled' ? [result.value as ProductSummary] : [])
  const categoryResults = results.slice(featuredProductIds.length)
  categoryProducts.value = Object.fromEntries(categories.map((item, index) => {
    const result = categoryResults[index]
    return [
      item.key,
      result?.status === 'fulfilled'
        ? (result.value as ProductList).products[0]
        : undefined,
    ]
  }))
  catalogLoading.value = false
})
</script>

<template>
  <div class="support-home-page">
    <section class="support-center-hero">
      <div class="support-center-hero-copy">
        <div class="eyebrow">EUFY SUPPORT CENTER</div>
        <h1>eufy 产品支持中心</h1>
        <p>查找产品、说明书和官方解答，让每个智能家居问题都有清晰的下一步。</p>
        <form class="support-center-search" role="search" @submit.prevent="search">
          <Search :size="20" />
          <label class="sr-only" for="support-home-query">搜索产品、问题或关键词</label>
          <input id="support-home-query" v-model="query" placeholder="搜索产品、问题或关键词" maxlength="500">
          <button class="button primary">搜索</button>
        </form>
        <div class="support-popular-searches">
          <span>热门搜索：</span>
          <RouterLink v-for="item in popularSearches" :key="item.title" :to="{ path: '/support/search', query: { q: item.query } }">{{ item.title }}</RouterLink>
        </div>
      </div>
      <figure class="support-center-hero-media">
        <img src="/support-hero-scene.png" alt="明亮客厅中的 eufy 扫地机器人">
      </figure>
    </section>

    <nav class="support-center-sections" aria-label="支持中心分类">
      <RouterLink v-for="item in supportSections" :key="item.title" :to="item.to">
        <component :is="item.icon" :size="23" />
        <span><strong>{{ item.title }}</strong><small>{{ item.description }}</small></span>
        <ArrowRight :size="17" />
      </RouterLink>
    </nav>

    <section class="home-product-finder" aria-labelledby="find-product-title">
      <header>
        <div><h2 id="find-product-title">查找你的产品</h2><p>选择产品品类开始查找。</p></div>
        <RouterLink to="/support/products" class="text-link">查看全部产品 <ArrowRight :size="15" /></RouterLink>
      </header>
      <div class="home-category-grid">
        <RouterLink
          v-for="item in categories"
          :key="item.key"
          :to="{ path: '/support/products', query: { q: item.query } }"
          class="home-category-item"
        >
          <span class="home-category-media">
            <img
              v-if="imageAvailable(categoryProducts[item.key])"
              :src="categoryProducts[item.key]!.image_url!"
              :alt="`${item.title}产品图`"
              @error="markImageUnavailable(categoryProducts[item.key])"
            >
            <component v-else :is="item.icon" :size="31" />
          </span>
          <strong>{{ item.title }}</strong>
        </RouterLink>
      </div>
    </section>

    <section class="home-featured-products" aria-labelledby="featured-products-title">
      <header>
        <h2 id="featured-products-title">热门 eufy 产品</h2>
        <RouterLink to="/support/products" class="text-link">查看全部产品 <ArrowRight :size="15" /></RouterLink>
      </header>
      <div v-if="featuredProducts.length" class="home-featured-grid">
        <RouterLink
          v-for="product in featuredProducts"
          :key="product.product_id"
          :to="`/support/products/${product.product_id}`"
          class="home-featured-card"
        >
          <span class="home-featured-media">
            <img
              v-if="imageAvailable(product)"
              :src="product.image_url!"
              :alt="`${product.product_name} 产品图`"
              @error="markImageUnavailable(product)"
            >
            <Package v-else :size="36" />
          </span>
          <span class="home-featured-copy">
            <strong>{{ product.product_name }}</strong>
            <small>{{ product.model_number || '型号未公开' }} · {{ supportDescription(product) }}</small>
            <span>查看支持 <ArrowRight :size="14" /></span>
          </span>
        </RouterLink>
      </div>
      <div v-else-if="catalogLoading" class="home-product-loading" role="status">正在读取产品目录…</div>
      <div v-else class="home-product-loading">产品目录暂时不可用，仍可使用上方搜索查找资料。</div>
    </section>

    <section class="support-promise-band">
      <div class="support-promise-copy">
        <Leaf :size="35" />
        <span><strong>更清晰、更可靠的智能家居支持</strong><p>产品资料、服务进度和人工接力始终保留在同一条服务轨迹中。</p></span>
      </div>
      <div class="support-promise-points">
        <span><Headphones :size="22" />可靠接力</span>
        <span><BookOpen :size="22" />来源明确</span>
        <span><ShieldCheck :size="22" />隐私优先</span>
      </div>
    </section>
  </div>
</template>
