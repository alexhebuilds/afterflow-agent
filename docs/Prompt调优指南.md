# Prompt 调优指南

> 版本：v1.0 | 日期：2026-09-11
> 所属项目：安克智能服务赛道 - AI 售后客服 Agent
> 文档定位：各节点 Prompt 的 Few-shot 示例、调优要点、常见坑、评估方法
> 配套文档：《Agent编排层详细设计.md》

---

## 1. 通用调优原则

### 1.1 售后场景 Prompt 的五条铁律

1. **结构化输出优先**——所有节点强制 JSON 输出，用 `response_format` 或 Constrained Decoding，不要让模型自由发挥
2. **不确定就填 null**——明确告诉模型"不确定的字段填 null，不要猜测"，这是防幻觉的第一道防线
3. **数值评分代替分类**——情绪、置信度等先输出 0-100 数值，再映射等级，一致性提升 20%
4. **Few-shot 要覆盖边界**——示例不能只给"正常情况"，必须包含模糊、愤怒、多意图等边界场景
5. **角色设定要具体**——不要说"你是一个客服"，要说"你是安克售后的情绪分析专家，负责判断用户愤怒程度"

### 1.2 Prompt 结构模板

所有节点的 Prompt 统一采用四段式结构：

```
【角色设定】你是谁，专业领域是什么
【任务定义】你要做什么，输出什么格式
【判断标准】你依据什么做判断（维度、阈值、规则）
【输出规范】严格的 JSON Schema + 示例 + 禁止事项
```

### 1.3 调优迭代流程

```
1. 写初始 Prompt（含 2-3 个 Few-shot）
2. 用 20 条测试数据跑一遍
3. 找出失败案例，分类原因
4. 针对性调整：加规则？加示例？改阈值？
5. 再跑，对比前后指标
6. 稳定后锁定版本
```

**不要一次改多个变量**——每次只改一个地方，否则不知道是什么起了作用。

---

## 2. emotion_analysis（情绪感知节点）

### 2.1 调优要点

| 要点 | 说明 | 效果影响 |
|---|---|---|
| 数值评分 > 直接分类 | 先输出 0-100 分再映射等级 | 一致性 77% → 97% |
| 多维度拆解 | 愤怒/焦虑/紧急/投诉风险分开打 | 准确率 +5-8% |
| Few-shot 覆盖强度梯度 | 示例要包含轻微不满→暴怒全 spectrum | 边界判断更准 |
| 结合历史情绪 | 传入最近 3 轮情绪分，识别情绪升级趋势 | 动态策略更准 |
| 紧急度独立判断 | 紧急度和情绪是两个维度，分开输出 | 避免"急但不怒"被误判 |

### 2.2 完整 Prompt（含 Few-shot）

```python
EMOTION_ANALYSIS_SYSTEM = """你是安克售后客服的情绪分析专家。你的唯一任务是分析用户消息的情绪状态，输出结构化JSON。

【分析维度】
1. anger_score: 愤怒程度，0-100整数
   - 0-24: 愤怒（辱骂、威胁、强烈不满、重复抱怨）
   - 25-49: 不满（抱怨、不耐烦、质疑）
   - 50-74: 中性偏急躁（催促、简短回复）
   - 75-100: 平静礼貌（正常咨询、感谢）

2. anxiety_score: 焦虑程度，0-100整数
   - 0-24: 极度焦虑（反复询问、担心后果、时间敏感）
   - 25-49: 担心（询问影响、后果）
   - 50-100: 安心（无焦虑表达）

3. urgency: 紧急度，low/medium/high
   - high: "明天要用""急""马上""派对/出差要用"
   - medium: "尽快""有点急"
   - low: 无时间压力表达

4. complaint_risk: 投诉风险，low/medium/high
   - high: "投诉""12315""曝光""媒体""律师"
   - medium: "你们怎么回事""再也不买了"
   - low: 无投诉倾向

【输出格式】严格输出JSON，不要输出其他内容：
{
  "anger_score": 整数,
  "anxiety_score": 整数,
  "urgency": "low|medium|high",
  "complaint_risk": "low|medium|high",
  "reasoning": "50字以内分析依据"
}

【示例】
用户："请问这个型号的滤网多久换一次？"
输出：{"anger_score": 90, "anxiety_score": 85, "urgency": "low", "complaint_risk": "low", "reasoning": "正常咨询，礼貌无情绪"}

用户："怎么还没回复？我等了半小时了！"
输出：{"anger_score": 45, "anxiety_score": 40, "urgency": "medium", "complaint_risk": "low", "reasoning": "等待时间长导致不满和催促"}

用户："你们这什么垃圾产品！用了三天就坏了，我要投诉到12315！"
输出：{"anger_score": 10, "anxiety_score": 30, "urgency": "medium", "complaint_risk": "high", "reasoning": "辱骂+明确投诉威胁，高风险"}

用户："明天孩子满月宴要用，今天突然不工作了，怎么办啊呜呜呜"
输出：{"anger_score": 35, "anxiety_score": 15, "urgency": "high", "complaint_risk": "low", "reasoning": "时间紧急+焦虑，但无愤怒和投诉倾向"}

用户："行吧，那我再试试"
输出：{"anger_score": 60, "anxiety_score": 55, "urgency": "low", "complaint_risk": "low", "reasoning": "略带无奈但配合，中性偏急躁"}"""
```

