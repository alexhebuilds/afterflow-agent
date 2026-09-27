<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, FileDown, PackageCheck, Search, ShieldCheck, Wrench } from '@lucide/vue'
import { useCatalogStore } from '../catalog'
import StartServiceDialog from '../components/StartServiceDialog.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const catalog = useCatalogStore()
const orderInput = ref('')
const emailInput = ref('')
const state = ref<'idle' | 'loading' | 'found' | 'empty' | 'error'>('idle')
const dialogOpen = ref(false)
const order = computed(() => store.orders[0])
const product = computed(() => catalog.productById(order.value.product_id))

function lookup() {
  if (!orderInput.value.trim() || !emailInput.value.trim()) return
  state.value = 'loading'
  window.setTimeout(() => {
    if (orderInput.value.toLowerCase().includes('error')) state.value = 'error'
    else if (orderInput.value.toLowerCase().includes('none')) state.value = 'empty'
    else state.value = 'found'
  }, 550)
}
</script>

<template>
  <div class="pt-page pt-orders-page">
    <header class="pt-page-heading compact">
      <div>
        <p class="pt-kicker">ORDERS & INVOICES</p>
        <h1>订单与发票</h1>
        <p>查询本身不会建立服务。订单归属、质保资格和发票下载将在真实接口接入后校验。</p>
      </div>
    </header>

    <section class="pt-order-lookup">
      <div>
        <h2>查询订单</h2>
        <p>原型可输入任意订单号查看示例结果；输入包含 “none” 或 “error” 可查看异常状态。</p>
      </div>
      <form @submit.prevent="lookup">
        <label>订单号<input v-model="orderInput" placeholder="例如 EUFY-CN-824019" required></label>
        <label>购买邮箱<input v-model="emailInput" type="email" placeholder="name@example.com" required></label>
        <button class="pt-button primary" :disabled="state === 'loading'"><Search :size="17" /> {{ state === 'loading' ? '查询中…' : '查询' }}</button>
      </form>
    </section>

    <div v-if="state === 'found'" class="pt-order-result">
      <div class="pt-result-banner"><PackageCheck :size="22" /><span>已返回一条示例订单</span><small>不代表真实归属验证通过</small></div>
      <section>
        <div class="pt-order-product">
          <img v-if="product" :src="product.image_url" alt="">
          <div><small>{{ order.order_id }}</small><h2>{{ product?.name }}</h2><p>{{ product?.model }} · {{ order.channel }}</p></div>
        </div>
        <dl>
          <div><dt>购买日期</dt><dd>{{ order.purchased_at }}</dd></div>
          <div><dt>订单状态</dt><dd>{{ order.status }}</dd></div>
          <div><dt>示例保修期限</dt><dd>{{ order.warranty_until }}</dd></div>
          <div><dt>发票</dt><dd>{{ order.invoice_status }}</dd></div>
        </dl>
      </section>
      <div class="pt-order-actions">
        <div class="pt-policy-warning"><ShieldCheck :size="18" /><p>页面展示的是示例数据。个人质保结论必须由真实订单与规则接口返回。</p></div>
        <button class="pt-button secondary" @click="store.notify('原型不生成虚假发票文件')"><FileDown :size="17" /> 查看电子发票</button>
        <button class="pt-button primary" @click="dialogOpen = true"><Wrench :size="17" /> 携带订单发起服务</button>
      </div>
    </div>

    <div v-else-if="state === 'empty'" class="pt-empty-state">
      <PackageCheck :size="28" /><h2>没有找到匹配的订单</h2><p>请核对订单号与购买邮箱，或联系支持进一步确认。</p>
    </div>
    <div v-else-if="state === 'error'" class="pt-empty-state error-state">
      <h2>查询暂时失败</h2><p>系统无法确认订单状态，不会将异常误报为“无记录”。</p>
      <button class="pt-button secondary" @click="state = 'idle'">重新查询</button>
    </div>
    <div v-else-if="state === 'idle'" class="pt-order-help">
      <h2>在哪里找到订单号？</h2>
      <p>可在购买平台的订单详情、确认邮件或电子发票中查看。第三方平台订单需要通过对应渠道核验。</p>
      <a href="#prototype-content" class="pt-text-link">查看示例 <ArrowRight :size="15" /></a>
    </div>

    <StartServiceDialog
      :open="dialogOpen"
      product-id="a085g00000GjKGLAA3"
      source="订单详情"
      intent="质保核验"
      :initial-title="`订单 ${order.order_id} 对应设备需要售后支持`"
      @close="dialogOpen = false"
    />
  </div>
</template>
