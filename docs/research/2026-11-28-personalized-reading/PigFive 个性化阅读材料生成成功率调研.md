# PigFive 个性化阅读材料生成成功率调研

2026-11-28｜核对公开仓库提交 `20ca097dedd8f45ba6f94a9d2593684bba81e6ca`。这是方案调研，未查看 Mac 历史数据、未调用线上模型、未改 PigFive 代码。

## 结论：先按失败环节分流，本体只负责选对学习证据

推荐的最小改动是：**冻结一个学习目标 → 用目标 ID 检索笔记 → 只有明确可用的正例才给写作模型 → 错在哪一层就修哪一层 → 验收整包。** 不建议先重做笔记系统或引入图数据库。若查到多数失败是空响应、截断或超时，应该先处理模型调用，再做本体对照。

前一轮已有两条不同类型的证据：合成检索试验中，固定正确目标后，按 ID 查和按本体查都命中 30/30；本体主要提高对照例句的齐全程度（7/10 → 10/10，使用试验关系；只用现有目录关系是 8/10）。合成后端回放中，空白归一化使 3 个误判恢复，整包通过从 1/10 到 4/10。前者没有跑生成，后者刻意包含多种空白异常，都不能外推真实成功率。

## 先看当前系统已经做了什么

- **目标与笔记没有在同一个时点选定。** 当前工作流入口已经收到了上下文，才规划本次语法目标；文章提示词随后已明确要求锚点恰好出现一次。重试也已经会给“缺目标、重复、段落重复”等错误提示。光多写一句“请用该语法”不是新方案。[工作流目标选择](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/workflows/personalized_graph.py#L79-L108) · [文章提示和现有重试指令](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/integrations/models/model_adapters.py#L194-L278)
- **空响应和“字段不合规”走的不是同一条路。** 文章节点只捕获 `ValidationError` 和 `ValueError` 做即时重试；模型层的空正文和非 JSON 则包装成 `ModelProviderRequestError`（继承 `RuntimeError`），不会走这条内容重试分支。现有实现记录空内容的终止原因，但有非空正文时不把终止原因传到 JSON 解析失败里。若历史样本里这类多，先把空响应、截断、解析错误拆开。[文章重试](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/workflows/personalized_generation.py#L82-L120) · [模型传输](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/integrations/models/remote_model_transport.py#L199-L261)
- **已经能按组件补救。** 题包有基于同一篇文章的确定性回退，审核也能指定重做文章、题目或语法标注，最多两轮修复。不需要再加一个笼统的“反思 Agent”。应先验证现有回退救回了什么、牺牲了什么。[题包回退](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/workflows/personalized_generation.py#L138-L276) · [审核路由](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/workflows/personalized_content_graph.py#L249-L316)

## 失败类型 → 值得验证的方案

| 看到的失败 | 优先尝试 | 如何判定有效 |
|---|---|---|
| 目标选对，取出的笔记却没提供对应构式；或混入相近用法 | 优先按 `construction_id` 精确检索；有证据再用本体关系挑一个正例。易混、反例放在讲解和练习，不塞进正文写作提示。没有已授权正例时，可退到同目标的内置规则，不伪造笔记引用，并单列为无笔记支架。 | 比较同一目标下的检索覆盖、首稿构式正确率和整包发布率；只数锚点不够。例如 “so that” 出现一次，也要核对它确实表达预定的目的关系。 |
| 正文误判、真的漏用或重复用语法 | 合入前先验收已测的空白归一化；真的缺失或重复时，用一句正例、指定正文位置、局部改写并复检。不直接在结尾拼接一句。如果正文变了，重建受影响的题目或定位。 | 重跑缺失、重复、大小写、空白、同样锚词不同含义等正反样本。真实缺失与重复仍应拒绝。 |
| JSON 空白、截断或字段不合规 | 采集 `finish_reason` 与字段路径；空白、截断和字段错分别处理。有严格 Schema 能力的实际模型先验证兼容性；其他模型保留本地校验和精简输出。文章的字段格式修复不应绕过目标校验。 | 用空内容、截断、有效 JSON 但错误字段三类响应分别回放。不要把换 provider 的收益误算为本体收益。PigFive 的 Ollama 路径已有 schema；DeepSeek 现用 JSON mode，不能假定严格匹配全部字段。[现有请求构造](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/integrations/models/remote_model_transport.py#L263-L315) · [DeepSeek JSON Output](https://api-docs.deepseek.com/zh-cn/guides/json_mode/) |
| 正文通过，题目证据定位错、答案不唯一或标注偏题 | 先固定正文和句段 ID，由系统解析引用，模型生成题义、选项与解释。只替换坏组件，继续用现有审核。把纯模板题来源单独标记，检查难度和题型是否退化。 | 答案能由原文推出、干扰项不同时正确、引文定位精确、标注确属同一目标，正确的其余组件不重做。位置合法不代表答案正确，仍要盲审。 |
| 暂时超时、限流，或余额/权限失败 | 暂时错误沿已有检查点继续，为传输重试、正文补救和审核改写设置总时间、调用次数上限；支持时尊重 `Retry-After`，按退避加抖动。余额、鉴权和撤权不盲重试；不得为了提高通过率绕过授权。 | 注入 429、暂时 5xx、慢响应、余额不足、来源撤权。看是否从正确节点恢复、重复调用是否下降、长尾是否改善，以及未经授权内容是否仍为零。[AWS Builders’ Library](https://d1.awsstatic.com/builderslibrary/pdfs/timeouts-retries-and-backoff-with-jitter.pdf) |

落实本体组前还有一道工程检查：把本次选到的具体笔记版本和授权记录进任务，恢复时复用同一份目标和证据并重验权限，不能因为异步执行就悄悄换证据。自动队列需增加“一条知识有两份来源，仅其中一份到期”的测试；现有去重与到期筛选的先后顺序从源码看有漏选可能，尚未复现。[候选查询](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/memory/factual_memory_retrieval.py#L55-L81)

## 实验和验收

1. **用 Mac 历史事件定基线。** 以第一个请求或自动入队为起点，每个材料 ID 只计一次。按手动/自动入口分别统计：限定时间内整包审核发布率、迟到发布、自动救回、手动救回、最终失败及仍待处理。先看首个已记录失败的阶段和类型，再看最终卡点。当前状态可能被手动重试覆盖；旧版本缺事件也要单列。15 分钟仅作诊断示例，并非承诺时限。发布代表服务端材料包就绪；另验实际训练入口，区分是否被已有会话占用。
2. **只测本体是否带来额外收益。** A：当前检索；B：冻结目标 ID 后精确检索；C：在 B 上加可信正例关系筛选。三组用相同的目标、学习者快照（含最近使用过的笔记）、知识版本、授权、模型、提示模板、上下文预算、质量门和重试额度；每组用新材料 ID，避免缓存和检索历史串组。首轮可用 30–60 个配对请求做摸底（不是显著性承诺），包含无相关笔记、近邻易混、不同难度。统计整体也统计有可靠正例的子集，不事后删掉查不到笔记的案例。记录 C 救回和弄坏的样本、差值和区间。B 与 C 接近便先选 B，不扩大本体。
3. **单独测非本体补丁。** 在同一基线上，每次只启用一项改动。历史 bad case 用于定位和回归；另外留一批未用于调参的正常与失败请求复测。合成故障用来测边界，不和代表性样本混算总体改善。盲抽文章和题，检查自然度、难度、答案、证据和隐私；记录发布耗时 P50/P95、每个可用包的模型调用与成本、回退类型。上线前看固定时限内可用率是否上升且质量不降，而不是看重试次数或检索命中率。
4. **用历史分布定优先级。** 每类记录「影响多少请求、有多少最后未成功、可修比例、修复代价」。例如历史若有 100 个请求，其中 18 个因目标未正确落地最终失败，而同类配对能救回 1/3，粗略对应约 6 个百分点潜在收益，尚需验证、也会受新增失败影响。这只是排优先级示例，不是 PigFive 数据。若主要失败来自题包或调用层，先改那一层。

外部研究仅支持设计取舍，不代替实测：[ICLR 2024 自纠实验](https://proceedings.iclr.cc/paper_files/paper/2024/hash/8b4add8b0aa8749d80a34ca5d941c355-Abstract-Conference.html)发现推理任务里没有外部反馈的自纠不可靠；对 PigFive 的启发是以明确的检查结果和证据位置指导局部修复，不是预言阅读生成涨幅。