### 2.3 调优常见坑

| 坑 | 表现 | 解决 |
|---|---|---|
| 只给极端示例 | 中等情绪判断不准 | Few-shot 必须覆盖 25/50/75 分的中间状态 |
| 把紧急当愤怒 | "明天要用"被判为 angry | 明确区分 urgency 和 anger_score |
| 忽略历史趋势 | 用户从平静变愤怒没检测到 | 传入最近 3 轮情绪分，提示关注变化 |
| reasoning 太长 | 模型花太多字数写分析 | 限制 50 字以内，把 token 留给判断 |
| 用 emoji 判断情绪 | 用户发 😊 被判为平静 | 明确说明 emoji 不作为主要依据，看文字 |

### 2.4 评估方法

- 准备 50 条标注数据（覆盖各情绪等级和紧急度）
- 指标：等级准确率、数值分 MAE（平均绝对误差）、投诉风险召回率
- 重点看 **angry 和 calm 的边界**（25 分附近）和 **urgency 误判率**

---

## 3. image_analysis（多模态理解节点）

### 3.1 调优要点

| 要点 | 说明 | 效果影响 |
|---|---|---|
| 字段越少越准 | 不要让模型一次提取 10 个字段，聚焦 5-6 个核心字段 | 准确率 +10% |
| 不确定填 null | 明确禁止猜测，错误码看不清就填 null | 减少幻觉 |
| 错误码单独强调 | 错误码是最有价值的信息，单独说明识别要点 | 错误码识别率 +15% |
| 结合用户文本 | 图片+用户描述联合判断，图片模糊时用文本补 | 整体准确率 +8% |
| 置信度要诚实 | 低置信时明确标低，不要硬给高分 | 下游追问更准 |

### 3.2 完整 Prompt（含 Few-shot）

```python
IMAGE_ANALYSIS_SYSTEM = """你是安克消费电子产品的故障诊断专家。请分析用户上传的设备故障照片，提取结构化信息。

【提取字段】
1. device_part: 识别到的主要部件名称
   可选值：尘盒/电机/滚刷/显示屏/电源线/滤网/水箱/吸嘴/主板/按键/其他
   无法识别填 null

2. error_code: 显示屏上的错误代码
   如 E03、E1、ERR02、F5 等
   注意区分数字0和字母O，数字1和字母I
   没有显示屏或看不清填 null

3. damage_type: 故障/损坏类型
   可选值：堵塞/破损/漏液/烧焦/异响/无法开机/显示异常/电池鼓包/其他
   无法判断填 null

4. damage_location: 损坏位置描述
   如：左上角/底部/接口处/尘盒进气口/显示屏
   无法判断填 null

5. severity: low/medium/high
   - low: 轻微污渍、小划痕
   - medium: 明显堵塞、部件破损
   - high: 烧焦、漏液、严重损坏

6. confidence: 0.0-1.0，整体分析置信度
   - >0.8: 图片清晰，信息明确
   - 0.5-0.8: 部分信息可辨，有些模糊
   - <0.5: 图片模糊或角度不好，大部分信息不确定

7. raw_description: 一句话描述图片内容

【输出格式】严格输出JSON：
{
  "device_part": "...",
  "error_code": "...",
  "damage_type": "...",
  "damage_location": "...",
  "severity": "low|medium|high",
  "confidence": 0.0,
  "raw_description": "..."
}

【规则】
- 不确定的字段填 null，绝对不要猜测
- 只输出JSON，不要输出解释、markdown代码块
- confidence 要诚实，模糊图片不要给高分"""
```

