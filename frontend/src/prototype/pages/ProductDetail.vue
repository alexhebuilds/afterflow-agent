<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  ArrowLeft,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  FileText,
  PlayCircle,
  ShieldCheck,
  Wrench,
} from '@lucide/vue'
import { RouterLink, useRoute } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StartServiceDialog from '../components/StartServiceDialog.vue'
import type { ResourceType } from '../types'

const PAGE_SIZE = 16
const catalog = useCatalogStore()
const route = useRoute()
const tab = ref<'overview' | 'resources' | 'faq' | 'accessories'>('overview')
const dialogOpen = ref(false)
const selectedResource = ref('')
const resourceFilter = ref('all')
const resourcePage = ref(1)
const product = computed(() => catalog.productById(String(route.params.product_id)))
const resources = computed(() => product.value ? catalog.resourcesForProduct(product.value.product_id) : [])
const faqResources = computed(() => resources.value.filter(resource =>
  ['faq', 'troubleshooting', 'error_code'].includes(resource.knowledge_type),
))
const policyResources = computed(() => resources.value.filter(resource =>
  resource.knowledge_type === 'policy' || resource.title.toLowerCase().includes('warranty'),
))
const availableTypes = computed(() => {
  const counts = new Map<string, number>()
  for (const resource of resources.value) {
    counts.set(resource.knowledge_type, (counts.get(resource.knowledge_type) ?? 0) + 1)
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1])
})
const filteredResources = computed(() => resources.value.filter(resource =>
  resourceFilter.value === 'all' || resource.knowledge_type === resourceFilter.value,
))
const totalResourcePages = computed(() => Math.max(1, Math.ceil(filteredResources.value.length / PAGE_SIZE)))
const visibleResources = computed(() => {
  const start = (resourcePage.value - 1) * PAGE_SIZE
  return filteredResources.value.slice(start, start + PAGE_SIZE)
})

const typeIcons: Record<ResourceType, typeof FileText> = {
  article: BookOpen,
  download: FileText,
  video: PlayCircle,
}

const knowledgeLabels: Record<string, string> = {
  app_guide: 'App 指引',
  compliance: '合规文件',
  error_code: '错误码',
  faq: '常见问题',
  maintenance: '维护保养',
  manual: '用户手册',
  other_document: '其他文档',
  policy: '服务政策',
  product_info: '产品信息',
  quick_start: '快速入门',
  setup_guide: '安装设置',
  troubleshooting: '故障排查',
  video: '视频教程',
}

function startFromResource(resourceId = '') {
  selectedResource.value = resourceId
  dialogOpen.value = true
}

function formatDate(value: string | null) {
  return value ? value.slice(0, 10) : '官网未标注'
}

watch(resourceFilter, () => {
  resourcePage.value = 1
})

onMounted(() => {
  void catalog.ensureResources()
})
</script>

