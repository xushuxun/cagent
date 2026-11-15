# Pydantic AI 技术选型

## 结论

Cagent 使用普通 Python 控制确定性流水线，Pydantic AI 只承担目录、报表结构和业务语义等模型判断。

当前组合：

```text
Agent + NativeOutput + Pydantic schema
→ 短任务说明与完整、同构的 few-shot
→ output validator / ModelRetry 反馈错误
→ 程序执行 Decimal 计算
→ 真实 Case 评估质量、耗时和 token
```

不让自由 Agent 搜索整份年报，不让模型执行最终财务计算，不用长规则列表代替完整示例。

## 核心组件

| 组件 | 用途 | 本项目选择 |
| --- | --- | --- |
| Agent | 模型调用、依赖、工具和输出的统一入口 | 作为受控的结构化调用器，不承担自主研究 |
| Tool Output | 默认通过输出工具返回结构 | 不优先；实测完整性和速度较差 |
| Native Output | 使用模型原生 JSON Schema 能力 | 当前采用；本地服务实测速度最好 |
| Prompted Output | 在提示中提供 schema，再解析文本 | 作为备用；实测较慢 |
| Output function | 用函数处理模型最终输出 | 可用于校验，不用于改变财务事实 |
| Output validator | 在输出阶段加入业务检查 | 用于页码、期间唯一值、结构和公式位置 |
| ModelRetry | 将校验错误反馈给模型 | 用于局部修正；不能让公式错误阻断整表 |
| UsageLimits | 限制输出、请求和工具调用 | 防止失控；不能用限额掩盖任务拆分问题 |
| Dependencies | 向指令、工具和校验器注入上下文 | 传入文档、报表边界和当前页信息 |
| Function tools | 读取指定页面等明确操作 | 只在范围明确时使用，不用于自由探索 |

官方文档：[Agents](https://ai.pydantic.dev/agents/)、[Output](https://ai.pydantic.dev/output/)。

## Harness 与流程组件

| 组件 | 判断 |
| --- | --- |
| Capabilities | 是可复用的行为包，但当前简单流水线不需要抽象为通用能力 |
| Coder / Researcher | 不适用；目标是受控财务提取，不是编程或开放网络研究 |
| Planning / Subagents / Dynamic Workflow | 会增加执行路径和上下文，不采用 |
| Refine Output | 通用重写不理解财务算术，不替代程序校验 |
| Code Mode | 会让模型介入代码生成与执行，不符合确定性计算边界 |
| Memory / Compaction | 当前按公告和报表保存成果，不需要会话记忆框架 |
| Step Persistence | 长任务可考虑；当前使用分报表 JSON 断点已能恢复 |
| Durable Execution | Temporal、DBOS 等对当前本地任务过重 |
| Caching | 优先利用本地服务 prefill；有实测需求后再增加缓存组件 |

官方文档：[Harness](https://ai.pydantic.dev/harness/)、[Capabilities](https://ai.pydantic.dev/capabilities/)、[Durable Execution](https://ai.pydantic.dev/durable_execution/)。

## 评估与优化

### Pydantic Evals

使用 `Dataset → Case → Experiment → EvaluationReport`：

- 对同一批真实年报 Case 比较不同实现；
- 记录质量、耗时、模型调用和 token；
- 保留每个 Case 的失败原因，而不是只看总分。

官方文档：[Evals](https://ai.pydantic.dev/evals/)、[Core Concepts](https://ai.pydantic.dev/evals/core-concepts/)。

### Evaluator 分工

- 确定性 Evaluator：结构、行数、期间、页码、数值格式、公式位置和算术差额。
- 自定义领域 Evaluator：报表勾稽、缺失状态、财务指标输入完整性。
- LLMJudge：科目语义、内容完整性和业务陈述是否忠于原文。
- Span-based Evaluator：重试次数、工具路径、耗时以及是否偶然得到正确结果。

LLMJudge 也会误报，不能作为唯一质量裁判。Judge 本身需要人工确认样本验证。

官方文档：[Evaluators](https://ai.pydantic.dev/evals/evaluators/)、[Custom Evaluators](https://ai.pydantic.dev/evals/evaluators/custom/)、[LLMJudge](https://ai.pydantic.dev/evals/evaluators/llm-judge/)、[Span-Based Evaluation](https://ai.pydantic.dev/evals/evaluators/span-based/)。

### 数据抽取的字段级评分

官方 GEPA 示例使用联系人抽取任务，通过 `FieldAccuracyEvaluator` 统计字段正确数和准确率，而不是只判断整个对象对错。

Cagent 对应指标：

- 科目行准确率与漏行率；
- 数值单元格准确率；
- 期间错序率；
- 符号错误率；
- 页码错误率；
- 勾稽通过率；
- 财务指标可计算率。

官方案例：[Automated Prompt Optimization with GEPA](https://pydantic.dev/articles/prompt-optimization-with-gepa)。

### GEPA 的采用边界

可借鉴“评估 → 失败反馈 → 新候选 → 接受或回退”的闭环，以及训练页与验证页分离。

不直接追求官方示例中的长规则 Prompt。Cagent 优先优化：

- 任务拆分；
- 输出 schema；
- 完整、真实、同构的 few-shot；
- 错误反馈内容。

## 当前实验结论

- 自由 Agent 曾在 16 次工具调用预算内未收敛。
- 默认 Tool Output 在部分任务中出现超长输出或不完整表格。
- `reasoning_effort=none` 可让本地服务不再返回 reasoning 内容。
- NativeOutput 在同一合并利润表实验中约 30 秒完成 42 行，首行数值和期间顺序正确；PromptedOutput 明显更慢。
- 单表速度改善不等于整表正确。完整性、语义和算术必须分开评估。

最终选型原则是：模型能力只用于语义不确定性，所有可确定的内容都由程序和证据约束。