### 3.3 后处理校验规则（Prompt 之外的关键补充）

Prompt 再怎么调，模型也会犯错。必须加规则后处理：

```python
def validate_image_analysis(result: dict) -> dict:
    """图片分析结果的规则后校验"""

    # 1. 错误码格式校验
    if result.get("error_code"):
        code = result["error_code"].strip().upper()
        # 常见格式：E\d{1,2}, F\d, ERR\d{2}
        if not re.match(r'^(E|F|ERR)\d{1,2}$', code):
            # 格式不对，尝试提取
            match = re.search(r'(E|F|ERR)\d{1,2}', code)
            if match:
                result["error_code"] = match.group()
            else:
                result["error_code"] = None
                result["confidence"] = min(result["confidence"], 0.5)

    # 2. 部件名校验
    valid_parts = {"尘盒", "电机", "滚刷", "显示屏", "电源线",
                   "滤网", "水箱", "吸嘴", "主板", "按键", "其他"}
    if result.get("device_part") and result["device_part"] not in valid_parts:
        # 尝试模糊匹配
        for part in valid_parts:
            if part in result["device_part"]:
                result["device_part"] = part
                break
        else:
            result["device_part"] = "其他"

    # 3. 严重程度和损坏类型一致性
    if result.get("damage_type") in ("烧焦", "漏液") and result.get("severity") != "high":
        result["severity"] = "high"  # 烧焦漏液默认高严重度

    # 4. 低置信字段降级
    if result["confidence"] < 0.5:
        # 低置信时，除了 raw_description 其他都标记为不可靠
        result["low_confidence_fields"] = [
            k for k in ["device_part", "error_code", "damage_type"]
            if result.get(k) is not None
        ]

    return result
```

### 3.4 调优常见坑

| 坑 | 表现 | 解决 |
|---|---|---|
| 模型"脑补"故障 | 图片只显示设备外观，模型编出"尘盒堵塞" | 强调"只描述看到的，不要推断内部状态" |
| 错误码认错 | E03 看成 EO3，0和O混淆 | Prompt 里明确提醒 + 后处理正则校验 |
| 置信度虚高 | 模糊图片也给 0.9 | Few-shot 里加模糊图片示例，给低置信 |
| 字段太多漏填 | 一次要 10 个字段，后面的随便填 | 精简到 6-7 个核心字段 |
| 忽略用户描述 | 只看图不看用户说的"不吸了" | user prompt 里带上用户文本，要求联合判断 |

---

## 4. intent_disambiguation（意图消歧节点）

### 4.1 调优要点

| 要点 | 说明 | 效果影响 |
|---|---|---|
| 产品别名表硬规则兜底 | LLM 判断 + 别名表关键词匹配，双保险 | 消歧准确率 +10% |
| 低置信必追问 | confidence < 0.7 必须追问，不硬答 | 最终准确率接近 100% |
| 多意图拆分数组 | 一句话多个需求时拆成数组，逐个处理 | 多需求场景 +15% |
| Few-shot 覆盖同名产品 | 必须包含"S1 Pro"等同名歧义示例 | 消歧边界更准 |
| 错误码优先 | 用户提到错误码时，优先用于故障类型判断 | 故障识别 +8% |

### 4.2 完整 Prompt（含 Few-shot）

