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
  voice_acoustic: VoiceAcousticContext
}

export interface VoiceAcousticContext {
  schema_version: 'voice-acoustic.v1'
  quality: 'good' | 'limited' | 'unavailable'
  source: 'server_audio_aggregate'
  duration_ms?: number
  mean_rms_bps?: number
  peak_bps?: number
  silence_ratio_bps?: number
  speech_rate_cps_bps?: number
  pitch_median_hz?: number
  pitch_variation_bps?: number
  arousal_bps?: number
  decision_eligible: false
}

interface RecordingOptions {
  endpointSilenceMs?: number
}

const DEFAULT_SILENCE_MS = 3_000
const MAX_NO_SPEECH_MS = 10_000
const VOICE_THRESHOLD = 8
const VOICE_CONFIRM_FRAMES = 3

export const useVoice = defineStore('voice', () => {
  const status = ref<VoiceStatus>('idle')
  const draftId = ref('')
  const draftText = ref('')
  const voiceAcoustic = ref<VoiceAcousticContext>()
  const error = ref('')
  const energy = ref(0)
  const silenceRemaining = ref(0)
  const endpointSeconds = ref(DEFAULT_SILENCE_MS / 1000)
  const recordingSeconds = ref(0)

  const active = computed(() =>
    status.value !== 'idle' && status.value !== 'error',
  )
  const isRecording = computed(() => status.value === 'recording')
  const isProcessing = computed(() =>
    ['silence_detected', 'transcribing', 'submitting'].includes(status.value),
  )

  let generation = 0
  let stream: MediaStream | undefined
  let recorder: MediaRecorder | undefined
  let analyser: AnalyserNode | undefined
  let audioContext: AudioContext | undefined
  let chunks: Blob[] = []
  let animationFrame = 0
  let recordingStartedAt = 0
  let lastVoiceAt = 0
  let voiceFrames = 0
  let heardSpeech = false
  let endpointSilenceMs = DEFAULT_SILENCE_MS
  let recordingTimer: ReturnType<typeof setInterval> | undefined

  function clearRuntime() {
    if (recordingTimer) { clearInterval(recordingTimer); recordingTimer = undefined }
    cancelAnimationFrame(animationFrame)
    animationFrame = 0
    const activeRecorder = recorder
    recorder = undefined
    if (activeRecorder) {
      activeRecorder.ondataavailable = null
      activeRecorder.onerror = null
      activeRecorder.onstop = null
      if (activeRecorder.state !== 'inactive') activeRecorder.stop()
    }
    if (analyser) analyser.disconnect()
    analyser = undefined
    if (audioContext) void audioContext.close()
    audioContext = undefined
    if (stream) stream.getTracks().forEach(track => track.stop())
    stream = undefined
    chunks = []
    recordingStartedAt = 0
    lastVoiceAt = 0
    voiceFrames = 0
    heardSpeech = false
  }

  function readEnergy(current: number, timestamp: number) {
    if (current !== generation || !analyser || status.value !== 'recording') return
    const frequencies = new Uint8Array(analyser.frequencyBinCount)
    analyser.getByteFrequencyData(frequencies)
    const average = frequencies.reduce((sum, v) => sum + v, 0) / frequencies.length
    energy.value = Math.min(1, energy.value * 0.6 + (average / 128) * 0.4)

    if (average >= VOICE_THRESHOLD) {
      voiceFrames++
      if (voiceFrames >= VOICE_CONFIRM_FRAMES) {
        heardSpeech = true
        lastVoiceAt = timestamp
        silenceRemaining.value = 0
      }
    } else {
      voiceFrames = 0
      if (heardSpeech) {
        const silentFor = timestamp - lastVoiceAt
        silenceRemaining.value = Math.max(
          0,
          Math.ceil((endpointSilenceMs - silentFor) / 1000),
        )
        if (silentFor >= endpointSilenceMs) {
          stopRecording(current, 'silence')
          return
        }
      } else if (timestamp - recordingStartedAt >= MAX_NO_SPEECH_MS) {
        silenceRemaining.value = 0
        stopRecording(current, 'no_speech')
        return
      }
    }
    animationFrame = requestAnimationFrame(next => readEnergy(current, next))
  }

  async function startRecording(options: RecordingOptions = {}) {
    const current = ++generation
    clearRuntime()
    endpointSilenceMs = Math.min(
      5_000,
      Math.max(600, options.endpointSilenceMs ?? DEFAULT_SILENCE_MS),
    )
    endpointSeconds.value = endpointSilenceMs / 1000
    error.value = ''
    draftId.value = ''
    draftText.value = ''
    voiceAcoustic.value = undefined
    status.value = 'recording'
    recordingSeconds.value = 0
    silenceRemaining.value = 0
    recordingTimer = setInterval(() => { if (status.value === 'recording') recordingSeconds.value++ }, 1000)
    const portal = usePortal()
    try {
      const acquiredStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
          sampleRate: 16000,
        },
      })
      if (current !== generation) {
        acquiredStream.getTracks().forEach(track => track.stop())
        return
      }
      stream = acquiredStream
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : 'audio/webm'
      recorder = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32000 })
      chunks = []
      recorder.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data) }
      recorder.onerror = () => {
        if (current !== generation) return
        clearRuntime()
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
      recordingStartedAt = performance.now()
      animationFrame = requestAnimationFrame(timestamp => readEnergy(current, timestamp))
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

  function stopRecording(
    currentOverride?: number,
    reason: 'manual' | 'silence' | 'no_speech' = 'manual',
  ) {
    const current = currentOverride ?? generation
    if (status.value !== 'recording') return
    const activeRecorder = recorder
    if (!activeRecorder || activeRecorder.state !== 'recording') return
    if (recordingTimer) { clearInterval(recordingTimer); recordingTimer = undefined }
    status.value = 'silence_detected'
    activeRecorder.onstop = () => {
      const recordedChunks = [...chunks]
      const mimeType = (
        activeRecorder.mimeType
        || recordedChunks.find(chunk => chunk.type)?.type
        || 'audio/webm'
      ).split(';')[0]
      const detectedSpeech = heardSpeech
      clearRuntime()
      void handleStop(current, recordedChunks, mimeType, detectedSpeech, reason)
    }
    activeRecorder.stop()
  }

  async function handleStop(
    current: number,
    recordedChunks: Blob[],
    mimeType: string,
    detectedSpeech: boolean,
    reason: 'manual' | 'silence' | 'no_speech',
  ) {
    if (current !== generation) return
    energy.value = 0
    silenceRemaining.value = 0
    const blob = new Blob(recordedChunks, { type: mimeType })
    if (!detectedSpeech || reason === 'no_speech') {
      status.value = 'idle'
      error.value = '未检测到清晰语音，请靠近麦克风后重试'
      usePortal().notify(error.value)
      return
    }
    if (blob.size < 200) {
      status.value = 'idle'
      error.value = '录音太短，请重新录制'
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
      voiceAcoustic.value = result.voice_acoustic
      error.value = ''
      status.value = 'reviewing'
    } catch (caught) {
      if (current !== generation) return
      status.value = 'error'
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
    voiceAcoustic.value = undefined
    error.value = ''
    energy.value = 0
    silenceRemaining.value = 0
    recordingSeconds.value = 0
    endpointSilenceMs = DEFAULT_SILENCE_MS
    endpointSeconds.value = DEFAULT_SILENCE_MS / 1000
  }

  function confirm() {
    status.value = 'submitting'
  }

  function submissionFailed() {
    status.value = draftText.value.trim() ? 'reviewing' : 'idle'
  }

  return {
    status,
    draftId,
    draftText,
    voiceAcoustic,
    active,
    isRecording,
    isProcessing,
    error,
    energy,
    silenceRemaining,
    endpointSeconds,
    recordingSeconds,
    startRecording,
    stopRecording,
    cancel,
    confirm,
    submissionFailed,
  }
})
