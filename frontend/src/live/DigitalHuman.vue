<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Pause, Play, Square, Volume2 } from '@lucide/vue'
import {
  digitalHumanMedia,
  digitalHumanPoster,
  type DigitalHumanState,
} from './digital-human'
import { useSpeech } from './speech'
import { usePortal } from './store'

const props = withDefaults(defineProps<{
  state?: Exclude<DigitalHumanState, 'welcome'>
  variant?: 'home' | 'service'
  suspendMedia?: boolean
  showCaption?: boolean
}>(), {
  state: 'idle',
  variant: 'home',
  suspendMedia: false,
  showCaption: true,
})
const emit = defineEmits<{ focus: [] }>()
const portal = usePortal()
const speech = useSpeech()
const root = ref<HTMLElement>()
const video = ref<HTMLVideoElement>()
const visible = ref(false)
const localState = ref<'welcome'>()
const welcomeStatus = ref<'idle' | 'preparing' | 'playing' | 'paused' | 'error'>('idle')
const successComplete = ref(false)
const mediaUnavailable = ref(false)

const speechState = computed<DigitalHumanState | undefined>(() => {
  if (props.variant !== 'service' || !speech.active) return undefined
  return speech.status === 'preparing' ? 'thinking' : 'speaking'
})
const requestedState = computed<Exclude<DigitalHumanState, 'welcome'>>(() =>
  props.state === 'success' && successComplete.value ? 'idle' : props.state)
const visualState = computed<DigitalHumanState>(() =>
  localState.value ?? speechState.value ?? requestedState.value)
const activeMedia = computed(() =>
  digitalHumanMedia.find(item => item.state === visualState.value)!)
const paused = computed(() =>
  welcomeStatus.value === 'paused'
  || (props.variant === 'service' && speech.active && speech.status === 'paused'))
const voiceActive = computed(() =>
  !paused.value && ['speaking', 'welcome'].includes(visualState.value))
const voiceEnergy = computed(() =>
  props.variant === 'service' && speech.energyAvailable
    ? Math.max(0.08, speech.energy)
    : 0.45)
const statusLabel = computed(() => {
  if (localState.value === 'welcome') {
    return {
      idle: '待命',
      preparing: '正在准备',
      playing: '同步欢迎语',
      paused: '已暂停',
      error: '动画不可用',
    }[welcomeStatus.value]
  }
  if (speechState.value) {
    return {
      preparing: '正在准备语音',
      playing: '正在讲解',
      paused: '讲解已暂停',
      error: '语音不可用',
      idle: '待命',
    }[speech.status]
  }
  return {
    idle: '待命',
    listening: '正在倾听',
    thinking: '正在思考',
    speaking: '正在讲解',
    comforting: '陪伴处理中',
    success: '处理完成',
    welcome: '欢迎',
  }[visualState.value]
})
const caption = computed(() => {
  if (speechState.value && speech.activeText) return speech.activeText
  return {
    idle: '随时陪你确认问题',
    listening: '正在听你描述问题',
    thinking: '正在整理清晰的下一步',
    speaking: '正在为你讲解处理建议',
    comforting: '已经记录，会陪你继续处理',
    success: '问题顺利解决',
    welcome: '很高兴为你服务',
  }[visualState.value]
})
const welcomeButtonLabel = computed(() => {
  if (welcomeStatus.value === 'playing') return '暂停小序欢迎语'
  if (welcomeStatus.value === 'paused') return '继续小序欢迎语'
  if (welcomeStatus.value === 'preparing') return '取消准备欢迎语'
  return '播放小序欢迎语'
})
let visibilityObserver: IntersectionObserver | undefined

function videoFor(state: DigitalHumanState) {
  return video.value?.dataset.state === state ? video.value : undefined
}

async function activate(state: DigitalHumanState, restart = true) {
  await nextTick()
  const selected = videoFor(state)
  if (!selected || !visible.value || props.suspendMedia) {
    selected?.pause()
    return
  }
  selected.muted = state !== 'welcome'
  if (restart) {
    try { selected.currentTime = 0 } catch { /* Metadata may not be ready yet. */ }
  }
  if (paused.value) {
    selected.pause()
    return
  }
  try {
    await selected.play()
  } catch (caught) {
    if (state === 'welcome') {
      welcomeStatus.value = 'error'
      localState.value = undefined
      portal.notify(`小序欢迎语未能播放：${(caught as Error).message}`)
    }
  }
}

function releaseVideo() {
  const current = video.value
  if (!current) return
  current.pause()
  current.removeAttribute('src')
  current.load()
}

async function toggleWelcome() {
  if (localState.value === 'welcome') {
    const current = videoFor('welcome')
    if (!current) return
    if (welcomeStatus.value === 'playing') {
      welcomeStatus.value = 'paused'
      current.pause()
      return
    }
    if (welcomeStatus.value === 'paused') {
      welcomeStatus.value = 'preparing'
      void current.play()
      return
    }
    stopWelcome()
    return
  }
  localState.value = 'welcome'
  welcomeStatus.value = 'preparing'
  await nextTick()
  const current = videoFor('welcome')
  if (!current) return
  current.muted = false
  current.volume = 1
  try { current.currentTime = 0 } catch { /* Metadata may not be ready yet. */ }
  void current.play().catch((caught: Error) => {
    welcomeStatus.value = 'error'
    localState.value = undefined
    portal.notify(`小序欢迎语未能播放：${caught.message}`)
  })
}