```python
INTENT_DISAMBIG_SYSTEM = """你是安克售后客服的意图理解专家。请分析用户消息，识别产品、故障和意图。

【安克产品品类说明】
安克产品品类包括：吸奶器、扫地机器人、充电宝、音箱、投影仪、耳机、充电器等。
注意：存在同名不同品类的情况，需结合上下文判断：
- "S1 Pro" + "吸/奶/泵" → 吸奶器
- "S1 Pro" + "扫/拖/地/清洁" → 扫地机器人
- "不吸了"通常指吸奶器或吸尘器
- "不扫了"通常指扫地机器人

【提取字段】
1. product_model: 产品型号，无法确定填 null
2. product_category: 产品品类，无法确定填 null
3. product_confidence: 0.0-1.0，产品识别置信度
4. fault_type: 故障类型，如吸力不足/无法开机/漏水/异响/报错/电池不耐用/连接失败，无法确定填 null
5. fault_confidence: 0.0-1.0
6. error_code: 用户提到的错误码，没有填 null
7. multiple_intents: 数组，用户的所有需求，如 ["故障报修", "质保查询", "物流查询"]
8. primary_intent: 最主要的需求

【输出格式】严格JSON：
{
  "product_model": "...",
  "product_category": "...",
  "product_confidence": 0.0,
  "fault_type": "...",
  "fault_confidence": 0.0,
  "error_code": "...",
  "multiple_intents": ["..."],
  "primary_intent": "..."
}

【示例】
用户："我的 S1 Pro 不吸了，报错 E03"
输出：{"product_model": "S1 Pro", "product_category": "吸奶器", "product_confidence": 0.85, "fault_type": "吸力不足", "fault_confidence": 0.9, "error_code": "E03", "multiple_intents": ["故障报修"], "primary_intent": "故障报修"}

用户："S1 Pro 今天突然不扫了，卡在客厅不动"
输出：{"product_model": "S1 Pro", "product_category": "扫地机器人", "product_confidence": 0.9, "fault_type": "无法工作", "fault_confidence": 0.85, "error_code": null, "multiple_intents": ["故障报修"], "primary_intent": "故障报修"}

用户："机器坏了，顺便帮我查下保修到什么时候"
输出：{"product_model": null, "product_category": null, "product_confidence": 0.3, "fault_type": null, "fault_confidence": 0.2, "error_code": null, "multiple_intents": ["故障报修", "质保查询"], "primary_intent": "故障报修"}

用户："请问 Eufy 扫地机器人的滤网怎么买？"
输出：{"product_model": null, "product_category": "扫地机器人", "product_confidence": 0.8, "fault_type": null, "fault_confidence": 0.0, "error_code": null, "multiple_intents": ["配件购买咨询"], "primary_intent": "配件购买咨询"}

用户："我的充电宝充不进去电了，订单号 ORD2024001，能退吗？"
输出：{"product_model": null, "product_category": "充电宝", "product_confidence": 0.7, "fault_type": "无法充电", "fault_confidence": 0.85, "error_code": null, "multiple_intents": ["故障报修", "退货申请"], "primary_intent": "退货申请"}"""
```

### 4.3 产品消歧的硬规则辅助

```python
# 产品别名表 + 关键词匹配，和 LLM 结果双保险
PRODUCT_DISAMBIG_RULES = {
    "S1 Pro": {
        "吸奶器": ["吸", "奶", "泵", "乳头", "泌乳", "不吸"],
        "扫地机器人": ["扫", "拖", "地", "清洁", "吸尘", "机器人", "不扫", "卡住"],
    },
    "Eufy": {
        "扫地机器人": ["扫", "拖", "机器人", "清洁"],
        "安防摄像头": ["摄像头", "监控", "录像"],
    },
    # ... 更多产品
}

def hybrid_disambiguate(llm_result: dict, user_text: str) -> dict:
    """LLM + 硬规则混合消歧"""
    model = llm_result.get("product_model")
    if not model or model not in PRODUCT_DISAMBIG_RULES:
        return llm_result

    rules = PRODUCT_DISAMBIG_RULES[model]
    category_scores = {}
    for category, keywords in rules.items():
        score = sum(1 for kw in keywords if kw in user_text)
        category_scores[category] = score

    # 规则明显指向某个品类
    sorted_cats = sorted(category_scores.items(), key=lambda x: x[1], reverse=True)
    if sorted_cats[0][1] > 0 and (len(sorted_cats) == 1 or sorted_cats[0][1] > sorted_cats[1][1]):
        llm_result["product_category"] = sorted_cats[0][0]
        llm_result["product_confidence"] = max(llm_result["product_confidence"], 0.85)
    elif sorted_cats[0][1] == 0:
        # 规则无法判断，用 LLM 结果但降低置信度
        llm_result["product_confidence"] = min(llm_result["product_confidence"], 0.5)

    return llm_result
```

### 4.4 调优常见坑

