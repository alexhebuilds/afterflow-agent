import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError, usePortal } from './store'

export type SpeechStatus = 'idle' | 'preparing' | 'playing' | 'paused' | 'error'
export type SpeechSource = 'api_tts' | 'browser'

interface SpeechRender {
  media_id: string
  url: string
  status: 'ready'
  source: 'api_tts'
  format: 'wav'
  cached: boolean
  text: string
  segment_index: number
  segment_count: number
}

interface SpeechOptions {
  allowBrowserFallback?: boolean
}

export const useSpeech = defineStore('speech', () => {
  const status = ref<SpeechStatus>('idle')
  const source = ref<SpeechSource>()
  const activeId = ref('')
  const activeText = ref('')
  const segmentIndex = ref(0)
  const segmentCount = ref(0)
  const error = ref('')
  const energy = ref(0)
  const energyAvailable = ref(false)
  const active = computed(() => status.value !== 'idle' && status.value !== 'error')

  let generation = 0
  let audio: HTMLAudioElement | undefined
  let utterance: SpeechSynthesisUtterance | undefined
  let audioContext: AudioContext | undefined
  let mediaSource: MediaElementAudioSourceNode | undefined
  let analyser: AnalyserNode | undefined
  let frame = 0

  function clearAnalyser() {
    cancelAnimationFrame(frame)
    frame = 0
    energy.value = 0
    energyAvailable.value = false
    mediaSource?.disconnect()
    analyser?.disconnect()
    mediaSource = undefined
    analyser = undefined
    if (audioContext) void audioContext.close()
    audioContext = undefined
  }

  function clearAudio() {
    if (audio) {
      audio.onplaying = null
      audio.onpause = null
      audio.onended = null
      audio.onerror = null
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
      audio = undefined
    }
    clearAnalyser()
  }

  function clearRuntime() {
    clearAudio()
    if (utterance) {
      utterance.onstart = null
      utterance.onpause = null
      utterance.onresume = null
      utterance.onend = null
      utterance.onerror = null
    }
    if ('speechSynthesis' in window) window.speechSynthesis.cancel()
    utterance = undefined
  }

  function finish(current: number) {
    if (current !== generation) return
    clearRuntime()
    status.value = 'idle'
    source.value = undefined
    activeId.value = ''
    activeText.value = ''
    segmentIndex.value = 0
    segmentCount.value = 0
    error.value = ''
  }

  function readEnergy(current: number) {
    if (current !== generation || !analyser || status.value === 'idle') return
    const frequencies = new Uint8Array(analyser.frequencyBinCount)
    analyser.getByteFrequencyData(frequencies)
    const average = frequencies.reduce((sum, value) => sum + value, 0) / frequencies.length
    energy.value = Math.min(1, energy.value * 0.62 + (average / 128) * 0.38)
    frame = requestAnimationFrame(() => readEnergy(current))
  }

  function connectAnalyser(element: HTMLAudioElement, current: number) {
    if (!('AudioContext' in window)) return
    try {
      audioContext = new AudioContext()
      mediaSource = audioContext.createMediaElementSource(element)
      analyser = audioContext.createAnalyser()
      analyser.fftSize = 128
      analyser.smoothingTimeConstant = 0.72
      mediaSource.connect(analyser)
      analyser.connect(audioContext.destination)
      energyAvailable.value = true
      readEnergy(current)
    } catch {
      clearAnalyser()
    }
  }

  function failCloud(current: number, message: string) {
    if (current !== generation) return
    clearRuntime()
    source.value = 'api_tts'
    error.value = message
    status.value = 'error'
    usePortal().notify(message)
  }

  async function requestRender(messageId: string, index: number) {
    return api<SpeechRender>(
      `/messages/${messageId}/speech-renders?segment=${index}`,
      'POST',
    )
  }

  async function playApi(
    render: SpeechRender,
    messageId: string,
    fullText: string,
    current: number,
    allowBrowserFallback: boolean,
  ) {
    if (current !== generation) return
    clearAudio()
    activeText.value = render.text
    segmentIndex.value = render.segment_index
    segmentCount.value = render.segment_count
    status.value = 'preparing'
    const nextRender = render.segment_index + 1 < render.segment_count
      ? requestRender(messageId, render.segment_index + 1)
          .then(value => ({ value }))
          .catch(caught => ({ caught }))
      : undefined
    const element = new Audio(render.url)
    element.preload = 'auto'
    audio = element
    source.value = 'api_tts'
    element.onplaying = () => {
      if (current === generation) status.value = 'playing'
    }
    element.onpause = () => {
      if (current === generation && !element.ended && status.value !== 'idle') {
        status.value = 'paused'
      }
    }
    element.onended = () => {
      if (current !== generation) return
      clearAudio()
      if (!nextRender) {
        finish(current)
        return
      }
      status.value = 'preparing'
      void nextRender.then(result => {
        if (current !== generation) return
        if ('caught' in result) {
          failCloud(current, '小序后续语音暂时无法播放，已保留完整文字内容')
          return
        }
        void playApi(result.value, messageId, fullText, current, allowBrowserFallback)
      })
    }
    const handlePlaybackError = () => {
      if (current !== generation) return
      clearRuntime()
      if (!allowBrowserFallback || render.segment_index > 0) {
        failCloud(current, '小序语音暂时无法播放，已保留文字内容')
        return
      }
      usePortal().notify('小序语音无法播放，已切换为本机朗读')
      try {
        playBrowser(fullText, messageId, current)
      } catch (caught) {
        error.value = (caught as Error).message
        status.value = 'error'
        usePortal().notify(error.value)
      }
    }
    element.onerror = handlePlaybackError
    connectAnalyser(element, current)
    try {
      await element.play()
    } catch {
      handlePlaybackError()
    }
  }

  function playBrowser(text: string, id: string, current: number) {
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
      throw new Error('当前浏览器不支持本机朗读')
    }
    source.value = 'browser'
    activeId.value = id
    activeText.value = text
    segmentIndex.value = 0
    segmentCount.value = 1
    status.value = 'preparing'
    energyAvailable.value = false
    const speech = new SpeechSynthesisUtterance(text)
    speech.lang = 'zh-CN'
    speech.rate = 1
    speech.onstart = () => {
      if (current === generation) status.value = 'playing'
    }
    speech.onpause = () => {
      if (current === generation) status.value = 'paused'
    }
    speech.onresume = () => {
      if (current === generation) status.value = 'playing'
    }
    speech.onend = () => finish(current)
    speech.onerror = () => {
      if (current !== generation) return
      error.value = '本机朗读未能播放'
      status.value = 'error'
    }
    utterance = speech
    window.speechSynthesis.speak(speech)
  }

  async function speakMessage(
    messageId: string,
    text: string,
    cloudAvailable: boolean,
    options: SpeechOptions = {},
  ) {
    stop()
    const current = ++generation
    const allowBrowserFallback = options.allowBrowserFallback ?? true
    activeId.value = messageId
    activeText.value = ''
    segmentIndex.value = 0
    segmentCount.value = 0
    error.value = ''
    status.value = 'preparing'
    const portal = usePortal()
    if (cloudAvailable) {
      try {
        const render = await requestRender(messageId, 0)
        if (current !== generation) return
        await playApi(render, messageId, text, current, allowBrowserFallback)
        return
      } catch (caught) {
        if (current !== generation) return
        if (source.value === 'browser') return
        if (error.value) return
        clearRuntime()
        const unavailable = caught instanceof ApiError && caught.status === 503
        if (!allowBrowserFallback) {
          failCloud(
            current,
            unavailable
              ? '小序语音服务暂不可用，已保留文字内容'
              : `小序语音未能播放，已保留文字内容：${(caught as Error).message}`,
          )
          return
        }
        portal.notify(unavailable
          ? '云端语音供应方暂不可用，已切换为本机朗读'
          : `云端语音未能播放，已切换为本机朗读：${(caught as Error).message}`)
      }
    } else {
      if (!allowBrowserFallback) {
        failCloud(current, '小序语音尚未配置，已保留文字内容')
        return
      }
      portal.notify('当前未启用云端 TTS，正在使用本机朗读')
    }
    try {
      playBrowser(text, messageId, current)
    } catch (caught) {
      if (current !== generation) return
      error.value = (caught as Error).message
      status.value = 'error'
      portal.notify(error.value)
    }
  }

  function speakLocal(id: string, text: string) {
    stop()
    const current = ++generation
    error.value = ''
    try {
      playBrowser(text, id, current)
    } catch (caught) {
      error.value = (caught as Error).message
      status.value = 'error'
      usePortal().notify(error.value)
    }
  }

  function pause() {
    if (status.value !== 'playing') return
    if (source.value === 'api_tts') audio?.pause()
    else if ('speechSynthesis' in window) {
      window.speechSynthesis.pause()
      status.value = 'paused'
    }
  }

  async function resume() {
    if (status.value !== 'paused') return
    if (source.value === 'api_tts' && audio) {
      try {
        await audio.play()
      } catch {
        error.value = '无法继续播放云端语音'
        status.value = 'error'
        usePortal().notify(error.value)
      }
    } else if ('speechSynthesis' in window) {
      window.speechSynthesis.resume()
      status.value = 'playing'
    }
  }

  function stop() {
    generation++
    clearRuntime()
    status.value = 'idle'
    source.value = undefined
    activeId.value = ''
    activeText.value = ''
    segmentIndex.value = 0
    segmentCount.value = 0
    error.value = ''
  }

  return {
    status,
    source,
    activeId,
    activeText,
    segmentIndex,
    segmentCount,
    active,
    error,
    energy,
    energyAvailable,
    speakMessage,
    speakLocal,
    pause,
    resume,
    stop,
  }
})
