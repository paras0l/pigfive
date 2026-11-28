# PigFive 个性化阅读生成可靠性面试笔记

开场可以拿出一道阅读题。它准确引用了原文，整包审核也曾给出通过，但题目把原因误判成了让步。用这道题讲怎么发现错题，再用正文只改一句的对照讲失败后怎样恢复。两条路径最后都回到原有审核标准。[本轮实测记录](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L48)

| 面试方向 | 可以展示的能力 | 现场证据 |
| --- | --- | --- |
| AI 应用、评测、Harness Engineering | 设计能拦截语义错判的发布门槛 | 同一道题带答案键审核曾放行，去掉答案键后盲审选出另一个答案 |
| 后端、工作流 | 根据失败范围重试，保护已经合格的产物 | 题目修复前后，正文、另外两题和语法标注逐项相同 |
| 实验与交付 | 固定模型和调用预算做对照，把验收到学生能开始训练 | 两组正文恢复对照，另有受控集成验证收到启动接口 HTTP 201 |

## 一分钟口述稿

> PigFive 会把学生授权的笔记生成英语阅读练习。有一道题引用了正确的原句，却把原因判成了让步，整包模型还给了通过。我给歧义题和刚修过的题加了一次盲审。它只看原文、题干和选项，独立指出原文支持哪些答案。系统发现和答案键不一致后，先锁定新的证据句，再重出这一题，保住正文和其他练习。这道合成反例在本地模型上首轮修复后通过。正文也用了同样的思路。能定位多出来的让步句时，只重写那一句。用同一个模型和一次调用做了两组对照，局部改写两份整包通过，整篇重写通过一份。真实请求的发布率还要用后续样本验证。

## 案例一　原文引得对，答案仍然会错