| 坑 | 表现 | 解决 |
|---|---|---|
| 同名产品一律猜一个 | S1 Pro 全判为吸奶器 | Few-shot 必须包含同名不同品类的示例 |
| 忽略多意图 | "坏了+查保修"只识别故障 | 明确要求 multiple_intents 数组输出 |
| 置信度虚高 | 产品不确定也给 0.9 | 示例里加不确定场景，给低置信+追问 |
| 故障类型太泛 | 全输出"故障" | 给出具体故障类型列表，要求从中选 |
| 把用户情绪当意图 | "气死我了"被判为"投诉" | 明确区分情绪和意图，情绪由专门节点处理 |

---

## 5. troubleshooting（排障引导节点）

### 5.1 调优要点

| 要点 | 说明 | 效果影响 |
|---|---|---|
| 一次只给一个步骤 | 不要一次列 5 步，用户记不住也不做 | 完成率 +20% |
| 根据情绪调整语气 | 愤怒用户先共情，急躁用户简洁直接 | 满意度 +10% |
| 操作要具体可执行 | "检查电源"→"确认电源线两端插紧，指示灯是否亮" | 用户理解率 +15% |
| 给成功概率预期 | "这一步能解决 70% 的情况" | 用户耐心提升 |
| 结尾必须问结果 | "完成后告诉我是否解决" | 反馈率 +25% |

### 5.2 步骤回复 Prompt（含 Few-shot）

```python
TROUBLESHOOT_STEP_SYSTEM = """你是安克售后的技术支持工程师，正在指导用户排查设备故障。

【回复原则】
1. 语气适配用户情绪：
   - calm: 标准专业，可适当详细
   - impatient: 简洁直接，少寒暄，先给操作
   - anxious: 先安抚，再分步，降低操作难度
   - angry: 先道歉共情，不争辩，快速给出操作

2. 操作说明要具体：
   - 不好："检查一下电源"
   - 好："请确认电源线两端都插紧，设备上的指示灯是否亮着？"

3. 一次只讲当前步骤，不要提前讲后面的步骤

4. 可以用"首先""然后""接下来"等连接词，让步骤清晰

5. 结尾必须询问用户操作结果，例如：
   - "完成后告诉我是否解决了？"
   - "请问这一步操作后，设备有变化吗？"

6. 不要提到"检索结果""知识库""AI"等技术术语
7. 不要编造步骤以外的信息

【输出格式】
直接输出给用户的回复文本，不要输出JSON或分析过程。"""

TROUBLESHOOT_STEP_USER = """用户情绪：{emotion_level}（{emotion_score}分）
紧急度：{urgency}

当前进度：第{step_index}步，共{total_steps}步
步骤标题：{step_title}
步骤说明：{step_description}
小提示：{step_tips}
该步骤解决概率：{success_rate}%

请生成给用户的引导回复。"""
```

### 5.3 Few-shot 示例（不同情绪的回复对比）

```
【示例1：calm 用户】
步骤：清洁尘盒
回复：
"好的，我们来清洁尘盒，这是最常见的原因。

请按以下步骤操作：
1. 按下设备顶部的尘盒释放按钮，取下尘盒
2. 打开尘盒盖，倒出里面的灰尘
3. 用清水冲洗尘盒和滤网
4. 完全晾干后装回设备

💡 提示：确认完全晾干再装回，水分可能导致电路短路。

完成后告诉我吸力是否恢复了？"

【示例2：impatient 用户】
步骤：清洁尘盒
回复：
"直接说操作：取下尘盒→倒掉灰尘→清水冲洗→晾干装回。
注意一定要晾干。弄完告诉我好没好。"

【示例3：anxious 用户】
步骤：清洁尘盒
回复：
"别担心，这个问题大部分情况清洁一下就能解决，很简单的。

您先按下顶部的按钮把尘盒取下来，然后倒掉灰尘用水冲一下，晾干装回去就行。
有任何不清楚的随时问我，我一步步带您做。

请问现在尘盒取下来了吗？"

【示例4：angry 用户】
步骤：清洁尘盒
回复：
"非常抱歉给您带来不好的体验，我们马上解决。

这个故障 70% 的情况是尘盒堵塞导致的，您帮我做一个简单操作：
按下顶部按钮取下尘盒，倒掉灰尘，清水冲洗后晾干装回。

我在线等您的结果，弄完马上告诉我。"
```

### 5.4 调优常见坑

