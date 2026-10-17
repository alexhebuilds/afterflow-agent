import type {
  ActionCard,
  RunView,
  StaffServiceSummaryView,
} from '../../../docs/contracts/generated/typescript/agent'

export interface Identity {
  role: 'visitor' | 'buyer' | 'seller'
  name: string
  email: string | null
  user_id: string | null
  csrf: string
  claim_available: boolean
}
export interface Capabilities {
  ai: boolean; vision: boolean; orders: boolean; orders_mode?: 'external' | 'sandbox' | 'unavailable'
  cases?: boolean; cases_mode?: 'external' | 'sandbox' | 'assisted'
  video: boolean; speech: boolean; speech_mode?: 'api' | 'browser_fallback'
  digital_human?: boolean; digital_human_mode?: 'lightweight_speech'
  asr?: boolean; asr_mode?: 'api' | 'unavailable'
}
export interface PurchaseReview {
  status: 'pending' | 'approved' | 'rejected' | 'needs_more'
  proof_id?: string
  submitted_at?: string
  updated_at?: string
  reviewed_by?: string | null
  note?: string
  conversation_controller: 'ai' | 'staff'
}
export interface ServiceSummary {
  service_ref: string; title: string; product: string
  status: 'open' | 'waiting_user' | 'waiting_human' | 'waiting_external' | 'in_progress' | 'closed'
  next_action: string; latest_reply: string | null
  version: number; created_at: string; updated_at: string; handoff: boolean
  automation_outcome: 'resolved' | 'case_submitted' | 'seller_referred' | 'escalated' | null
  handoff_status: 'none' | 'requested' | 'queued' | 'accepted' | 'released' | 'cancelled'
  conversation_status: 'open' | 'waiting_user' | 'waiting_human' | 'waiting_external' | 'closed'
  purchase_review?: PurchaseReview | null
  queue_status?: string; owned_by_me?: boolean; lease_active?: boolean
  queue_priority?: number; escalation_level?: number
  first_response_due_at?: string | null; resolution_due_at?: string | null
  emotion?: {
    level: 'neutral' | 'dissatisfied' | 'enraged' | 'complaint_risk'
    labels: ('dissatisfaction' | 'rage' | 'complaint_risk')[]
    urgency: 'normal' | 'medium' | 'high' | 'critical'
    transition: 'initial' | 'steady' | 'escalated' | 'deescalated'
    strategy: 'standard' | 'comfort_first' | 'rapid_resolution' | 'escalation_alert'
    queue_priority: number; turn: number; effective_turn: number; adjustment_lag_turns: 0
  }
}
export type StaffServiceSummary = StaffServiceSummaryView
export interface Passage {
  id: string; document_id: string; title: string; url: string | null; page: number | null
  content: string; sha256: string; product_numbers: string[]; kind?: string
  source_url?: string | null; download_url?: string | null; video_url?: string | null
  thumbnail_url?: string | null; language?: string; product_ids?: string[]; official?: boolean
}
export interface ServiceStandards {
  schema_version: 'service-standards.v1'
  contract: { contract_id: string; version: string; sha256: string }
  max_questions_per_response: number
  manual_policy: { title: string; summary: string; when_unavailable: string }
  rules: {
    id: string
    title: string
    summary: string
    category: 'evidence' | 'conversation' | 'authority' | 'status' | 'security'
  }[]
}
export interface IdentifyCandidate {
  product_id: string; name: string; model: string; category: string; confidence_bps: number
}
export interface ProductIdentification {
  status: 'auto' | 'choice' | 'category' | 'none'
  candidates: IdentifyCandidate[]
  observed_text: string | null
  product_category: string | null
  category_options?: { value: string; label: string }[]
  uploads: { token: string; name: string; mime: string; size: number }[]
}
export interface SeatTranslation {
  direction: 'to_zh' | 'from_zh'
  source_lang?: string
  target_lang?: string
  original: string
  translated: string
  engine: string
  status: 'ok' | 'failed'
}
export interface ServiceDetail extends ServiceSummary {
  messages: {
    id: string; role: string; content: string; citations: Passage[]
    attachment_refs: string[]; created_at: string; translation?: SeatTranslation
  }[]
  tasks: {
    id: string; kind: string; title: string; detail: string
    status: 'pending' | 'blocked' | 'in_progress' | 'completed' | 'rejected' | 'cancelled'
    phase?: 'awaiting_confirmation' | 'troubleshooting' | 'waiting_external' | 'completed' | 'rejected' | 'cancelled' | null
    resolution: string; version: number; origin: string
  }[]
  attachments: { id: string; name: string; mime: string; size: number; url: string; created_at: string }[]
  events: { id: number; kind: string; detail: string; created_at: string }[]
  rating: number | null
  can_reply: boolean
  run: RunView | null
  action_card: ActionCard | null
  emotion_tone: string
  digital_human_state: 'idle' | 'comforting'
  cases: {
    id: string; case_ref: string
    status: 'draft' | 'awaiting_approval' | 'awaiting_user_confirmation' | 'recorded' | 'human_reviewing' | 'submitting' | 'accepted' | 'in_progress' | 'completed' | 'rejected' | 'cancelled' | 'manual_review'
    version: number; integration_mode: string; action_type: string; summary: string
    latest_note?: string | null; reviewer_owned: boolean
  }[]
  case_status: ServiceDetail['cases'][number]['status'] | 'none'
  approval_status: 'not_required' | 'pending' | 'approved' | 'rejected' | 'expired'
  buyer_language?: string
  staff?: {
    summary: { facts?: string; tried?: string; promises?: string }
    emotion: NonNullable<ServiceSummary['emotion']>
    purchase_review?: PurchaseReview | null
    handoff_package?: {
      id: string; version: number; reason: string; priority: number; created_at: string
      evidence_version: number
      facts: Record<string, { field: string; value: Record<string, unknown>; source_refs: string[] }[]>
      pending_tasks: { id: string; request_item_id?: string; kind: string; status: string;
        missing_fields: string[] }[]
      business_states: { case_ref: string; status: string }[]
      attachment_refs: string[]
      recommended_next_actions: {
        action_id: string; label: string; target_task_ids: string[]
        preconditions: string[]; missing_materials: string[]; allowed_role: string
        risk_level: string; next_steps: string[]; disabled_reason: string | null
      }[]
    } | null
    handoff_sla?: {
      first_response_due_at: string; resolution_due_at: string
      first_responded_at: string | null; escalation_level: number
    } | null
    work_item?: {
      id: string; queue_id: string; owner_id: string | null
      status: string; priority: number; lease_until: string | null
      first_response_due_at: string; resolution_due_at: string
      first_responded_at: string | null; escalation_level: number
      handoff_package_id: string; resolution_code: string | null
      resolution_summary: string; resolution_evidence_refs: string[]; version: number
    } | null
    internal_drafts: {
      id: string; content: string; status: string; version: number
      work_item_id: string; handoff_package_id: string; evidence_version: number
      created_at: string; updated_at: string
    }[]
    assignee: string | null; assignee_id: string | null; lease_until: string | null; lease_active: boolean
    evidence: { field: string; status: string; version: number; confidence_bps: number;
      confidence_method: string; source_refs: string[] }[]
    agent_tasks: { id: string; state: Record<string, unknown> }[]
    run_attempts: { id: string; version: number; status: string; counters: Record<string, unknown> }[]
    gate_decisions: { id: string; risk: string; score_bps: number; threshold_bps: number;
      decision: string; reason_codes: string[]; created_at: string }[]
    tool_runs: { id: string; tool_id: string; status: string; error_code?: string | null;
      attempts: number; duration_ms?: number | null }[]
    rule_runs: { id: string; policy_version: string; status: string; reason_codes: string[];
      created_at: string }[]
    audit: { events: number; head: string | null }
  }
}
export interface Document {
  id: string; title: string; url: string | null; kind: string; language: string; indexed: boolean
  source_url: string | null; download_url: string | null; video_url: string | null
  thumbnail_url: string | null; product_ids: string[]; official: boolean
  sha256: string; product_numbers: string[]; visibility: string
}
export interface ProductSummary {
  product_id: string; product_name: string; model_number: string | null; brand: string | null
  first_category: string | null; second_category: string | null; category_path: string[]
  description: string | null; support_counts: Record<string, number>
  field_availability: Record<string, string>; source_product_url: string | null
  detail_page_url: string | null; image_url: string | null
}
export interface ProductDetail extends ProductSummary {
  resources: Document[]
}
export interface ProductList {
  products: ProductSummary[]; total: number; offset: number; limit: number
}
export interface Knowledge {
  id: string; title: string; answer: string; conditions: string; source_ids: string[]
  state: string; version: number; checks: Record<string, unknown>
  permission_class: string; rights: Record<string, unknown>; redaction: Record<string, unknown>
  evaluation: Record<string, unknown>; publication_version: number | null
  created_by: string | null; submitted_by: string | null; reviewed_by: string | null
  evaluated_by: string | null; published_by: string | null
  history: { action: string; reason?: string; at: string }[]; updated_at: string
}
export interface Metrics {
  services: number; by_status: Record<string, number>; messages: number; knowledge_published: number
  ratings_count: number; rating_average: number | null; measured_at: string; scope: string
  gates?: { total: number; by_decision: Record<string, number>; allow_rate: number | null }
  tools?: { total: number; by_status: Record<string, number>; average_duration_ms: number | null }
}
export const labels: Record<string, string> = {
  open: '待继续', in_progress: '处理中', waiting_user: '需要你处理', waiting_human: '等待工作人员',
  waiting_external: '等待外部办理', closed: '已结束', awaiting_confirmation: '待确认',
  completed: '已完成', cancelled: '已取消', draft: '草稿', submitted: '待独立审核',
  review: '待评测', checked: '评测通过',
  published: '已发布', rejected: '已驳回', rolled_back: '已撤回',
  troubleshoot: '排障指导', repair: '寄修申请', exchange: '换货申请', return: '退货申请',
  warranty: '质保核实', dealer: '经销商协助',
  accepted: '已接收', understanding: '正在理解问题', confirming_product: '正在确认产品',
  searching_guidance: '正在查阅官方资料', checking_order: '正在查询订单',
  checking_policy: '正在核验服务条件', preparing_next_step: '正在整理下一步',
  finished: '本轮处理结束', pending: '待处理', running: '处理中', failed: '处理失败',
  recorded: '已登记待办理', human_reviewing: '工作人员审核中', manual_review: '需要人工复核',
  external: '外部系统', sandbox: '赛事沙箱', assisted: '人工辅助',
  none: '未转人工', requested: '已请求人工', queued: '排队中', active: '工作人员处理中',
  released: '已交回队列', waiting: '待接管', owned_by_me: '我处理中',
  owned_by_other: '他人处理中', inactive: '未进入队列',
  logistics: '物流查询', usage: '使用咨询', after_sales: '售后办理', policy: '政策咨询',
  replenishment: '补发申请', replacement: '换货申请', refund: '退款诉求待审核',
}
export const label = (value: string) => labels[value] ?? value
export const date = (value: string) => new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
}).format(new Date(value))