**先让对方看原句。** `The editor circled the word "although" because it had been misspelled.` 引号里的 `although` 是被圈起来的单词，`because` 引出编辑圈它的原因。程序能确认引文确实在指定段落、答案编号指向有效选项。在本地模型回放里，可见答案键的整包审核曾放行标作 B「让步」的错题，去掉答案键的盲审选出了 A「原因」。这个观察可以说明两次审核得出了不同结论，错判机制仍需进一步实验。[原文定位代码](../backend/src/pigfive/agent/workflows/personalized_package.py#L89) · [题包回放](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L50)

1. **先检查整包。** 程序校验结构和引文位置。整包语义审核必须返回 `approve`，七项评分每项至少 4/5，且没有 `high` 或 `critical` 问题。[结构校验](../backend/src/pigfive/agent/workflows/personalized_package.py#L253) · [语义放行条件](../backend/src/pigfive/agent/agents/content_reviewer.py#L47)
2. **通过后再抽出高风险题盲审。** 引文含多个连接词或同时含连接词和引号的题，给审核模型看引文所在段落。本轮修过的题则给它看锁定的证据句。两种输入都省去答案键、提示和解析。模型可以判定零个、一个或多个选项有证据。只有恰好支持已标的那个选项才放行，否则返回具体题号和字段，例如 `question_bank[1].correct_answer`。[盲审逻辑](../backend/src/pigfive/agent/workflows/personalized_graph.py#L475)
3. **服务端先选证据，再让模型出题。** 这次锁定 `Volunteers collected the corrected pages on Tuesday.`，新题问志愿者周二做了什么。模型写题干和选项，服务端回填证据及段落位置，只合并待修的题。盲审独立选出唯一答案 C「收集订正后的页面」，整包通过。首版修复提示还生成过一道选项都得不到证据支持的题，盲审返回零个可支持选项，由此把出题输入收窄到证据原句和去重所需的题目摘要。语义返修两轮后仍未达到门槛，任务就拒绝发布。[单题修复计划](../backend/src/pigfive/agent/workflows/personalized_question_repair.py#L45) · [修复调用](../backend/src/pigfive/agent/workflows/personalized_generation.py#L195) · [重试决策](../backend/src/pigfive/agent/workflows/personalized_graph.py#L586) · [对照记录](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L50)

## 案例二　正文重复后，怎样缩小重试范围

首稿因目标锚点不唯一被拒时，如果两处 `although` 都能明确定位到句首让步结构，优先保留第二段的目标句。服务端记录另一句的字符范围，一次即时重试改写那个范围，改完重新校验整篇，再据此出题。落在引号里或无法明确定位的重复继续走整篇重试。这一次即时修正文和上面的两轮语义返修属于两个阶段。[重复定位与替换](../backend/src/pigfive/agent/workflows/personalized_article_repair.py#L26) · [正文重试入口](../backend/src/pigfive/agent/workflows/personalized_generation.py#L120)

| 合成首稿 | 整篇重写 | 局部改写 |
| --- | --- | --- |
| 图书馆延时开放 | 17.8 秒，正文仍重复 | 2.7 秒，整包通过 |
| 社区修理工作坊 | 30.6 秒，整包通过 | 1.9 秒，整包通过 |

每行从同一篇已失败的首稿出发，同用本机 Ollama 的 `qwen3.5:4b-q4_K_M`，每种方案一次修复调用。秒数覆盖本地排队、修复调用和正文校验，整包结果在后续单独判定。局部改写通过的两份包都使用了确定性语法标注回退。这两组观察支持继续验证局部恢复，首稿通过率、真实发布率和线上延迟仍待测量。[正文对照记录](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L60)

## Plan-and-Execute、ReAct 与 PigFive 的工作流

案例一的原文明确表达了原因，错在题目把它标成了让步。再设想一篇短文，第一段说活动周五开幕，第三段却说同一场活动周六开幕。问「活动哪天开幕」，两个选项在正文里各有一句支持。两种情况都可能从题目报错，后者的修复要从核实日期和纠正正文开始。[错题实测](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L50)

| 编排方式 | 谁决定下一步 | 原文清楚，题目答错 | 正文自相矛盾 |
| --- | --- | --- | --- |
| Plan-and-Execute | 规划器先给出多步计划，执行器按计划完成。执行结果可以触发对剩余步骤的调整。 | 可把重出错题和复验写进剩余计划，复用已通过的正文。 | 可把核实日期、修正文排在前面，再复核依赖正文的练习。[LangChain 架构说明](https://www.langchain.com/blog/planning-agents) |
| ReAct | 模型交替推理、行动和观察，每次看到结果后决定下一步。 | 可根据盲审返回的题号调用单题修复，再根据修复结果决定怎样复验。 | 可先查笔记里的日期，看到结果后再决定怎样改正文、验题。[ReAct 原论文](https://arxiv.org/abs/2210.03629) |
| PigFive 现有工作流 | 先确定教学目标。代码定义生成到发布的路径，模型在节点内生成内容和报告问题，返修入口由代码选定。 | 盲审指出 `question_bank[1].correct_answer` 后，规则回到题库节点。服务端锁定证据，只替换第二题，再验整包。 | 审核单独报出严重正文矛盾时，规则回到正文节点，随后再走题库和语法标注。[教学目标](../backend/src/pigfive/agent/workflows/personalized_graph.py#L99) · [生成与返修路径](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L366) |

同一份审核报告同时指出正文矛盾和题目证据问题时，当前路由仍优先修题。合成用例已复现了这个优先级。针对「正文矛盾导致一道题有两个答案」可以补一条回归，要求先解决上游冲突，再复核受影响的题目和标注。[当前路由](../backend/src/pigfive/agent/workflows/personalized_graph.py#L637) · [合成路由复跑](research/2026-11-28-personalized-reading/题包回退轮次与混合审核补充.md#L11)

### 局部修复靠什么

Plan-and-Execute 可以提前写清各步骤的输入和产物，失败后更容易判断哪些步骤需要重跑。ReAct 也能用同样的产物状态和修复规则缩小重试范围。

1. **能单独替换的产物。** 正文、题目和语法标注分别存入工作流状态。服务端按题号合并新题，并核对模型提交的题号是否属于允许的范围。[工作流状态](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L65) · [题目合并](../backend/src/pigfive/agent/workflows/personalized_question_repair.py#L124)
2. **能定位的错误。** 盲审返回具体题号和字段，系统才知道从哪里动手。要判断错题是否由正文引起，还要看审核是否给出了互相矛盾的原文证据。[盲审反馈](../backend/src/pigfive/agent/workflows/personalized_graph.py#L475)
3. **明确的上下游依赖。** 引文和语法标注都绑定正文版本、段落和字符范围。正文一变，要复核下游引用的内容和位置，重做已经失效的部分。[题目引文](../backend/src/pigfive/agent/workflows/personalized_package.py#L141) · [语法标注位置](../backend/src/pigfive/agent/workflows/personalized_package.py#L189)
4. **修完重新验收。** 替换一道题后，仍要检查它在整套练习中是否合格，并用锁定的证据盲审答案是否唯一。返修预算耗尽仍未通过，就拒绝发布。[盲审与复验](../backend/src/pigfive/agent/workflows/personalized_graph.py#L445) · [返修上限](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L295)

如果要引入规划器，可以先让它决定这份材料的文章提纲、目标句所在段落和题型组合，交给现有工作流生成和验收。等学习请求真的需要不同的执行步骤时，再让规划结果决定走哪些节点。

## 面试追问

**怎么知道该优先修这两处？** 历史上 7 个本地手动请求都生成同一个 `although` 教学目标。1 个在 15 分钟内发布完整包，最终有 3 个发布。7 个首稿都撞到了字面锚点重复检查，3 个任务在两轮题包修复后仍被审核拒绝，所以分别看正文恢复和题包验收。三个最终通过的任务初始轮也用过题包回退。要判断某次拒绝的根因，还需要原稿和审核意见。词形计数同样无法确认当时每篇都写了两个让步从句。[历史基线与统计口径](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L5) · [题包回退轮次](research/2026-11-28-personalized-reading/题包回退轮次与混合审核补充.md#L3)

**盲审也用模型，怎样证明多一次调用值得？** 这里的独立性来自分开调用和隐藏答案键。同一个模型可以承担两次审核，仍可能犯同一种错。下一步让教师独立标注一组正常题和反例，例如真实引用搭配错误答案、零个选项可支持、多个选项都可支持，并按文章划分调试集和留出集。对同一批题比较加盲审前后的错题放行率、好题误退率、每百套附加调用量和端到端耗时。再按每份材料统计 15 分钟内整包发布率，余额失败单列。[盲审输入与放行判断](../backend/src/pigfive/agent/workflows/personalized_graph.py#L475) · [历史样本口径](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L5)

## 三分钟演示

从仓库根目录运行，使用项目现有的 `.venv`，两条命令都可离线执行。

```sh
PYTHONPATH=backend/src .venv/bin/python docs/research/2026-11-28-personalized-reading/replay_known_risks.py
PYTHONPATH=backend/src .venv/bin/pytest -q backend/tests/test_personalized_repairs.py
```

1. 展示脚本的前两行。第一行显示重复被拦截，替换一个原文区间后保留的目标句通过检查。第二行显示两轮单题修复都拦截了用带引号的关键词硬出关系题的结果。[离线复现脚本](research/2026-11-28-personalized-reading/replay_known_risks.py)
2. 打开单题测试，看另外两题逐项相同的断言。再打开正文测试，对比「改写有效」与「改完仍重复」两种结果。脚本和测试都用合成输入，改写文本由示例或测试桩提供。[单题修复断言](../backend/tests/test_personalized_repairs.py#L66) · [整篇复验断言](../backend/tests/test_personalized_repairs.py#L251)
3. 展示实测记录里的真实模型盲审与两组对照。独立 PostgreSQL 测试库中的集成用例用固定模型响应验证了发布、可开始训练及未修部分逐项相同，同一测试库里还单独验证了启动请求返回 HTTP 201 并进入对应的阅读训练。整轮后端回归 111 项通过。[集成测试断言](../backend/tests/test_training_material_pipeline.py#L364) · [学习端启动入口](../backend/src/pigfive/reading/run_routes.py#L195) · [实测记录](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L48)

## 简历写法

> 为 PigFive 个性化英语阅读设计证据驱动的单题返修和去答案键盲审，实现重复语法锚点的句级重试。用合成错题验证拦截与修复，通过隔离数据库验证材料发布并进入学生阅读训练。
