# RAG 检索模块接口文档

> 版本：v1.1
> 状态：Active
> 文档层级：模块接口契约（给上游意图/编排节点与下游决策节点）
> 上游：理解层（产品实体产出）→ Agent 编排层（`retrieve_knowledge` 工具委派）
> 下游：Agent 决策节点（据 `found`/`confidence`/`support_status` 决定是否采用）
> 导航：[文档中心](../../README.md)

本模块负责「问题 → 知识库语义/词汇召回 → 排障 SOP/知识内容」，返回带置信度的结果供下游 Agent 节点决策。

---

## 1. 模块分层

| 层级 | 入口 | 定位 |
|---|---|---|
| Agent 工具层 | `retrieve_knowledge`（`app/agent/tools.py`） | Agent 编排委派的唯一工具；输入 `KnowledgeInput`，输出 `KnowledgeResult` |
| 混合检索主入口 | `_hybrid_retrieve(db, query, product, limit)`（`app/agent/tools.py`） | BM25 路 + bge-m3 向量路做 RRF 融合 |
| 词汇路 | `retrieve_with_diagnostics(db, query, limit, product)`（`app/knowledge.py`） | BM25 + 256 维特征哈希余弦 |
| 向量路 | `vector_store.query(text, limit, product, category)`（`app/vector_store.py`） | bge-m3 + Chroma 语义余弦 |

---

## 2. 输入参数

### 2.1 Agent 工具层（`retrieve_knowledge`）

```python
KnowledgeInput(
    agent_role="knowledge",
    product: str,                 # 必填：产品型号 PN（如 "T2080"）
    query: str,                   # 必填：问题/症状文本，≤2000 字符
    tried_step_ids: list[str],    # 可选：已尝试过的排障步骤，用于去重
)
```

### 2.2 检索函数层

```python
_hybrid_retrieve(db, query, product="", limit=5)            # -> dict
retrieve_with_diagnostics(db, query, limit=5, product="")   # -> dict
vector_store.query(text, limit=5, product="", category="")  # -> list[dict]
```

| 参数 | 类型 | 必填 | 意义 | 约定 |
|---|---|---|---|---|
| `query` / `text` | str | 是 | 问题/症状文本，中英文均可 | 来自理解层 `symptom`/`objective` |
| `product` | str | 否* | 产品过滤 | **必须是 PN**（如 `T2080`），非产品名 |
| `limit` | int | 否 | 返回条数 | 默认 5 |
| `category` | str | 否 | 产品类别过滤 | `robovac` / `breast_pump` / `security`（仅向量层） |

> \* Agent 工具层 `KnowledgeInput.product` 为必填；函数层 `product=""` 时不过滤。

### 2.3 `product` 参数的关键约束

- **契约：`product` 传产品型号 PN（`T2080`），不是产品名。** 产品名→PN 的解析属于理解层职责。
- 检索层内部 `product_numbers()` 会对 `product` 做 `T[A-Z0-9]{3,7}` 正则抽取 PN；纯 PN 输入正确命中。
- 传产品名不可靠（如 `"扫地机器人 s1"` 会解析为空 → 不过滤 → 跨型号召回）。**上游必须保证已把产品解析为 PN。**
- 当前理解层 `product_overrides` 覆盖需与知识库实际 PN 对齐（详见理解层专项）。

---

## 3. 返回结果

> **变更标注**：下列字段中，`found` 与 `confidence` 为**本次新增**（其余为原有字段），分别支撑下游节点判断「是否检索到内容」与「结果可信度」。

### 3.1 Agent 工具层（`KnowledgeResult`）

| 字段 | 类型 | 意义 |
|---|---|---|
| `status` | `supported` / `no_answer` / `conflict` / `error` | 知识领域结果 |
| `retrieval_status` | `answerable` / `no_answer` / `conflict` | 与工具调用错误分离的检索三态 |
| `found` | bool | 是否有可作为回答证据的来源或 SOP；推荐资源不参与该判定 |
| `product` | str | 本次检索的产品 PN |
| `sources` | `list[dict]` | 检索到的内容（字段见 3.3） |
| `sop_id` | str \| null | 命中的已发布 SOP id |
| `source_ids` | list[str] | 结果分块 id 列表 |
| `hypotheses` | list | 排障假设（仅 troubleshoot 任务） |
| `retrieval_mode` | str | 检索模式标识 |
| `vector_kind` | str | 向量类型标识 |
| `index_version` | str | 索引版本 |
| `manifest_sha256` | str | 当前不可变发布清单摘要 |
| `index_released` | bool | 是否来自已激活发布指针 |
| `support_threshold_bps` | int | 支撑分阈值（1200） |
| `candidate_count` | int | 融合后候选总数 |
| `rejected_unsupported` | int | 低于阈值被拒的候选数 |
| `conflict_groups` | list[dict] | 同权威、同来源标识但内容不同的冲突组 |

> `status/retrieval_status` 只由当前发布清单内且 SHA 一致的 `sources` 或 SOP 决定。官方文档/视频推荐保留为非证据 `resources`，不得单独把结果提升为 `answerable`。

### 3.2 检索模块顶层（`_hybrid_retrieve` / `retrieve_with_diagnostics` 的 dict）