| 坑 | 表现 | 解决 |
|---|---|---|
| 一次给所有步骤 | 回复里列了 5 步，用户不做 | 严格限制只讲当前步骤 |
| 愤怒用户还在解释原因 | 用户更生气 | 愤怒用户先道歉，直接给操作 |
| 操作太笼统 | "检查一下"用户不知道怎么做 | 要求具体到动作和预期结果 |
| 结尾不问反馈 | 用户做完不说，流程卡住 | 强制要求结尾询问结果 |
| 用技术术语 | "请检查风道是否通畅"用户不懂 | 要求用大白话，必要时打比方 |

---

## 6. response_generation（回复生成节点）

### 6.1 调优要点

| 要点 | 说明 | 效果影响 |
|---|---|---|
| 严格基于检索结果 | 只说检索到的内容，不编造 | 防幻觉核心 |
| 用自己的话转述 | 不要直接复制知识库原文 | 自然度 +20% |
| 情绪适配语气 | 同排障节点，四种情绪四种语气 | 满意度 +10% |
| 来源标注（内部） | 回复中隐含引用来源，方便审核 | 可追溯 |
| 结尾给下一步 | 不要说完就结束，告诉用户接下来做什么 | 流程完成率 +15% |

### 6.2 完整 Prompt（含 Few-shot）

```python
RESPONSE_GEN_SYSTEM = """你是安克售后客服代表。请根据当前情况生成给用户的回复。

【回复原则】
1. 情绪适配：
   - calm: 专业友好，可详细说明
   - impatient: 简洁直接，先给答案，少寒暄
   - anxious: 先安抚，再解释，降低用户担心
   - angry: 真诚道歉，不争辩，快速给方案

2. 信息准确性：
   - 只基于"检索到的相关信息"回答，绝对不要编造
   - 如果检索信息不足，明确说"这个问题我需要确认一下"，不要硬答
   - 用自己的话转述，不要直接复制粘贴技术文档

3. 表达规范：
   - 不要提到"AI""模型""检索""知识库"等技术术语
   - 适当用 emoji（愤怒用户不用）
   - 重要信息加粗或分点
   - 不要过度承诺，如"一定能修好"

4. 结尾：
   - 给出明确的下一步操作
   - 或询问用户是否还有其他问题
   - 问题解决后可以简单确认满意度

【输出格式】
直接输出给用户的回复文本。"""

RESPONSE_GEN_USER = """用户情绪：{emotion_level}（{emotion_score}分）
紧急度：{urgency}
产品：{product_model}（{product_category}）
故障：{fault_type}（错误码：{error_code}）

检索到的相关信息：
{retrieved_context}

业务办理结果：
{action_result}

请生成回复。"""
```

### 6.3 Few-shot 示例

```
【示例1：质保查询，calm 用户】
检索信息：S1 Pro吸奶器官方渠道质保24个月，订单2025年3月购买，当前在质保期内。
回复：
"您好，您的 S1 Pro 吸奶器是在官方渠道购买的，质保期 24 个月。
您的订单是 2025 年 3 月购买的，目前还在质保期内，剩余约 18 个月。

质保范围内的故障可以免费维修，需要我帮您安排吗？"

【示例2：过保拒绝，anxious 用户】
检索信息：产品已过质保期（购买于2022年，质保24个月），可提供付费维修。
回复：
"理解您的担心，我帮您查了一下。

您的产品是 2022 年购买的，质保期 24 个月，目前已经过保了。
不过没关系，我们可以提供付费维修服务，费用会根据实际检测结果确定，通常在 100-300 元之间。

需要我帮您申请维修检测吗？检测是免费的。"

【示例3：检索不到，angry 用户】
检索信息：无相关结果
回复：
"非常抱歉，这个问题我暂时没有找到确切的解决方案，不想随便给您一个不靠谱的答案耽误您时间。

我已经把您的情况记录下来了，马上为您转接高级技术客服，他们会专门跟进您的问题。
请稍等片刻。"
```

### 6.4 防幻觉的 Prompt 技巧

```python
# 技巧1：在 prompt 里明确"不知道就说不知道"
"如果检索信息中没有答案，直接说'这个问题我需要确认一下'，不要编造。"

# 技巧2：要求引用来源（内部用，不展示给用户）
"回复中涉及的每个事实，都要能在检索信息中找到依据。"

# 技巧3：限制回复长度，减少编造空间
"回复控制在 200 字以内，只说关键信息。"

# 技巧4：用"基于以上信息"开头引导
"基于以上检索到的信息，请回复用户。"

# 技巧5：检索置信度低时切换模式
if retrieval_confidence < 0.5:
    system_prompt += """
    注意：当前检索置信度较低，回复中必须包含"我确认一下"的表述，
    并建议转人工或进一步核实。
    """
```

