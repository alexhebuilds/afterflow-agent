<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Circle,
  Download,
  FileText,
  Headphones,
  ImageOff,
  MessageSquarePlus,
  Package,
  PackageCheck,
  Play,
  Search,
  ShieldCheck,
  Video,
} from '@lucide/vue'
import { api, usePortal } from './store'
import { label } from './types'
import type {
  Document,
  Passage,
  ProductDetail,
  ProductList,
  ProductSummary,
} from './types'

const route = useRoute()
const router = useRouter()
const portal = usePortal()
const query = ref('')
const documents = ref<Document[]>([])
const passages = ref<Passage[]>([])
const products = ref<ProductSummary[]>([])
const product = ref<ProductDetail>()
const productTotal = ref(0)
const productOffset = ref(0)
const failedImages = ref<string[]>([])
const failedResourceImages = ref<string[]>([])
const busy = ref(false)
const error = ref('')
const language = ref('all')
const kind = ref('')
const resourcePage = ref(1)
const contactRegion = ref<'cn' | 'global'>('cn')
const contactLanguage = ref<'zh-CN' | 'en'>('zh-CN')
const recentSearches = ref<string[]>(JSON.parse(localStorage.getItem('traceweave:recent-searches') || '[]'))
const resourcePageSize = 10
const section = computed(() => route.path.split('/')[2] ?? 'search')
const productIdentifier = computed(() =>
  typeof route.params.product_id === 'string' ? route.params.product_id : '',
)
const visibleDocuments = computed(() => documents.value.filter(document =>
  language.value === 'all' || document.language.startsWith(language.value)))
const manuals = computed(() => visibleDocuments.value.filter(document => document.kind === 'manual'))
const articles = computed(() => visibleDocuments.value.filter(document => document.kind === 'article'))
const videos = computed(() => visibleDocuments.value.filter(document => document.kind === 'video'))
const resourcePages = computed(() => Math.max(1, Math.ceil(visibleDocuments.value.length / resourcePageSize)))
const displayDocuments = computed(() => {
  if (productIdentifier.value) {
    return [
      ...manuals.value.slice(0, 6),
      ...articles.value.slice(0, 6),
      ...videos.value.slice(0, 8),
    ]
  }
  const start = (resourcePage.value - 1) * resourcePageSize
  return visibleDocuments.value.slice(start, start + resourcePageSize)
})
const suggestions = computed(() => {
  const term = query.value.trim().toLocaleLowerCase()
  if (term.length < 2) return []
  return [...products.value.map(item => item.product_name), ...documents.value.map(item => item.title)]
    .filter((value, index, values) => value.toLocaleLowerCase().includes(term) && values.indexOf(value) === index)
    .slice(0, 6)
})
const orderServices = computed(() => portal.services.filter(service =>
  /订单|质保|物流|补发|换货|退款/.test(`${service.title} ${service.next_action}`)).slice(0, 5))
const catalogPage = computed(() => Math.floor(productOffset.value / 24) + 1)
const catalogPages = computed(() => Math.max(1, Math.ceil(productTotal.value / 24)))
const typeLabel = (value: string) => ({ manual: '说明书', article: '支持文章', video: '官方视频' })[value] ?? '官方资料'
const categoryLabel = (item: ProductSummary) =>
  item.second_category || item.first_category || '产品支持'
const imageAvailable = (item: ProductSummary) =>
  Boolean(item.image_url && !failedImages.value.includes(item.product_id))
const markImageUnavailable = (item: ProductSummary) => {
  if (!failedImages.value.includes(item.product_id)) {
    failedImages.value = [...failedImages.value, item.product_id]
  }
}
const resourcePageUrl = (item: Document) => item.source_url || item.url
const resourceImageAvailable = (item: Document) =>
  Boolean(item.kind === 'video'
    && item.thumbnail_url
    && !failedResourceImages.value.includes(item.id))