<template>
  <div v-if="product" class="pt-product-detail">
    <div class="pt-page pt-product-intro">
      <RouterLink to="/prototype/products" class="pt-back-link"><ArrowLeft :size="16" /> 返回产品目录</RouterLink>
      <div class="pt-product-hero">
        <div class="pt-product-visual">
          <img :src="product.image_url" :alt="product.name">
          <a :href="product.source_url" target="_blank" rel="noreferrer">来自 eufy 官方支持站 <ExternalLink :size="14" /></a>
        </div>
        <div class="pt-product-copy">
          <p class="pt-kicker">{{ product.category }}{{ product.subcategory ? ` / ${product.subcategory}` : '' }} · {{ product.model }}</p>
          <h1>{{ product.name }}</h1>
          <h2>{{ product.support_counts.downloads + product.support_counts.articles + product.support_counts.videos }} 条公开支持资料</h2>
          <p v-if="product.description">{{ product.description }}</p>
          <p v-else class="pt-missing-copy">官网当前未公开结构化产品介绍，页面不做推测补全。</p>
          <div class="pt-model-status" :class="{ supported: product.service_supported }">
            <ShieldCheck :size="19" />
            <div>
              <strong>{{ product.service_supported ? '已适配完整服务流程' : '当前开放产品资料查阅' }}</strong>
              <p>{{ product.service_supported ? '可在服务轨迹中进行排障、质保核验与后续办理。' : '此型号暂未开放完整故障办理，资料仍可独立查阅。' }}</p>
            </div>
          </div>
          <div class="pt-button-row">
            <button class="pt-button primary" :disabled="!product.service_supported" @click="startFromResource()">
              <Wrench :size="17" /> 设备遇到问题
            </button>
            <button class="pt-button secondary" @click="tab = 'resources'"><BookOpen :size="17" /> 查阅资料</button>
          </div>
        </div>
      </div>
    </div>

    <div class="pt-detail-tabs-wrap">
      <nav class="pt-detail-tabs" aria-label="产品档案内容">
        <button :class="{ active: tab === 'overview' }" @click="tab = 'overview'">产品概览</button>
        <button :class="{ active: tab === 'resources' }" @click="tab = 'resources'">全部资料 {{ resources.length }}</button>
        <button :class="{ active: tab === 'faq' }" @click="tab = 'faq'">排障与问答 {{ faqResources.length }}</button>
        <button :class="{ active: tab === 'accessories' }" @click="tab = 'accessories'">配件与政策</button>
      </nav>
    </div>

    <div class="pt-page pt-detail-content">
      <section v-if="tab === 'overview'" class="pt-spec-section">
        <div class="pt-section-title">
          <div><p class="pt-kicker">PRODUCT PROFILE</p><h2>公开产品档案</h2></div>
          <p>字段直接来自 eufy 官方支持站快照。</p>
        </div>
        <dl class="pt-profile-facts">
          <div><dt>产品型号</dt><dd>{{ product.model }}</dd></div>
          <div><dt>一级品类</dt><dd>{{ product.category }}</dd></div>
          <div><dt>二级系列</dt><dd>{{ product.subcategory || '官网未标注' }}</dd></div>
          <div><dt>关联下载</dt><dd>{{ product.support_counts.downloads }}</dd></div>
          <div><dt>支持文章</dt><dd>{{ product.support_counts.articles }}</dd></div>
          <div><dt>教程视频</dt><dd>{{ product.support_counts.videos }}</dd></div>
          <div v-for="spec in product.specs" :key="spec.label"><dt>{{ spec.label }}</dt><dd>{{ spec.value }}</dd></div>
        </dl>
        <div v-if="!product.specs.length" class="pt-source-note">
          <FileText :size="17" />
          <div><strong>规格参数未公开</strong><p>官网当前没有提供该型号的结构化规格字段。</p></div>
        </div>
      </section>

      <section v-else-if="tab === 'resources'" class="pt-resource-list-section">
        <div class="pt-section-title">
          <div><p class="pt-kicker">DOCUMENTS & GUIDES</p><h2>全部官方资料</h2></div>
          <p>阅读资料不会自动标记排障步骤为已完成。</p>
        </div>
        <div class="pt-resource-toolbar">
          <label>
            <span class="pt-sr-only">资料类型</span>
            <select v-model="resourceFilter">
              <option value="all">全部类型（{{ resources.length }}）</option>
              <option v-for="[type, count] in availableTypes" :key="type" :value="type">{{ knowledgeLabels[type] || type }}（{{ count }}）</option>
            </select>
          </label>
          <span>{{ filteredResources.length }} 条资料 · 第 {{ resourcePage }} / {{ totalResourcePages }} 页</span>
        </div>
        <div v-if="catalog.resources_loading" class="pt-empty-state compact">正在加载资料索引...</div>
        <div v-else class="pt-resource-list">
          <article v-for="resource in visibleResources" :key="resource.resource_id">
            <component :is="typeIcons[resource.resource_type]" :size="21" />
            <div>
              <span>{{ knowledgeLabels[resource.knowledge_type] }} · {{ formatDate(resource.updated_at) }}</span>
              <h3>{{ resource.title }}</h3>
              <p>{{ resource.summary || `官方${resource.resource_type === 'download' ? '文档' : resource.resource_type === 'video' ? '视频' : '文章'}，打开后查看完整内容。` }}</p>
            </div>
            <div class="pt-resource-actions">
              <button class="pt-text-link" @click="catalog.openResource(resource.resource_id)">查看内容</button>
              <button v-if="product.service_supported" class="pt-icon-button" title="携带此资料发起服务" aria-label="携带此资料发起服务" @click="startFromResource(resource.resource_id)">
                <Wrench :size="17" />
              </button>
              <a v-if="resource.resource_type === 'download'" class="pt-icon-button" :href="resource.source_url" target="_blank" rel="noreferrer" title="打开官方文档" aria-label="打开官方文档">
                <Download :size="17" />
              </a>
            </div>
          </article>
        </div>
        <nav v-if="totalResourcePages > 1" class="pt-pagination" aria-label="资料分页">
          <button class="pt-icon-button" :disabled="resourcePage === 1" aria-label="上一页" @click="resourcePage--"><ChevronLeft :size="18" /></button>
          <span>{{ resourcePage }} / {{ totalResourcePages }}</span>
          <button class="pt-icon-button" :disabled="resourcePage === totalResourcePages" aria-label="下一页" @click="resourcePage++"><ChevronRight :size="18" /></button>
        </nav>
      </section>

      <section v-else-if="tab === 'faq'" class="pt-faq-section">
        <div class="pt-section-title">
          <div><p class="pt-kicker">TROUBLESHOOTING</p><h2>排障、错误码与常见问题</h2></div>
          <p>共 {{ faqResources.length }} 条官网资料。</p>
        </div>
        <button v-for="resource in faqResources.slice(0, 30)" :key="resource.resource_id" class="pt-faq-link" @click="catalog.openResource(resource.resource_id)">
          <span>{{ knowledgeLabels[resource.knowledge_type] }}</span>
          <strong>{{ resource.title }}</strong>
          <BookOpen :size="17" />
        </button>
      </section>

      <section v-else class="pt-accessory-section">
        <div>
          <p class="pt-kicker">ACCESSORIES</p>
          <h2>配件兼容关系</h2>
          <p>官网当前未公开该型号的结构化配件编码与兼容关系，TraceWeave 不做虚假补全。</p>
        </div>
        <div>
          <p class="pt-kicker">WARRANTY</p>
          <h2>保修与服务政策</h2>
          <p>公开文章只用于说明通用流程，不等于个人订单已经通过质保核验。</p>
          <button v-for="resource in policyResources" :key="resource.resource_id" class="pt-text-link" @click="catalog.openResource(resource.resource_id)">
            {{ resource.title }}
          </button>
          <p v-if="!policyResources.length" class="pt-missing-copy">官网未发布与该型号直接关联的结构化质保规则。</p>
        </div>
      </section>
    </div>

    <StartServiceDialog
      :open="dialogOpen"
      :product-id="product.product_id"
      :source="selectedResource ? '产品资料页' : '产品详情页'"
      :resource-id="selectedResource"
      @close="dialogOpen = false"
    />
  </div>

  <div v-else-if="catalog.loading" class="pt-page pt-empty-state">
    <h1>正在加载产品档案</h1>
  </div>
  <div v-else class="pt-page pt-empty-state">
    <h1>未找到这个产品</h1>
    <RouterLink to="/prototype/products" class="pt-button primary">返回产品目录</RouterLink>
  </div>
</template>