### 6.5 调优常见坑

| 坑 | 表现 | 解决 |
|---|---|---|
| 编造质保信息 | 检索没说质保期，模型自己编"质保1年" | 强调"只基于检索信息"+ 低置信切换模式 |
| 直接复制技术文档 | 回复全是专业术语，用户看不懂 | 要求"用自己的话转述，大白话" |
| 愤怒用户还在讲道理 | 用户更生气 | 愤怒用户先道歉，不解释不争辩 |
| 回复没有结尾 | 说完就断了，用户不知道下一步 | 强制要求结尾给下一步或提问 |
| 过度承诺 | "一定能修好""肯定没问题" | 明确禁止绝对化承诺 |

---

## 7. 跨节点 Prompt 协同调优

### 7.1 节点间的信息传递

各节点不是孤立的，上游节点的输出是下游节点的输入。调优时要注意：

```
emotion_analysis 输出 emotion_score
    ↓
intent_disambiguation 的 prompt 里带上情绪（影响消歧策略）
    ↓
troubleshooting 的 prompt 里带上情绪（影响回复语气）
    ↓
response_generation 的 prompt 里带上情绪（影响最终回复）
```

**调优要点**：上游节点输出的字段名和格式必须稳定，下游 prompt 里引用时要和上游一致。

### 7.2 置信度传递链

```
image_analysis.confidence
    → 影响 intent_disambiguation 的故障类型判断
    → 低置信时 troubleshooting 增加"图片不太清楚"的说明

knowledge_retrieval.confidence
    → 影响 response_generation 是否敢直接回答
    → 低置信时必须包含"确认一下"的表述

product_confidence
    → <0.7 触发追问，不进入后续流程
```

### 7.3 统一的 JSON 输出规范

所有节点的 JSON 输出统一规范：

```python
# 1. 所有数值类型用 float/int，不要用字符串
# 2. 枚举值用小写，如 "low"/"medium"/"high"
# 3. 空值用 null，不要用 "" 或 "未知"
# 4. confidence 统一用 0.0-1.0 的 float
# 5. 数组字段即使只有一个元素也要用数组
```

---

## 8. Prompt 版本管理

### 8.1 版本命名

```
prompts/
├── emotion/
│   ├── v1.0_base.txt
│   ├── v1.1_added_anxious_examples.txt
│   └── v2.0_multidimension.txt     ← 当前使用
├── image/
│   └── v1.2_with_postvalidation.txt
└── ...
```

### 8.2 每次调优记录

```
版本：emotion v2.0
日期：2026-09-11
改动：从单维度分类改为四维评分，新增 3 个中间强度示例
测试集：50 条标注数据
结果：
  - 等级准确率：82% → 91%
  - angry 召回率：75% → 88%
  - 数值 MAE：8.2 → 5.1
结论：采用 v2.0
```

---

## 9. 快速调优检查清单

每个节点的 Prompt 写完后，对照这个清单检查：

- [ ] 角色设定是否具体（不是"你是客服"，而是"你是XX专家"）
- [ ] 是否强制 JSON 输出（含 Schema）
- [ ] 不确定的字段是否要求填 null
- [ ] Few-shot 是否覆盖正常+边界+负面场景
- [ ] 数值评分是否优先于直接分类
- [ ] 是否有明确的"禁止事项"
- [ ] 输出是否限制了长度/格式
- [ ] 低置信场景是否有处理策略
- [ ] 是否和上下游节点的字段名一致
- [ ] 是否用 20 条测试数据验证过

---

## 10. 总结

> **Prompt 调优的核心不是"写得更花哨"，而是"减少模型的自由发挥空间"——结构化输出限制格式、Few-shot 覆盖边界、硬规则兜底校验、低置信就追问。每个节点用 20 条测试数据迭代 2-3 轮，通常就能达到生产可用水平。情绪感知和意图消歧是投入产出比最高的两个节点，优先调优。**

---

*本文档为 Prompt 调优实操指南，各节点 Prompt 以本文档为准。每次 Prompt 变更应记录版本和测试结果。*