const markResourceImageUnavailable = (item: Document) => {
  if (!failedResourceImages.value.includes(item.id)) {
    failedResourceImages.value = [...failedResourceImages.value, item.id]
  }
}
const productIssue = computed(() => {
  if (!product.value) return '我的设备遇到了问题'
  const model = product.value.model_number ? ` ${product.value.model_number}` : ''
  return `我的 ${product.value.product_name}${model} 遇到了问题`
})

let generation = 0
async function search() {
  const current = ++generation
  busy.value = true
  error.value = ''
  try {
    if (['orders', 'contact'].includes(section.value)) {
      await portal.loadServices()
      return
    }
    if (!['search', 'manuals', 'products'].includes(section.value)) return
    if (section.value === 'products' && productIdentifier.value) {
      const data = await api<ProductDetail>(
        `/products/${encodeURIComponent(productIdentifier.value)}`,
      )
      if (current !== generation) return
      product.value = data
      products.value = [data]
      documents.value = data.resources
      passages.value = []
      return
    }

    const productRequest = section.value === 'manuals'
      ? Promise.resolve<ProductList>({ products: [], total: 0, offset: 0, limit: 0 })
      : api<ProductList>(
          `/products?q=${encodeURIComponent(query.value)}&offset=${section.value === 'products' ? productOffset.value : 0}&limit=${section.value === 'products' ? 24 : 6}`,
        )
    const resourceRequest = section.value === 'products'
      ? Promise.resolve<{ resources: Document[]; passages: Passage[] }>({ resources: [], passages: [] })
      : api<{ resources: Document[]; passages: Passage[] }>(
          `/resources?q=${encodeURIComponent(query.value)}&kind=${encodeURIComponent(kind.value)}`,
        )
    const [productData, resourceData] = await Promise.all([productRequest, resourceRequest])
    if (current !== generation) return
    product.value = undefined
    products.value = productData.products
    productTotal.value = productData.total
    documents.value = resourceData.resources
    passages.value = resourceData.passages
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    if (current === generation) busy.value = false
  }
}

async function submitSearch() {
  productOffset.value = 0
  resourcePage.value = 1
  const value = query.value.trim()
  if (value) {
    recentSearches.value = [value, ...recentSearches.value.filter(item => item !== value)].slice(0, 5)
    localStorage.setItem('traceweave:recent-searches', JSON.stringify(recentSearches.value))
  }
  const nextQuery = {
    ...(value ? { q: value } : {}),
    ...(kind.value && section.value !== 'manuals' ? { kind: kind.value } : {}),
    ...(language.value !== 'all' ? { lang: language.value } : {}),
  }
  const current = JSON.stringify(route.query)
  if (current === JSON.stringify(nextQuery)) await search()
  else await router.replace({ path: route.path, query: nextQuery })
}

