# Agent 可观测性代码审查报告

## 审查范围

- `backend/app/agent/observability.py`
- `backend/app/agent/provider.py`
- `backend/app/agent/tools.py`
- `backend/app/config.py`
- `backend/pyproject.toml`
- `docker-compose.yml`
- `backend/tests/test_orchestration.py`

## 审查结果

- 新增可选 Langfuse 适配器，未配置凭据时不影响业务运行。
- 模型调用会上报 generation 观测，工具调用会上报 tool 观测。
- 观测输入会脱敏订单号、Token、地址、SN 和 Authorization。
- 本地 DecisionEvent、NodeExecution、ToolRun 和 provider_usage 继续保留。
- Langfuse 异常会被吞掉，不会阻塞 Agent 主链路。
- 代码质量检查为 A，质量分 95。

## 验证结果

- 可观测性脱敏 smoke check：通过
- Python 编译检查：通过
- Git 空白字符检查：通过

## 未解决问题

- 当前没有真实 Langfuse 项目凭据，未验证云端 Trace 展示。
- 当前环境没有独立 `code-reviewer` 和 `ubuntu-vm` 代理。

## 2026-12-17 节点与规划观测审查

范围为 backend/app/agent 下的运行时、规划评估和模型用量记录。以下问题已修复。

- 高 · provider.py 第 259 行缺少观测函数导入，会中断模型用量记录。已补齐导入并模拟验证用量回调。
- 中 · runtime.py 第 196、252 行原先在事务内上报，可能误报已回滚的节点。改为提交后发送开始和完成事件，只记录是否有恢复数据。模拟验证回滚不发送完成事件，成功提交后发送一次。
- 中 · planning.py 第 87 行评估记录无法关联运行。补充运行和尝试标识，用下一跳判断是否选择重规划。模拟两轮评估仅首轮选择重规划。

本地模块导入、Ruff F821 和差异检查通过。未运行全量测试、Ubuntu 验证或真实 Langfuse 联调。节点事件未测量实际执行耗时。