function stopWelcome() {
  localState.value = undefined
  welcomeStatus.value = 'idle'
  const video = videoFor('welcome')
  if (video) {
    video.pause()
    try { video.currentTime = 0 } catch { /* Metadata may not be ready yet. */ }
  }
  void activate(visualState.value)
}

function mediaEnded(state: DigitalHumanState) {
  if (state === 'welcome') {
    stopWelcome()
  } else if (state === 'success') {
    successComplete.value = true
  }
}

function mediaPlaying(state: DigitalHumanState) {
  if (state === 'welcome' && localState.value === 'welcome') welcomeStatus.value = 'playing'
}

function mediaError(state: DigitalHumanState) {
  if (state !== visualState.value || mediaUnavailable.value) return
  mediaUnavailable.value = true
  if (state === 'welcome') {
    welcomeStatus.value = 'error'
    localState.value = undefined
  }
  portal.notify('小序动画未能加载，已显示静态形象')
}

watch(visualState, (state, previous) => {
  if (state !== previous) releaseVideo()
  mediaUnavailable.value = false
  void activate(state)
})
watch(() => props.suspendMedia, suspended => {
  if (suspended) releaseVideo()
  else void activate(visualState.value, false)
})
watch(() => props.state, (state, previous) => {
  if (state === 'success' && previous !== 'success') successComplete.value = false
})
watch(() => speech.status, status => {
  if (props.variant !== 'service' || !speech.active) return
  const video = videoFor(visualState.value)
  if (status === 'paused') video?.pause()
  else if (status === 'playing') void video?.play()
})
watch(visible, isVisible => {
  if (isVisible) void activate(visualState.value, false)
  else video.value?.pause()
})
onMounted(() => {
  if (!('IntersectionObserver' in window)) {
    visible.value = true
    return
  }
  visibilityObserver = new IntersectionObserver(entries => {
    visible.value = entries.some(entry => entry.isIntersecting && entry.intersectionRatio > 0)
  })
  if (root.value) visibilityObserver.observe(root.value)
})
onBeforeUnmount(() => {
  visibilityObserver?.disconnect()
  releaseVideo()
})
</script>

<template>
  <section
    ref="root"
    class="digital-human-window"
    :class="[`digital-human-${variant}`, `is-${visualState}`, { 'is-speaking': voiceActive, 'is-paused': paused, 'media-unavailable': mediaUnavailable }]"
    :data-avatar-state="visualState"
    aria-label="迹序数字服务助手小序"
  >
    <div class="digital-human-media">
      <img :src="digitalHumanPoster" alt="迹序二次元数字服务助手小序">
      <video
        v-if="visible && !suspendMedia"
        :key="activeMedia.state"
        ref="video"
        :class="{ active: !mediaUnavailable }"
        :data-state="activeMedia.state"
        :src="activeMedia.src"
        :poster="digitalHumanPoster"
        :preload="activeMedia.preload"
        :loop="activeMedia.loop"
        :muted="activeMedia.state !== 'welcome'"
        playsinline
        aria-hidden="true"
        @ended="mediaEnded(activeMedia.state)"
        @playing="mediaPlaying(activeMedia.state)"
        @error="mediaError(activeMedia.state)"
      >
        <track
          v-if="activeMedia.state === 'welcome'"
          kind="captions"
          src="/digital-human/xiaoxu-welcome.zh-CN.vtt"
          srclang="zh-CN"
          label="中文"
        >
      </video>
    </div>
    <header><span><i />数字服务助手</span><small aria-live="polite">{{ statusLabel }}</small></header>
    <div
      v-if="voiceActive"
      class="digital-human-voice"
      :class="{ 'has-live-energy': speech.energyAvailable }"
      aria-hidden="true"
    >
      <i v-for="factor in [0.65, 0.9, 1.2, 0.85, 0.6]" :key="factor" :style="{ height: `${4 + voiceEnergy * 18 * factor}px` }" />
    </div>
    <div v-if="showCaption" class="digital-human-caption">
      <span><strong>小序</strong><small>{{ caption }}</small></span>
      <div v-if="variant === 'home'" class="digital-human-actions">
        <button type="button" class="icon-button" :aria-label="welcomeButtonLabel" :title="statusLabel" @click="toggleWelcome">
          <Pause v-if="welcomeStatus === 'playing'" :size="15" />
          <Play v-else-if="welcomeStatus === 'paused'" :size="15" />
          <Square v-else-if="welcomeStatus === 'preparing'" :size="14" />
          <Volume2 v-else :size="15" />
        </button>
        <button v-if="localState === 'welcome'" type="button" class="icon-button" aria-label="停止小序欢迎语" title="停止小序欢迎语" @click="stopWelcome"><Square :size="14" /></button>
        <button type="button" class="button small" @click="emit('focus')">开始咨询</button>
      </div>
    </div>
  </section>
</template>
