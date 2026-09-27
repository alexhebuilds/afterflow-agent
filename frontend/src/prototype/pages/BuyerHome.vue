<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  ArrowRight,
  ChevronRight,
  ClipboardList,
  FileSearch,
  ImagePlus,
  PackageCheck,
  RotateCcw,
  Search,
  Wrench,
} from '@lucide/vue'
import { RouterLink } from 'vue-router'
import { useCatalogStore } from '../catalog'
import StartServiceDialog from '../components/StartServiceDialog.vue'
import StatusBadge from '../components/StatusBadge.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const issue = ref('')
const productId = ref('a085g00000GjKGLAA3')
const files = ref<string[]>([])
const dialogOpen = ref(false)
const dialogIntent = ref('故障排查')
const dialogSource = ref('首页问题入口')

const heroProduct = computed(() => catalog.productById('a085g00000GjKGLAA3'))
const selectedProduct = computed(() => catalog.productById(productId.value))
const activeServices = computed(() => store.activeServices.slice(0, 2))

function openStart(intent: string, source: string, preset = '') {
  dialogIntent.value = intent
  dialogSource.value = source
  if (preset) issue.value = preset
  dialogOpen.value = true
}

function pickFiles(event: Event) {
  const input = event.target as HTMLInputElement
  files.value = Array.from(input.files ?? []).map(file => file.name)
}
</script>

<template>
  <div class="pt-buyer-page">
    <section class="pt-home-hero">
      <div class="pt-home-copy">
        <p class="pt-kicker">AI NATIVE SUPPORT CENTER</p>
        <h1>把问题说清楚，<br><span>后面的处理不用从头再来。</span></h1>
        <p>从排障、质保核验到人工办理，所有事实、资料和下一步都留在同一条服务轨迹里。</p>
      </div>

      <div class="pt-start-workspace">
        <div class="pt-start-heading">
          <div>
            <p class="pt-kicker">开始处理</p>
            <h2>设备遇到了什么情况？</h2>
          </div>
          <span class="pt-step-label">01 / 描述问题</span>
        </div>
        <label class="pt-sr-only" for="home-product">选择产品</label>
        <select id="home-product" v-model="productId">
          <option v-for="product in catalog.products" :key="product.product_id" :value="product.product_id">
            {{ product.name }} · {{ product.model }}{{ product.service_supported ? '' : '（资料可查）' }}
          </option>
        </select>
        <label class="pt-sr-only" for="home-issue">问题描述</label>
        <textarea id="home-issue" v-model="issue" rows="5" placeholder="例如：清洁时滚筒区域持续异响，重新启动后仍未恢复" />
        <div class="pt-start-tools">
          <label class="pt-upload-button">
            <ImagePlus :size="18" />
            添加图片或视频
            <input type="file" multiple accept="image/*,video/*" @change="pickFiles">
          </label>
          <span>{{ files.length ? `已选 ${files.length} 个文件` : '可稍后在服务中补充' }}</span>
          <button class="pt-button primary" :disabled="!issue.trim() || !selectedProduct?.service_supported" @click="openStart('故障排查', '首页问题入口')">
            继续确认 <ArrowRight :size="17" />
          </button>
        </div>
        <p v-if="selectedProduct && !selectedProduct.service_supported" class="pt-field-error">该型号当前仅开放官方资料浏览，完整服务流程暂未适配。</p>
      </div>

      <img v-if="heroProduct" class="pt-hero-product" :src="heroProduct.image_url" :alt="heroProduct.name">
    </section>

    <section v-if="activeServices.length" class="pt-section pt-current-services">
      <div class="pt-section-title">
        <div>
          <p class="pt-kicker">CONTINUE</p>
          <h2>先处理未完成的事项</h2>
        </div>
        <RouterLink to="/prototype/services" class="pt-text-link">查看全部服务 <ArrowRight :size="15" /></RouterLink>
      </div>
      <div class="pt-service-strip">
        <RouterLink v-for="service in activeServices" :key="service.service_ref" :to="`/prototype/services/${service.service_ref}`">
          <span class="pt-service-number">{{ service.service_ref.slice(-3) }}</span>
          <div>
            <div class="pt-row-heading">
              <strong>{{ service.title }}</strong>
              <StatusBadge :status="service.status" />
            </div>
            <p><b>下一步：</b>{{ service.next_action }}</p>
          </div>
          <ChevronRight :size="20" />
        </RouterLink>
      </div>
    </section>

    <section class="pt-section">
      <div class="pt-section-title">
        <div>
          <p class="pt-kicker">QUICK ACCESS</p>
          <h2>按要办的事直接进入</h2>
        </div>
        <p>查询不会创建服务，办理会在确认后建立轨迹。</p>
      </div>
      <div class="pt-action-grid">
        <RouterLink to="/prototype/orders">
          <PackageCheck :size="23" />
          <strong>订单与发票</strong>
          <p>查询订单、发票与公开质保信息</p>
          <span>直接查询 <ChevronRight :size="15" /></span>
        </RouterLink>
        <button @click="openStart('寄修申请', '快捷入口：自助报修', '设备出现故障，希望先排查并在必要时申请寄修')">
          <Wrench :size="23" />
          <strong>自助报修</strong>
          <p>先确认问题，再衔接排障与寄修</p>
          <span>确认后发起 <ChevronRight :size="15" /></span>
        </button>
        <button @click="openStart('退货申请', '快捷入口：退货', '希望核对订单条件并申请退货')">
          <RotateCcw :size="23" />
          <strong>退货申请</strong>
          <p>核对条件、材料与后续回执</p>
          <span>确认后发起 <ChevronRight :size="15" /></span>
        </button>
        <RouterLink to="/prototype/services">
          <ClipboardList :size="23" />
          <strong>我的服务</strong>
          <p>查看进行中与已结束的服务轨迹</p>
          <span>查看记录 <ChevronRight :size="15" /></span>
        </RouterLink>
      </div>
    </section>

    <section class="pt-product-band">
      <div>
        <p class="pt-kicker">PRODUCT ARCHIVE</p>
        <h2>只是想找说明书或教程？</h2>
        <p>产品资料可以独立浏览，不需要发起售后。参数、手册、教程、FAQ 和保修政策来自同一份产品档案。</p>
        <div class="pt-button-row">
          <RouterLink to="/prototype/products" class="pt-button primary"><FileSearch :size="17" /> 浏览全部产品</RouterLink>
          <RouterLink to="/prototype/search" class="pt-button secondary"><Search :size="17" /> 搜索资料</RouterLink>
        </div>
      </div>
      <div class="pt-archive-index">
        <span><b>{{ catalog.manifest?.counts.products ?? '—' }}</b> 官网产品</span>
        <span><b>{{ catalog.manifest?.counts.resources ?? '—' }}</b> 公开资料</span>
        <span><b>{{ catalog.manifest?.service_supported_product_ids.length ?? '—' }}</b> 完整服务适配型号</span>
      </div>
    </section>

    <StartServiceDialog
      :open="dialogOpen"
      :product-id="productId"
      :intent="dialogIntent"
      :source="dialogSource"
      :initial-title="issue"
      @close="dialogOpen = false"
    />
  </div>
</template>
