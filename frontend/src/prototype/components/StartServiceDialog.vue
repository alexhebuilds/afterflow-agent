<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, CheckCircle2, Paperclip, X } from '@lucide/vue'
import { useRouter } from 'vue-router'
import { useCatalogStore } from '../catalog'
import { usePrototypeStore } from '../store'

const S1_PRO_ID = 'a085g00000GjKGLAA3'
const props = withDefaults(defineProps<{
  open: boolean
  source?: string
  productId?: string
  intent?: string
  resourceId?: string
  initialTitle?: string
}>(), {
  source: '服务首页',
  productId: S1_PRO_ID,
  intent: '故障排查',
  resourceId: '',
  initialTitle: '',
})

const emit = defineEmits<{ close: [] }>()
const store = usePrototypeStore()
const catalog = useCatalogStore()
const router = useRouter()
const productId = ref(props.productId)
const intent = ref(props.intent)
const title = ref(props.initialTitle)
const busy = ref(false)

watch(() => props.open, open => {
  if (!open) return
  productId.value = props.productId
  intent.value = props.intent
  title.value = props.initialTitle
})

const selectedProduct = computed(() => catalog.productById(productId.value))
const existingService = computed(() => store.activeServices.find(service => service.product_id === productId.value))

async function submit() {
  if (!title.value.trim() || !selectedProduct.value?.service_supported) return
  busy.value = true
  const serviceRef = store.createService({
    product_id: productId.value,
    title: title.value,
    intent: intent.value,
    source: props.source,
    resource_ids: props.resourceId ? [props.resourceId] : [],
  })
  emit('close')
  busy.value = false
  await router.push(`/prototype/services/${serviceRef}`)
}

async function continueExisting() {
  if (!existingService.value) return
  emit('close')
  await router.push(`/prototype/services/${existingService.value.service_ref}`)
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="pt-modal-layer" role="presentation" @click.self="emit('close')">
      <section class="pt-modal" role="dialog" aria-modal="true" aria-labelledby="start-service-title">
        <header>
          <div>
            <p class="pt-kicker">确认后才会建立服务轨迹</p>
            <h2 id="start-service-title">发起一个独立问题</h2>
          </div>
          <button class="pt-icon-button" aria-label="关闭" @click="emit('close')"><X :size="20" /></button>
        </header>

        <div v-if="existingService" class="pt-existing-service">
          <CheckCircle2 :size="20" />
          <div>
            <strong>这个产品已有进行中的服务</strong>
            <p>{{ existingService.title }} · {{ existingService.next_action }}</p>
          </div>
          <button class="pt-button secondary" @click="continueExisting">继续原服务</button>
        </div>

        <form @submit.prevent="submit">
          <label>
            产品
            <select v-model="productId">
              <option v-for="product in catalog.products" :key="product.product_id" :value="product.product_id">
                {{ product.name }} · {{ product.model }}{{ product.service_supported ? '' : '（仅资料）' }}
              </option>
            </select>
          </label>
          <p v-if="!selectedProduct?.service_supported" class="pt-field-error">
            当前完整服务流程仅适配 S1 Pro T2080，可浏览此产品资料但暂不能发起办理。
          </p>

          <label>
            诉求
            <select v-model="intent">
              <option>故障排查</option>
              <option>质保核验</option>
              <option>寄修申请</option>
              <option>退货申请</option>
              <option>使用咨询</option>
            </select>
          </label>

          <label>
            问题描述
            <textarea v-model="title" rows="4" placeholder="例如：滚筒清洁后仍有持续异响，重新启动未恢复" required />
          </label>

          <div v-if="resourceId" class="pt-reference-chip">
            <Paperclip :size="15" />
            已携带当前资料作为参考；系统只记录“已查阅”，不会标记为完成排障。
          </div>

          <footer>
            <button type="button" class="pt-button ghost" @click="emit('close')">取消</button>
            <button type="submit" class="pt-button primary" :disabled="busy || !title.trim() || !selectedProduct?.service_supported">
              确认发起 <ArrowRight :size="17" />
            </button>
          </footer>
        </form>
      </section>
    </div>
  </Teleport>
</template>
