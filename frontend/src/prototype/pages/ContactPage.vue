<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, Clock3, Headphones, MessageSquareText, Phone, Video } from '@lucide/vue'
import { RouterLink } from 'vue-router'
import StartServiceDialog from '../components/StartServiceDialog.vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const dialogOpen = ref(false)
const consentOpen = ref(false)
const active = computed(() => store.activeServices)
</script>

<template>
  <div class="pt-page pt-contact-page">
    <header class="pt-page-heading">
      <div>
        <p class="pt-kicker">CONTACT SUPPORT</p>
        <h1>联系支持</h1>
        <p>优先继续原问题，已有事实、材料和排障过程会随服务一起交接，不需要重新描述。</p>
      </div>
      <div class="pt-hours"><Clock3 :size="19" /><span>文字支持<br><strong>每天 09:00–21:00</strong></span></div>
    </header>

    <section v-if="active.length" class="pt-contact-services">
      <div class="pt-section-title"><div><p class="pt-kicker">CONTINUE FIRST</p><h2>继续已有问题</h2></div></div>
      <RouterLink v-for="service in active" :key="service.service_ref" :to="`/prototype/services/${service.service_ref}`">
        <MessageSquareText :size="20" />
        <div><strong>{{ service.title }}</strong><p>{{ service.next_action }}</p></div>
        <span>继续沟通 <ArrowRight :size="15" /></span>
      </RouterLink>
    </section>

    <section class="pt-contact-channels">
      <article>
        <Headphones :size="25" />
        <div><p class="pt-kicker">RECOMMENDED</p><h2>在服务中请求工作人员</h2><p>工作人员会看到已确认事实、已做步骤和材料，接手后 AI 自动外发会暂停。</p></div>
        <RouterLink to="/prototype/services" class="pt-button primary">选择已有服务</RouterLink>
      </article>
      <article>
        <Phone :size="25" />
        <div><h2>电话支持</h2><p>正式接入后显示地区号码、排队状态与回拨选项。</p></div>
        <button class="pt-button secondary" @click="store.notify('电话渠道尚未接入原型')">查看可用号码</button>
      </article>
      <article>
        <Video :size="25" />
        <div><h2>真人视频指导</h2><p>用于需要实时查看设备状态的场景，连接前必须取得摄像头与隐私同意。</p></div>
        <button class="pt-button secondary" @click="consentOpen = true">了解并检查可用性</button>
      </article>
    </section>

    <div class="pt-new-contact">
      <div><strong>这是一个全新的独立问题？</strong><p>确认后创建新的服务轨迹，不会覆盖已有记录。</p></div>
      <button class="pt-button secondary" @click="dialogOpen = true">发起新问题</button>
    </div>

    <Teleport to="body">
      <div v-if="consentOpen" class="pt-modal-layer" @click.self="consentOpen = false">
        <section class="pt-modal small" role="dialog" aria-modal="true" aria-labelledby="video-consent-title">
          <header><div><p class="pt-kicker">VIDEO SUPPORT</p><h2 id="video-consent-title">真人视频指导</h2></div></header>
          <p>视频开始前会说明用途并请求摄像头、麦克风授权。当前原型没有媒体服务，因此不会请求系统权限。</p>
          <div class="pt-media-state"><Video :size="30" /><strong>当前不可用</strong><p>可继续使用文字与图片完成服务。</p></div>
          <footer><button class="pt-button primary" @click="consentOpen = false">回到文字支持</button></footer>
        </section>
      </div>
    </Teleport>

    <StartServiceDialog :open="dialogOpen" source="联系支持" @close="dialogOpen = false" />
  </div>
</template>