| 字段 | 类型 | 意义 |
|---|---|---|
| `found` | bool | **是否检索到内容**（`sources` 非空）。检索不到时置 False（**本次新增**） |
| `retrieval_status` | str | `answerable` / `no_answer` / `conflict` |
| `sources` | list[dict] | 检索结果（见 3.3） |
| `retrieval_mode` | str | `bm25+bge-m3+rrf`（混合）/ `bm25+local_feature_hashing+...`（词汇路） |
| `vector_kind` | str | `bge-m3-chroma` / `local_feature_hashing_not_learned_embedding` |
| `index_version` | str | `published-content.bm25.bge-m3.hybrid.v1` 等 |
| `manifest_sha256` | str | 当前发布清单摘要 |
| `index_released` | bool | 当前投影是否由发布指针激活 |
| `support_threshold_bps` | int | 支撑分阈值，固定 1200 |
| `candidate_count` | int | 融合后候选总数（未裁剪） |
| `rejected_unsupported` | int | 低于阈值被拒的候选数 |
| `conflict_groups` | list[dict] | 未被权威层优先级消解的冲突来源 |

线上词汇路和向量路都先按激活清单的对象 ID 与内容 SHA 过滤。低于支持阈值的最近邻不进入 `sources`；同一 `source_record_id` 的同权威不同内容返回 `conflict` 并保留冲突来源，不由模型自行挑选。

### 3.3 每条 `sources[i]` 的字段

公共字段：

| 字段 | 类型 | 意义 |
|---|---|---|
| `id` | str | 分块 / 知识条目 id |
| `document_id` | str | 所属文档 id |
| `title` | str | 标题（如「T2080 S1 Pro has E4: Side brush…」） |
| `url` | str | 溯源链接（含 `#row=` / `#page=` 锚点） |
| `page` | int \| null | 源页码 |
| `content` | str | 排障步骤 / 答案原文 |
| `sha256` | str | 源文档内容哈希 |
| `product_numbers` | list[str] | 适用产品 PN 列表 |
| `confidence` | float | **置信度 0~1**（`support_bps / 10000`），供下游决策（**本次新增**） |
| `support_bps` | int | 支撑分 0~10000 |
| `support_status` | `supported` / `insufficient` | 硬阈值判断（`support_bps ≥ 1200` 为 supported） |
| `retrieval` | dict | 各类分数字段（见 3.4） |

向量路额外字段：

| 字段 | 类型 | 意义 |
|---|---|---|
| `score` | float | bge-m3 余弦原始值（0~1） |
| `product_category` | str | 产品类别（robovac / breast_pump / security） |

### 3.4 `sources[i].retrieval` 子字段

| 字段 | 意义 |
|---|---|
| `mode` | 检索模式标识 |
| `vector_kind` | 向量类型标识 |
| `index_version` | 索引版本 |
| `bm25_score` | BM25 词汇分 |
| `vector_cosine` | 余弦相似度（**注意：BM25 路为 256 维特征哈希余弦；向量路为 bge-m3 余弦**） |
| `rrf_score` | RRF 融合分 |
| `rerank_score` | 重排分 |

---

## 4. 调用示例

```python
from app.agent.tools import _hybrid_retrieve
from app.db import SessionLocal

with SessionLocal() as db:
    result = _hybrid_retrieve(db, "side brush", product="T2080", limit=3)
    # result["found"]            -> True
    # result["candidate_count"]  -> 3
    # result["sources"][0]["confidence"] -> 0.8048
    # result["sources"][0]["support_status"] -> "supported"
```

检索不到（产品无内容）时的返回：

```python
result = _hybrid_retrieve(db, "任意故障", product="T9999")
# result["found"]            -> False
# result["sources"]          -> []
# result["candidate_count"]  -> 0
```

---

## 5. 分数口径说明（重要）

以下分数算法适用于当前实现，两路存在**口径不一致**，下游采用时须注意：

**分词** `tokens()`：NFKC 归一 + 小写；英文按 `[a-z0-9]+` 切；中文按相邻两字 bigram 切（`滚刷不转` → `滚刷/刷不/不转`）。

**BM25 路**（`retrieve_with_diagnostics`）：

```
bm25_score = Σ_idf(t) × (tf × (k1+1)) / (tf + k1×(1−b+b×dl/avgdl))，k1=2.2, b=0.75
vector_cosine = 256 维特征哈希向量的余弦（blake2b 哈希，非学习嵌入）
coverage = |query词 ∩ content词| / |query词|
support_bps = min(1, 0.65×coverage + 0.35×vector_cosine) × 10000（product 不匹配则 0）
rerank_score = rrf_score + 0.20×coverage + 0.15×vector_cosine
confidence = support_bps / 10000
```

**向量路**（`vector_store.query` → `_hybrid_retrieve`）：

```
score / vector_cosine = bge-m3 1024 维余弦（0~1）
support_bps = min(1, cosine) × 10000
confidence = support_bps / 10000 = cosine
```

**RRF 融合**：两路各自按分排序得 rank，`rrf = Σ 1/(60 + rank)`，最终按 rrf 降序取 top-limit。

**两个已知口径不一致（现状即如此）：**

1. `vector_cosine` 字段名在两路含义不同：BM25 路是 256 维特征哈希余弦，向量路是 bge-m3 余弦。
2. `confidence`/`support_bps` 两路刻度不同：BM25 路含 coverage 项，向量路纯 cosine；且 bge-m3 对无关文本有 ~0.4 基线余弦，相同 `confidence` 数值两路含金量不一致。

> 若需将 `confidence` 作为统一可比指标，应做口径归一（按 bge-m3 余弦分布校准，或统一改用 RRF 排名分），属后续工作。
