export interface Identity {
  role: 'visitor' | 'buyer' | 'seller'
  name: string
  email: string | null
  user_id: string | null
  csrf: string
  claim_available: boolean
}
export interface Capabilities { ai: boolean; vision: boolean; orders: boolean; video: boolean; speech: boolean }
export interface ServiceSummary {
  service_ref: string; title: string; product: string; status: string
  next_action: string; version: number; created_at: string; updated_at: string; handoff: boolean
}
export interface Passage {
  id: string; document_id: string; title: string; url: string; page: number | null
  content: string; sha256: string
}
export interface ServiceDetail extends ServiceSummary {
  messages: { id: string; role: string; content: string; citations: Passage[]; created_at: string }[]
  tasks: { id: string; kind: string; title: string; detail: string; status: string; resolution: string; version: number }[]
  attachments: { id: string; name: string; mime: string; size: number; url: string; created_at: string }[]
  events: { id: number; kind: string; detail: string; created_at: string }[]
  rating: number | null
  can_reply: boolean
  staff?: {
    summary: { facts?: string; tried?: string; promises?: string }
    assignee: string | null; assignee_id: string | null; lease_until: string | null; lease_active: boolean
  }
}
export interface Document {
  id: string; title: string; url: string; kind: string; language: string; indexed: boolean; sha256: string
}
export interface Knowledge {
  id: string; title: string; answer: string; conditions: string; source_ids: string[]
  state: string; version: number; checks: Record<string, unknown>
  history: { action: string; reason?: string; at: string }[]; updated_at: string
}
export interface Metrics {
  services: number; by_status: Record<string, number>; messages: number; knowledge_published: number
  ratings_count: number; rating_average: number | null; measured_at: string; scope: string
}
export const labels: Record<string, string> = {
  open: '待继续', in_progress: '处理中', waiting_user: '需要你处理', waiting_human: '等待工作人员',
  waiting_external: '等待外部办理', closed: '已结束', awaiting_confirmation: '待确认',
  completed: '已完成', cancelled: '已取消', draft: '草稿', review: '待检查', checked: '检查通过',
  published: '已发布', rejected: '已驳回', rolled_back: '已撤回',
  troubleshoot: '排障指导', repair: '寄修申请', exchange: '换货申请', return: '退货申请',
  warranty: '质保核实', dealer: '经销商协助',
}
export const label = (value: string) => labels[value] ?? value
export const date = (value: string) => new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
}).format(new Date(value))
