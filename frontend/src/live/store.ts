import { ref } from 'vue'
import { defineStore } from 'pinia'
import type { Capabilities, Identity, ServiceSummary } from './types'

export interface PendingFirstTurn {
  files: File[]
  messageId: string
  version: number
  attachmentRefs: string[]
  nextFileIndex: number
}

export class ApiError extends Error {
  status: number
  constructor(status: number, text: string) { super(text); this.status = status }
}
export interface ApiRequestOptions { timeoutMs?: number }
const pending = new Map<string, string>()
const pendingFirstTurns = new Map<string, PendingFirstTurn>()
let csrf = ''
const configuredBase = import.meta.env.VITE_API_BASE || '/api/v1'
export const apiUrl = (path: string) => `${configuredBase.replace(/\/$/, '')}/${path.replace(/^\//, '')}`

function requestId(): string {
  try { return crypto.randomUUID() } catch { /* Fall back for non-secure HTTP contexts. */ }
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export async function api<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  options: ApiRequestOptions = {},
): Promise<T> {
  const form = body instanceof FormData
  const serialized = form ? body : body === undefined ? undefined : JSON.stringify(body)
  const signature = `${path}:${form ? [...body.entries()].map(([k, v]) => `${k}:${v instanceof File ? v.name + v.size + v.lastModified : v}`).join() : serialized}`
  let id = pending.get(signature)
  if (method !== 'GET' && !id) { id = requestId(); pending.set(signature, id) }
  let response: Response
  const controller = options.timeoutMs ? new AbortController() : undefined
  const timeout = options.timeoutMs
    ? window.setTimeout(() => controller?.abort(), options.timeoutMs)
    : undefined
  try {
    response = await fetch(apiUrl(path), {
      method, credentials: 'same-origin',
      signal: controller?.signal,
      headers: {
        ...(form ? {} : { 'Content-Type': 'application/json' }),
        ...(method === 'GET' ? {} : { 'X-CSRF-Token': csrf, 'Idempotency-Key': id! }),
      }, body: serialized,
    })
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') {
      throw new ApiError(408, '图片上传超时，请检查网络后重试。服务记录和待上传图片已保留。')
    }
    throw new ApiError(0, '暂时无法连接服务，请检查网络后重试。输入内容已保留。')
  } finally {
    if (timeout !== undefined) window.clearTimeout(timeout)
  }
  const payload = await response.json().catch(() => null)
  if (response.status < 500) pending.delete(signature)
  if (!response.ok) {
    const detail = payload?.detail
    const fallback = response.status === 408
      ? '图片上传超时，请检查网络后重试。服务记录已保留。'
      : response.status === 413
        ? '图片文件过大，请压缩后重试。服务记录已保留。'
        : '请求未完成，请稍后重试'
    throw new ApiError(response.status, typeof detail === 'string' ? detail : detail?.message ?? fallback)
  }
  pending.delete(signature)
  return payload as T
}

export const usePortal = defineStore('portal', () => {
  const identity = ref<Identity>()
  const capabilities = ref<Capabilities>()
  const services = ref<ServiceSummary[]>([])
  const returnServiceRef = ref(sessionStorage.getItem('traceweave:return-service') ?? '')
  const notice = ref('')
  const error = ref('')
  const ready = ref(false)
  let loading: Promise<void> | undefined
  let timer: ReturnType<typeof setTimeout>

  function notify(text: string) {
    notice.value = text
    clearTimeout(timer)
    timer = setTimeout(() => { notice.value = '' }, 7000)
  }
  function rememberService(ref: string) {
    returnServiceRef.value = ref
    sessionStorage.setItem('traceweave:return-service', ref)
  }
  function clearReturnService() {
    returnServiceRef.value = ''
    sessionStorage.removeItem('traceweave:return-service')
  }
  function stageFirstTurn(ref: string, task: Omit<PendingFirstTurn, 'attachmentRefs' | 'nextFileIndex'>) {
    pendingFirstTurns.set(ref, { ...task, attachmentRefs: [], nextFileIndex: 0 })
  }
  function pendingFirstTurn(ref: string) { return pendingFirstTurns.get(ref) }
  function clearFirstTurn(ref: string) { pendingFirstTurns.delete(ref) }
  async function refreshIdentity() {
    identity.value = await api<Identity>('/auth/me')
    csrf = identity.value.csrf
  }
  async function boot() {
    if (ready.value) return
    if (!loading) {
      loading = (async () => {
        error.value = ''
        try {
          await refreshIdentity()
          capabilities.value = (await api<{ capabilities: Capabilities }>('/health')).capabilities
          ready.value = true
        } catch (e) { error.value = (e as Error).message }
        finally { loading = undefined }
      })()
    }
    await loading
  }
  async function loadServices() { services.value = await api<ServiceSummary[]>('/services') }
  async function authenticate(mode: 'register' | 'login', body: { email: string; password: string; name: string }) {
    identity.value = await api<Identity>(`/auth/${mode}`, 'POST', body)
    csrf = identity.value.csrf
    services.value = []
  }
  async function logout() {
    await api('/account/logout', 'POST')
    services.value = []
    await refreshIdentity()
  }
  async function claim() {
    await api('/account/claim', 'POST')
    await refreshIdentity()
    await loadServices()
    notify('访客期间的服务已绑定到当前账号')
  }
  return { identity, capabilities, services, returnServiceRef, notice, error, ready, boot, loadServices,
    refreshIdentity, authenticate, logout, claim, rememberService, clearReturnService, notify,
    stageFirstTurn, pendingFirstTurn, clearFirstTurn }
})