async function changeCatalogPage(direction: -1 | 1) {
  const next = productOffset.value + direction * 24
  if (next < 0 || next >= productTotal.value) return
  productOffset.value = next
  await search()
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

watch(
  () => [route.path, route.params.product_id, route.query.q, route.query.kind, route.query.lang],
  () => {
    query.value = typeof route.query.q === 'string' ? route.query.q.slice(0, 500) : ''
    kind.value = section.value === 'manuals'
      ? 'manual'
      : typeof route.query.kind === 'string' ? route.query.kind : ''
    language.value = typeof route.query.lang === 'string' ? route.query.lang : 'all'
    productOffset.value = 0
    resourcePage.value = 1
    void search()
  },
  { immediate: true },
)
</script>

<template>
  <div class="page resources-page" :class="`resource-page-${section}`">
    <RouterLink v-if="portal.returnServiceRef && !['orders', 'contact'].includes(section)" :to="`/support/services/${portal.returnServiceRef}`" class="resource-return" @click="portal.clearReturnService()"><ArrowLeft :size="15" />返回本次服务</RouterLink>
    <template v-if="section === 'orders'">
      <div class="resource-breadcrumb"><RouterLink to="/support/products">产品目录</RouterLink><span>/</span><span>订单与质保</span></div>
      <div class="order-page-heading"><div><h1>订单与质保核验</h1><p>先验证订单归属，再查看购买渠道、质保状态与可办理路径。</p></div><span class="badge"><Circle :size="10" /> 按服务单独核验</span></div>
      <div class="order-page-grid">
        <section class="panel order-verification">
          <header class="order-verification-head">
            <div class="order-icon"><PackageCheck :size="25" /></div>
            <RouterLink :to="{ path: '/support/start', query: { issue: '请帮我核验订单归属、购买渠道和质保状态' } }" class="button primary">开始验证归属 <ArrowRight :size="16" /></RouterLink>
          </header>
          <h2>在同一项服务中完成核验</h2>
          <ol>
            <li><span>1</span><div><strong>建立服务</strong><small>保留问题描述和产品型号</small></div></li>
            <li><span>2</span><div><strong>提交脱敏凭证</strong><small>订单号、邮箱或购买截图均可</small></div></li>
            <li><span>3</span><div><strong>核验后继续办理</strong><small>结果和授权范围会写入服务轨迹</small></div></li>
          </ol>
        </section>
        <aside class="order-side">
          <section class="panel"><ShieldCheck :size="22" /><h2>隐私与授权</h2><p>仅在当前服务内保存脱敏材料。查询授权可撤回，工作人员内部备注不会显示给买家。</p></section>
          <section class="panel"><h2>建议准备</h2><ul><li>订单号或购买邮箱</li><li>购买凭证截图（可选）</li><li>设备型号（可在产品目录中查找）</li></ul></section>
        </aside>
      </div>
      <section class="panel order-flow" aria-labelledby="order-flow-title">
        <h2 id="order-flow-title">核验流程与 AI 分工</h2>
        <p class="order-flow-intro">核验按固定流水线执行：AI 负责理解问题、提取订单信息并逐项追问；订单归属、经销商授权与质保结论由独立的规则工具判定，AI 不直接决定资格。</p>
        <ol class="flow-spine">
          <li><span class="flow-tag user">用户</span><div><strong>发起核验服务</strong><small>问题描述、订单号或购买邮箱</small></div></li>
          <li><span class="flow-tag ai">AI</span><div><strong>理解与提取</strong><small>识别订单号、购买国家、商家与产品型号，缺失信息逐项追问</small></div></li>
          <li><span class="flow-tag tool">工具</span><div><strong>订单归属查询</strong><small>授权后查询订单数据，未授权不展示订单详情</small></div></li>
        </ol>
        <div class="flow-branches">
          <div class="flow-branch">
            <h3>订单命中</h3>
            <ol>
              <li><span class="flow-tag rule">规则</span><div><strong>渠道与经销商核验</strong><small>国家精确匹配 + 商家名称匹配，输出授权或非授权</small></div></li>
              <li><span class="flow-tag rule">规则</span><div><strong>质保判定</strong><small>比对质保结束日期；渠道授权与质保独立判断</small></div></li>
              <li><span class="flow-tag system">分流</span><div><strong>可办理路径</strong><small>授权且在保：排障、补发、换货；非授权：基础排障并引导联系购买渠道</small></div></li>
            </ol>
          </div>
          <div class="flow-branch">
            <h3>订单未命中</h3>
            <ol>
              <li><span class="flow-tag user">用户</span><div><strong>上传脱敏购买凭证</strong><small>订单号、邮箱或购买截图均可</small></div></li>
              <li><span class="flow-tag staff">人工</span><div><strong>工作人员核实归属</strong><small>核实结果写入服务轨迹，再继续渠道与质保核验</small></div></li>
            </ol>
            <p class="flow-note">退款诉求一律登记人工审核，不由 AI 自动通过。</p>
          </div>
        </div>
        <footer class="flow-legend" aria-label="角色说明">
          <span><em class="flow-tag user">用户</em>提供材料并确认方案</span>
          <span><em class="flow-tag ai">AI</em>理解、提取与追问</span>
          <span><em class="flow-tag tool">工具</em>结构化数据查询</span>
          <span><em class="flow-tag rule">规则</em>确定性资格判定</span>
          <span><em class="flow-tag staff">人工</em>凭证核实与审核</span>
        </footer>
      </section>
      <section class="order-service-list" aria-labelledby="order-service-title">
        <header><div><h2 id="order-service-title">继续已有核验</h2><p>订单、质保和办理结果只在对应服务内展示。</p></div><RouterLink to="/support/services" class="text-link">全部服务 <ArrowRight :size="15" /></RouterLink></header>
        <div v-if="orderServices.length" class="order-service-rows">
          <RouterLink v-for="item in orderServices" :key="item.service_ref" :to="`/support/services/${item.service_ref}`">
            <span><strong>{{ item.title }}</strong><small>{{ item.product }} · {{ item.next_action }}</small></span>
            <span class="badge" :class="item.status">{{ label(item.status) }}</span>
            <ArrowRight :size="16" />
          </RouterLink>
        </div>
        <p v-else class="empty">当前没有可继续的订单或质保核验服务。</p>
      </section>
    </template>

    <template v-else-if="section === 'contact'">
      <section class="contact-heading"><div class="eyebrow">CONTACT SUPPORT</div><h1>让问题接着往下处理</h1><p>人工接力会继承已有描述、材料和处理步骤，不需要重新说明。</p></section>
      <div id="preferences" class="contact-preferences">
        <label>地区<select v-model="contactRegion"><option value="cn">中国大陆</option><option value="global">其他地区</option></select></label>
        <label>沟通语言<select v-model="contactLanguage"><option value="zh-CN">简体中文</option><option value="en">English</option></select></label>
      </div>
      <div class="contact-action-grid">
        <article class="contact-action primary-contact"><Headphones :size="25" /><div><h2>站内人工接力</h2><p>打开已有服务请求工作人员协助；描述、材料、已尝试步骤和回复会继续保留。</p><small>可随时提交，接入状态以服务详情为准</small></div><RouterLink to="/support/services" class="button primary">查看我的服务 <ArrowRight :size="16" /></RouterLink></article>
        <article class="contact-action"><MessageSquarePlus :size="25" /><div><h2>第一次联系我们</h2><p>先描述问题建立服务，再按需要补充图片、PDF 或购买凭证。</p></div><RouterLink to="/support/start" class="button">开始一项服务 <ArrowRight :size="16" /></RouterLink></article>
        <article v-if="contactRegion === 'cn'" class="contact-action"><Headphones :size="25" /><div><h2>官方客服热线</h2><p><a href="tel:+864000550036">+86 400 0550 036</a></p><small>周一至周五 09:00–17:30；节假日安排以官方页面为准</small></div><a class="button" href="tel:+864000550036">拨打电话</a></article>
        <article class="contact-action"><BookOpen :size="25" /><div><h2>官方邮件与在线支持</h2><p v-if="contactRegion === 'cn'"><a href="mailto:ced-cn@anker.com">ced-cn@anker.com</a></p><p v-else>不同地区的邮箱、热线和在线服务时间不同，请在官方页面选择所在地区。</p><small>{{ contactLanguage === 'zh-CN' ? '提交前请移除不必要的个人信息。' : 'Remove unnecessary personal data before submitting.' }}</small></div><a class="button" href="https://service.eufy.com/" target="_blank" rel="noopener noreferrer">打开官方联系页 <ArrowUpRight :size="15" /></a></article>
      </div>
      <div class="official-support"><div><ShieldCheck :size="21" /><span><strong>品牌官方支持</strong><small>需要使用品牌官方渠道时，可前往 eufy 支持中心。</small></span></div><a class="text-link" href="https://service.eufy.com/" target="_blank" rel="noopener noreferrer">打开 eufy 官方支持 <ArrowUpRight :size="15" /></a></div>
    </template>

    <template v-else-if="section === 'products' && productIdentifier">
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-else-if="busy" class="empty" role="status">正在读取产品档案…</p>
      <template v-else-if="product">
        <div class="resource-breadcrumb"><RouterLink to="/support/search">帮助资料</RouterLink><span>/</span><RouterLink to="/support/products">产品目录</RouterLink><span>/</span><span>{{ product.product_name }}</span></div>
        <section class="product-record">
          <div class="product-record-media">
            <img v-if="imageAvailable(product)" :src="product.image_url!" :alt="`${product.product_name}${product.model_number ? ` ${product.model_number}` : ''} 产品图`" @error="markImageUnavailable(product)">
            <div v-else class="product-image-placeholder"><ImageOff :size="28" /><span>暂无产品图</span></div>
          </div>
          <div class="product-record-copy">
            <div class="product-tags"><span>{{ categoryLabel(product) }}</span><span>{{ product.model_number ? `型号 ${product.model_number}` : '型号未公开' }}{{ product.brand ? ` · ${product.brand}` : '' }}</span></div>
            <h1>{{ product.product_name }}</h1>
            <p>{{ product.description || '查看该产品适用的官方说明书与支持文章，发起服务时会自动携带产品型号和当前问题。' }}</p>
            <small>支持资料 {{ visibleDocuments.length }} 篇 · 说明书 {{ manuals.length }} · 支持文章 {{ articles.length }} · 官方视频 {{ videos.length }}</small>
            <div class="button-row"><RouterLink :to="{ path: '/support/start', query: { issue: productIssue, product_id: product.product_id } }" class="button primary"><MessageSquarePlus :size="16" />问问这个产品</RouterLink><a v-if="product.source_product_url" :href="product.source_product_url" target="_blank" rel="noopener noreferrer" class="button"><BookOpen :size="16" />官方产品页</a></div>
          </div>
        </section>
        <nav class="product-tabs" aria-label="产品资料分类"><span class="active">概览</span><RouterLink :to="{ path: '/support/manuals', query: { q: product.model_number || product.product_name } }">说明书</RouterLink><RouterLink :to="{ path: '/support/search', query: { q: product.model_number || product.product_name } }">支持文章</RouterLink></nav>
        <div class="product-detail-grid">
          <section class="product-documents">
            <header><h2>说明书、支持文章与官方视频</h2><span>按语言与版本分别标注</span></header>
            <article v-for="document in displayDocuments" :key="document.id" class="product-document-row resource-document-card" :class="{ video: document.kind === 'video' }">
              <div v-if="document.kind === 'video'" class="resource-thumbnail">
                <img v-if="resourceImageAvailable(document)" :src="document.thumbnail_url!" :alt="`${document.title} 视频缩略图`" loading="lazy" @error="markResourceImageUnavailable(document)">
                <div v-else><Video :size="20" /><span>官方视频</span></div>
              </div>
              <div class="resource-document-copy"><h3>{{ document.title }}</h3><small>{{ typeLabel(document.kind) }} · {{ document.language || '原文语言' }}{{ document.indexed ? ' · 支持正文检索' : '' }}</small></div>
              <div class="resource-document-actions">
                <a v-if="resourcePageUrl(document)" :href="resourcePageUrl(document) || undefined" target="_blank" rel="noopener noreferrer">{{ document.kind === 'video' ? '查看官方页面' : document.kind === 'manual' ? '查看官方文档' : '查看支持文章' }} <ArrowUpRight :size="14" /></a>
                <a v-if="document.download_url" :href="document.download_url" target="_blank" rel="noopener noreferrer"><Download :size="14" />下载原文</a>
                <a v-if="document.video_url" :href="document.video_url" target="_blank" rel="noopener noreferrer"><Play :size="14" />播放官方视频</a>
              </div>
            </article>
            <div v-if="!visibleDocuments.length" class="empty">当前没有可展示的官方资料。</div>
          </section>
          <aside class="product-order-card">
            <h2>订单与质保</h2>
            <span class="badge"><Circle :size="10" /> 未验证归属</span>
            <p>验证购买归属后，才会展示国家、商家、渠道授权与质保结果；查询异常不会显示为“没有订单”。</p>
            <RouterLink to="/support/orders" class="button primary">开始验证归属</RouterLink>
          </aside>
        </div>
      </template>
    </template>

    <template v-else-if="section === 'products'">
      <section class="catalog-heading">
        <div><div class="eyebrow">PRODUCT CATALOG</div><h1>产品支持目录</h1><p>按产品名称、型号或品类查找官方资料。</p></div>
        <form class="resource-search catalog-search" @submit.prevent="submitSearch"><Search :size="19" /><label class="sr-only" for="catalog-query">搜索产品</label><input id="catalog-query" v-model="query" placeholder="搜索产品或型号" maxlength="200"><button class="button primary" :disabled="busy">搜索</button></form>
      </section>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="busy" class="empty" role="status">正在读取产品目录…</p>
      <template v-else>
        <div class="catalog-result-meta"><span>共 {{ productTotal }} 个产品</span><span v-if="productTotal">第 {{ catalogPage }} / {{ catalogPages }} 页</span></div>
        <div v-if="products.length" class="product-catalog-grid">
          <RouterLink v-for="item in products" :key="item.product_id" :to="`/support/products/${item.product_id}`" class="product-catalog-card">
            <div class="product-catalog-media"><img v-if="imageAvailable(item)" :src="item.image_url!" :alt="`${item.product_name} 产品图`" loading="lazy" @error="markImageUnavailable(item)"><div v-else class="product-image-placeholder"><Package :size="28" /><span>暂无产品图</span></div></div>
            <div><span>{{ categoryLabel(item) }}</span><h2>{{ item.product_name }}</h2><p>{{ item.model_number || '型号未公开' }}</p></div>
            <ArrowRight :size="17" />
          </RouterLink>
        </div>
        <div v-else class="empty bordered"><Package :size="30" /><h2>没有找到匹配产品</h2><p>请尝试输入完整型号或更短的产品名称。</p></div>
        <nav v-if="catalogPages > 1" class="catalog-pagination" aria-label="产品目录分页"><button class="button" :disabled="productOffset === 0" @click="changeCatalogPage(-1)">上一页</button><span>{{ catalogPage }} / {{ catalogPages }}</span><button class="button" :disabled="productOffset + 24 >= productTotal" @click="changeCatalogPage(1)">下一页</button></nav>
      </template>
    </template>

    <template v-else>
      <section class="help-search-panel">
        <h1>{{ section === 'manuals' ? '说明书与使用指南' : '帮助资料' }}</h1>
        <p>搜索产品、说明书、支持文章与官方视频；结果会标注版本与语言，资料原文语言与界面语言相互独立。</p>
        <form class="resource-search" @submit.prevent="submitSearch"><Search :size="20" /><label class="sr-only" for="resource-query">搜索产品资料</label><input id="resource-query" v-model="query" list="resource-suggestions" placeholder="输入现象或关键词，例如：S1 Pro 充不上电" maxlength="500"><datalist id="resource-suggestions"><option v-for="item in suggestions" :key="item" :value="item" /></datalist><button class="button primary" :disabled="busy">搜索</button></form>
        <div v-if="recentSearches.length" class="recent-searches"><span>最近搜索</span><button v-for="item in recentSearches" :key="item" type="button" @click="query = item; submitSearch()">{{ item }}</button></div>
        <div class="filters"><span>筛选</span><label>类型<select v-model="kind" @change="submitSearch"><option value="">全部</option><option value="manual">说明书</option><option value="article">支持文章</option><option value="video">官方视频</option></select></label><label>语言<select v-model="language" @change="submitSearch"><option value="all">全部语言</option><option value="zh">简体中文</option><option value="en">English</option></select></label></div>
      </section>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p v-if="busy" class="empty" role="status">正在检索资料…</p>
      <div v-else class="help-results-layout">
        <main class="help-results">
          <section v-if="section !== 'manuals'" class="product-results">
            <h2>产品（{{ productTotal }}）</h2>
            <div v-if="products.length" class="help-product-list">
              <RouterLink v-for="item in products" :key="item.product_id" :to="`/support/products/${item.product_id}`" class="help-product-row"><img v-if="imageAvailable(item)" :src="item.image_url!" :alt="`${item.product_name} 产品图`" loading="lazy" @error="markImageUnavailable(item)"><div v-else class="product-image-placeholder"><Package :size="24" /><span>暂无产品图</span></div><div><h3>{{ item.product_name }}</h3><p>品类：{{ categoryLabel(item) }} · 型号 {{ item.model_number || '未公开' }}</p><span>设备遇到问题　查阅资料</span></div><ArrowRight :size="17" /></RouterLink>
            </div>
          </section>
          <section v-if="passages.length" class="passages"><h2>说明书中的相关内容（{{ passages.length }}）</h2><article v-for="passage in passages" :key="passage.id" class="passage"><div class="eyebrow">原文摘录{{ passage.page ? ` · 第 ${passage.page} 页` : '' }}</div><p>{{ passage.content }}</p><a v-if="passage.url" :href="passage.url" target="_blank" rel="noopener noreferrer" class="text-link">{{ passage.title }} <ArrowUpRight :size="15" /></a></article></section>
          <section class="resource-results">
            <h2>{{ section === 'manuals' ? '说明书' : '官方资料与视频' }}（{{ visibleDocuments.length }}）</h2>
            <div v-if="!visibleDocuments.length && !passages.length && !error" class="empty bordered"><BookOpen :size="30" /><h3>没有找到匹配资料</h3><p>试试更短的关键词，或直接描述设备问题。</p></div>
            <div class="document-list">
              <article v-for="document in displayDocuments" :key="document.id" class="document-row resource-document-card" :class="{ video: document.kind === 'video' }">
                <div v-if="document.kind === 'video'" class="resource-thumbnail">
                  <img v-if="resourceImageAvailable(document)" :src="document.thumbnail_url!" :alt="`${document.title} 视频缩略图`" loading="lazy" @error="markResourceImageUnavailable(document)">
                  <div v-else><Video :size="20" /><span>官方视频</span></div>
                </div>
                <span class="document-kind">{{ typeLabel(document.kind) }}</span>
                <div class="resource-document-copy"><h3>{{ document.title }}</h3><p v-if="document.indexed">可检索官方原文，打开后核对适用版本与操作条件。</p><small>{{ document.language || '原文语言' }}{{ document.indexed ? ' · 支持正文检索' : ' · 官方外部资源' }}</small></div>
                <div class="resource-document-actions">
                  <a v-if="resourcePageUrl(document)" :href="resourcePageUrl(document) || undefined" target="_blank" rel="noopener noreferrer">{{ document.kind === 'video' ? '查看官方页面' : document.kind === 'manual' ? '查看官方文档' : '查看支持文章' }} <ArrowUpRight :size="14" /></a>
                  <a v-if="document.download_url" :href="document.download_url" target="_blank" rel="noopener noreferrer"><Download :size="14" />下载原文</a>
                  <a v-if="document.video_url" :href="document.video_url" target="_blank" rel="noopener noreferrer"><Play :size="14" />播放官方视频</a>
                </div>
              </article>
            </div>
            <nav v-if="resourcePages > 1" class="resource-pagination" aria-label="资料结果分页"><button class="icon-button" :disabled="resourcePage === 1" aria-label="上一页资料" @click="resourcePage--"><ChevronLeft :size="16" /></button><span>{{ resourcePage }} / {{ resourcePages }}</span><button class="icon-button" :disabled="resourcePage === resourcePages" aria-label="下一页资料" @click="resourcePage++"><ChevronRight :size="16" /></button></nav>
          </section>
        </main>
        <aside class="help-side">
          <section><h2>没找到答案？</h2><p>可以用当前搜索内容直接发起服务，不必重新描述问题。</p><RouterLink :to="{ path: '/support/start', query: { issue: query || '我没有在帮助资料中找到答案' } }" class="button primary"><MessageSquarePlus :size="15" />携带当前搜索发起服务</RouterLink><RouterLink to="/support/contact" class="button">联系支持</RouterLink></section>
          <section><h2>热门资料</h2><RouterLink :to="{ path: '/support/search', query: { q: '日常保养' } }"><FileText :size="15" />扫地机器人日常保养清单</RouterLink><RouterLink to="/support/orders"><FileText :size="15" />订单质保核验需要准备什么</RouterLink><RouterLink :to="{ path: '/support/search', query: { q: '耗材更换' } }"><FileText :size="15" />配件更换与耗材说明</RouterLink></section>
        </aside>
      </div>
    </template>
  </div>
</template>
