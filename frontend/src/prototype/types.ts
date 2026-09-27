export type PrototypeRole = 'visitor' | 'buyer' | 'seller'
export type ServiceStatus = 'waiting_user' | 'processing' | 'waiting_human' | 'waiting_external' | 'completed' | 'cancelled'
export type RequestStatus = 'todo' | 'processing' | 'waiting' | 'completed' | 'cancelled'
export type ResourceType = 'download' | 'article' | 'video'
export type KnowledgeType =
  | 'app_guide'
  | 'compliance'
  | 'error_code'
  | 'faq'
  | 'maintenance'
  | 'manual'
  | 'other_document'
  | 'policy'
  | 'product_info'
  | 'quick_start'
  | 'setup_guide'
  | 'troubleshooting'
  | 'video'
export type KnowledgeStatus = 'draft' | 'review' | 'published' | 'rejected' | 'archived'
export type FieldAvailability = 'published' | 'not_published'

export interface ProductSpec {
  label: string
  value: string
}

export interface Product {
  product_id: string
  name: string
  model: string
  brand: string
  category: string
  subcategory: string | null
  category_path: string[]
  description: string | null
  image_url: string
  source_image_url: string
  image_urls: string[]
  source_url: string
  source_record_url: string
  service_supported: boolean
  specs: ProductSpec[]
  sn_instructions: string | null
  box_contents: string[] | null
  accessory_product_ids: string[]
  warranty_rule_ids: string[]
  resource_ids: string[]
  support_counts: {
    downloads: number
    articles: number
    videos: number
    notices: number
    parameters: number
  }
  field_availability: Record<string, FieldAvailability>
}

export interface Resource {
  resource_id: string
  product_ids: string[]
  resource_type: ResourceType
  knowledge_type: KnowledgeType
  knowledge_type_provenance: 'source_metadata' | 'inferred'
  knowledge_type_evidence: string
  title: string
  summary: string
  source_url: string
  video_url: string | null
  thumbnail_url: string | null
  language: string | null
  updated_at: string | null
  view_count: number | null
  body_available: boolean
  body_shard: string | null
}

export interface CatalogManifest {
  schema_version: number
  source: string
  source_schema_version: number
  collected_at_utc: string
  counts: {
    products: number
    resources: number
    article_bodies: number
    categories: number
    resource_types: Record<ResourceType, number>
    knowledge_types: Record<KnowledgeType, number>
  }
  categories: Array<{ name: string; count: number }>
  service_supported_product_ids: string[]
  pinned_assets: Array<{
    path: string
    source_url: string
    bytes: number
    sha256: string
  }>
  limitations: string[]
}

export interface RequestItem {
  request_id: string
  type: string
  title: string
  status: RequestStatus
  missing: string[]
  result?: string
}

export interface ServiceEvent {
  event_id: string
  kind: 'message' | 'system' | 'resource' | 'task' | 'proposal'
  author: string
  content: string
  created_at: string
  resource_id?: string
  audience: 'buyer' | 'staff' | 'all'
}

export interface Proposal {
  proposal_id: string
  title: string
  detail: string
  status: 'pending' | 'approved' | 'confirmed' | 'cancelled'
  version: number
}

export interface Service {
  service_ref: string
  product_id: string
  title: string
  source: string
  status: ServiceStatus
  next_action: string
  updated_at: string
  requests: RequestItem[]
  events: ServiceEvent[]
  resource_refs: string[]
  read_resources: string[]
  assigned_to?: string
  handoff_requested: boolean
  summary: {
    facts: string
    missing: string
    commitments: string
  }
  proposal?: Proposal
}

export interface Order {
  order_id: string
  product_id: string
  purchased_at: string
  channel: string
  warranty_until: string
  invoice_status: string
  status: string
}

export interface KnowledgeCandidate {
  candidate_id: string
  title: string
  scope: string
  source: string
  status: KnowledgeStatus
  version: number
  updated_at: string
}

export interface BuyerProfile {
  name: string
  email: string
  phone: string
  address: string
  notifications: boolean
}

export interface PrototypeState {
  role: PrototypeRole
  services: Service[]
  orders: Order[]
  knowledge: KnowledgeCandidate[]
  profile: BuyerProfile
}

export interface CreateServiceInput {
  product_id: string
  title: string
  intent: string
  source: string
  resource_ids?: string[]
}
