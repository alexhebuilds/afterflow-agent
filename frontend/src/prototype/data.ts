import type { PrototypeState } from './types'

const S1_PRO_ID = 'a085g00000GjKGLAA3'
const S1_MANUAL_ID = 'download-91c848f17038d50ecc8d'
const S1_MAINTENANCE_VIDEO_ID = 'video-d9cce15fd8333f731eb3'

export function createInitialState(): PrototypeState {
  return {
    role: 'buyer',
    services: [
      {
        service_ref: 'TW-20260927-018',
        product_id: S1_PRO_ID,
        title: '清洁时滚筒区域持续异响',
        source: '首页问题入口',
        status: 'waiting_user',
        next_action: '请检查滚筒是否完全晾干并压紧复位，然后反馈运行结果',
        updated_at: '2026-09-27 15:42',
        requests: [
          { request_id: 'req-018-a', type: 'troubleshooting', title: '排查滚筒异响', status: 'todo', missing: [] },
          { request_id: 'req-018-b', type: 'warranty', title: '核实质保资格', status: 'waiting', missing: ['购买凭证'] },
        ],
        events: [
          { event_id: 'evt-1', kind: 'message', author: '你', content: '清洁过程中滚筒有持续异响，重新启动后仍然存在。', created_at: '今天 14:36', audience: 'all' },
          { event_id: 'evt-2', kind: 'system', author: '迹序助手', content: '已确认产品为 S1 Pro T2080，当前优先排查滚筒安装与异物。', created_at: '今天 14:37', audience: 'all' },
          { event_id: 'evt-3', kind: 'resource', author: '迹序助手', content: '建议对照官方《S1 Pro Cleaning and Maintenance》视频检查。阅读资料不代表已完成该步骤。', resource_id: S1_MAINTENANCE_VIDEO_ID, created_at: '今天 14:38', audience: 'all' },
        ],
        resource_refs: [S1_MAINTENANCE_VIDEO_ID],
        read_resources: [],
        handoff_requested: false,
        summary: {
          facts: 'S1 Pro T2080 在清洁过程中出现滚筒区域持续异响；重启未恢复。',
          missing: '滚筒清洁、晾干和复位后的运行结果；用于质保核验的购买凭证。',
          commitments: '收到排障反馈后继续判断；必要时协助核实质保与寄修。',
        },
      },
      {
        service_ref: 'TW-20260924-006',
        product_id: S1_PRO_ID,
        title: '回站后无法开始滚筒清洗',
        source: '产品详情页',
        status: 'processing',
        next_action: '工作人员正在核对基站状态，预计今天 18:00 前回复',
        updated_at: '2026-09-27 11:20',
        requests: [
          { request_id: 'req-006-a', type: 'troubleshooting', title: '基站清洗故障排查', status: 'processing', missing: [] },
          { request_id: 'req-006-b', type: 'repair', title: '必要时安排寄修', status: 'waiting', missing: [] },
        ],
        events: [
          { event_id: 'evt-4', kind: 'message', author: '你', content: '设备能回站，但不开始清洗滚筒。', created_at: '9 月 24 日 10:12', audience: 'all' },
          { event_id: 'evt-5', kind: 'system', author: '工作人员 林然', content: '已接手并核对设备日志摘要。', created_at: '今天 11:20', audience: 'all' },
        ],
        resource_refs: [S1_MANUAL_ID],
        read_resources: [S1_MANUAL_ID],
        assigned_to: '林然',
        handoff_requested: true,
        summary: {
          facts: '设备正常回站；污水箱已清空；基站不启动滚筒清洗。',
          missing: '基站托盘近照。',
          commitments: '今天 18:00 前给出下一步处理结论。',
        },
      },
      {
        service_ref: 'TW-20260911-003',
        product_id: S1_PRO_ID,
        title: '更换滤网后吸力恢复',
        source: '我的服务',
        status: 'completed',
        next_action: '服务已结束，可查看记录或再次发起独立问题',
        updated_at: '2026-09-13 09:08',
        requests: [
          { request_id: 'req-003-a', type: 'troubleshooting', title: '排查吸力下降', status: 'completed', missing: [], result: '更换受潮滤网后恢复正常' },
        ],
        events: [
          { event_id: 'evt-6', kind: 'system', author: '迹序助手', content: '买家确认设备恢复正常，本次服务已结束。', created_at: '9 月 13 日 09:08', audience: 'all' },
        ],
        resource_refs: [S1_MANUAL_ID],
        read_resources: [S1_MANUAL_ID],
        handoff_requested: false,
        summary: {
          facts: '吸力下降与滤网受潮有关。',
          missing: '无。',
          commitments: '本次服务已完成。',
        },
      },
    ],
    orders: [
      {
        order_id: 'EUFY-CN-824019',
        product_id: S1_PRO_ID,
        purchased_at: '2026-01-18',
        channel: 'eufy 官方商城',
        warranty_until: '2028-01-17',
        invoice_status: '电子发票已开具',
        status: '已完成',
      },
    ],
    knowledge: [
      { candidate_id: 'kb-101', title: 'S1 Pro 滚筒异响排查', scope: 'T2080 / 滚筒组件', source: '官方手册 CN-2.4 + 已审核案例', status: 'published', version: 4, updated_at: '2026-09-20' },
      { candidate_id: 'kb-102', title: '回站后不启动自清洁', scope: 'T2080 / 基站', source: '维修 SOP 2026.08', status: 'review', version: 2, updated_at: '2026-09-26' },
      { candidate_id: 'kb-103', title: '清洁液使用边界', scope: 'S1 系列 / 耗材', source: '产品公告 2026-09', status: 'draft', version: 1, updated_at: '2026-09-27' },
    ],
    profile: {
      name: '周宁',
      email: 'zhou.ning@example.com',
      phone: '138 **** 7612',
      address: '上海市浦东新区示例路 88 号 6 栋 1203',
      notifications: true,
    },
  }
}
