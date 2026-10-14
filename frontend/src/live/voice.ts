import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError, usePortal } from './store'

export type VoiceStatus =
  | 'idle'
  | 'recording'
  | 'silence_detected'
  | 'transcribing'
  | 'reviewing'
  | 'submitting'
  | 'error'

interface Transcription {
  draft_id: string
  text: string
  status: 'ready'
}

const SILENCE_THRESHOLD = 3
const TICK_MS = 400

export const useVoice = defineStore('voice', () => {
  const status = ref<VoiceStatus>('idle')
  const draftId = ref('')
  const draftText = ref('')
  const error = ref('')
  const energy = ref(0)
  const silenceRemaining = ref(0)
  const recordingSeconds = ref(0)

  const active = computed(() =>
    status.value !== 'idle' && status.value !== 'error',
  )
  const isRecording = computed(() => status.value === 'recording')

  let generation = 0
  let stream: MediaStream | undefined
  let recorder: MediaRecorder | undefined
  let analyser: AnalyserNode | undefined
  let audioContext: AudioContext | undefined
  let chunks: Blob[] = []
  let silenceCounter = 0
  let recordingTimer: ReturnType<typeof setInterval> | undefined
  let onAutoSend: (() => Promise<void>) | undefined

  function clearRuntime() {
    if (recordingTimer) { clearInterval(recordingTimer); recordingTimer = undefined }
    if (recorder && recorder.state !== 'inactive') recorder.stop()
    recorder = undefined
    if (analyser) analyser.disconnect()
    analyser = undefined
    if (audioContext) void audioContext.close()
    audioContext = undefined
    if (stream) stream.getTracks().forEach(track => track.stop())
    stream = undefined
    chunks = []
    silenceCounter = 0
  }

  function readEnergy(current: number) {
    if (current !== generation || !analyser || status.value !== 'recording') return
    const frequencies = new Uint8Array(analyser.frequencyBinCount)
    analyser.getByteFrequencyData(frequencies)
    const average = frequencies.reduce((sum, v) => sum + v, 0) / frequencies.length
    energy.value = Math.min(1, energy.value * 0.6 + (average / 128) * 0.4)
    if (average < 8) {
      silenceCounter++
      silenceRemaining.value = Math.max(0, Math.ceil((SILENCE_THRESHOLD * 1000 - silenceCounter * TICK_MS) / 1000))
      if (silenceCounter * TICK_MS >= SILENCE_THRESHOLD * 1000) {
        silenceRemaining.value = 0
        stopRecording(current)
        return
      }
    } else {
      silenceCounter = Math.max(0, silenceCounter - 2)
      silenceRemaining.value = 0
    }
    requestAnimationFrame(() => readEnergy(current))
  }

  async function startRecording(autoSend?: () => Promise<void>) {
    const current = ++generation
    onAutoSend = autoSend
    error.value = ''
    draftId.value = ''
    draftText.value = ''
    status.value = 'recording'
    recordingSeconds.value = 0
    silenceCounter = 0
    silenceRemaining.value = 0
    recordingTimer = setInterval(() => { if (status.value === 'recording') recordingSeconds.value++ }, 1000)
    const portal = usePortal()
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
          sampleRate: 16000,
        },
      })
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : 'audio/webm'
      recorder = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32000 })
      chunks = []
      recorder.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data) }
      recorder.onerror = () => {
        if (current !== generation) return
        error.value = '录音设备异常'
        status.value = 'error'
      }
      audioContext = new AudioContext({ sampleRate: 16000 })
      const source = audioContext.createMediaStreamSource(stream)
      analyser = audioContext.createAnalyser()
      analyser.fftSize = 128
      analyser.smoothingTimeConstant = 0.6
      source.connect(analyser)
      recorder.start(250)
      readEnergy(current)
    } catch (caught) {
      if (current !== generation) return
      clearRuntime()
      status.value = 'idle'
      energy.value = 0
      const err = caught as Error
      if (err.name === 'NotAllowedError') {
        error.value = '请允许麦克风权限后重试'
        portal.notify('请允许浏览器使用麦克风')
      } else {
        error.value = err.message || '无法启动录音'
        portal.notify('当前设备不支持录音，请使用文字输入')
      }
    }
  }

  function stopRecording(currentOverride?: number) {
    const current = currentOverride ?? generation
    if (status.value !== 'recording') return
    if (recordingTimer) { clearInterval(recordingTimer); recordingTimer = undefined }
    if (recorder && recorder.state === 'recording') {
      recorder.onstop = () => handleStop(current)
      recorder.stop()
    }
  }

  async function handleStop(current: number) {
    if (current !== generation) return
    clearRuntime()
    const blob = new Blob(chunks, { type: 'audio/webm' })
    if (blob.size < 200) {
      status.value = 'idle'
      usePortal().notify('录音太短，请重新录制')
      return
    }
    status.value = 'transcribing'
    const portal = usePortal()
    try {
      const form = new FormData()
      form.append('file', blob, 'recording.webm')
      const result = await api<Transcription>('/transcriptions', 'POST', form)
      if (current !== generation) return
      draftId.value = result.draft_id
      draftText.value = result.text
      error.value = ''
      status.value = 'reviewing'
      if (onAutoSend) {
        await onAutoSend()
      }
    } catch (caught) {
      if (current !== generation) return
      status.value = 'idle'
      error.value = caught instanceof ApiError ? caught.message : '语音转写失败，请使用文字输入'
      portal.notify(error.value)
    }
  }

  function cancel() {
    generation++
    clearRuntime()
    status.value = 'idle'
    draftId.value = ''
    draftText.value = ''
    error.value = ''
    energy.value = 0
    silenceRemaining.value = 0
    recordingSeconds.value = 0
  }

  function confirm() {
    status.value = 'submitting'
  }

  return {
    status,
    draftId,
    draftText,
    active,
    isRecording,
    error,
    energy,
    silenceRemaining,
    recordingSeconds,
    startRecording,
    stopRecording,
    cancel,
    confirm,
  }
})