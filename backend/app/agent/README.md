# Agent 模块目录

`graph.py` 是兼容入口。`execute_graph` 负责组装节点，`local_understanding`、`normalize_request` 和 `conversation_history` 继续从这里导出，旧调用方可以保持不变。

## 目录结构

```text
agent/
├── graph.py                 # 兼容入口和 LangGraph 组装
├── workflow.py              # 节点注册、条件边、人工接管
├── planning.py              # 任务规划、评估、有限重规划
├── execution.py             # 专家分发、并发执行、结果聚合
├── orchestration.py         # 路由决策和 Blackboard 选择
├── turn_context.py          # 消息、证据、附件和任务上下文
├── turn/
│   ├── request.py           # 本地理解和请求规范化
│   ├── intake.py            # 单轮理解和多模态入口
│   ├── materials.py         # 购买凭证、图片和材料处理
│   ├── persistence.py       # 证据更新和任务计划持久化
│   ├── questions.py         # 追问候选和排序
│   ├── experts.py           # 订单、知识、规则专家子图
│   └── response.py          # 回复决策和澄清节点
├── task_graph.py            # 持久化任务 DAG
├── runtime.py               # 租约、预算、检查点和恢复
├── tools.py                 # 工具白名单和执行
└── schemas.py               # Agent 输入输出模型
```

## 依赖边界

请求处理按 `turn_context → turn.intake → turn.persistence → planning → execution → turn.response` 推进。`runtime.py`、`task_graph.py` 和 `schemas.py` 提供基础能力，业务模块不直接依赖 `graph.py` 的实现细节。

测试需要替换模型或视觉服务时，继续替换 `app.agent.graph.structured` 和 `app.agent.graph.retrieve_visual_product_candidates`。这是兼容入口保留这些符号的原因。
