# 个性化阅读材料生成的 Durable Execution 面试笔记

学生想练英语让步从句。系统根据学习目标、能力画像和选定笔记生成文章，再让阅读题引用原文证据，让语法练习定位到具体句子。如果出题时进程退出，从头生成的文章可能改写那个关键句。即使两篇文章各自都通顺，上一版题目也可能失去依据。这个场景下，断点恢复既要保住已经生成的内容，也要让学生拿到一套彼此匹配的材料。[原文证据校验](../backend/src/pigfive/agent/workflows/personalized_package.py#L89)

与断点恢复相邻的四个面试切入点，涵盖错题放行、排队期间撤权、并发额度和训练证据。[AI 个性化阅读的工程取舍与面试追问](interview-ai-reading-engineering.md)

## 一分钟口述稿

> 我们做的是个性化英语阅读。一次生成要交付文章、阅读题和语法练习，题目里的证据必须能在这版原文中找到。为了让中途退出的任务能接着跑，我们用数据库租约让新的 worker 接手，用 LangGraph 检查点找回正文和待执行节点，再用调用账本判断已经算好的题包能不能直接拿来用。
>
> 我们在出题时做了两次进程中断实验。两次都从出题节点恢复，正文都只生成了一次。差别在于题包结果有没有提交到账本。提交后中断，接手进程直接复用了结果。提交前中断，接手进程多算了一次题包。两份测试材料最后各自只有一条审核通过记录。

**简历表述**　为个性化阅读材料实现基于 PostgreSQL 租约和 LangGraph 检查点的断点恢复，按组件及修订号复用模型产物，通过三类进程中断实验验证重复计算与发布行为。

## 从领取任务到发布材料

1. **谁来接手。** `POST /v1/training-materials/personalized` 在一个事务里创建材料并记录请求事件，返回 `202` 和 `material_id`。worker 在短事务中用 `FOR UPDATE SKIP LOCKED` 领取任务，每次领取都得到新的 `claimed_by`。模型生成在事务外执行。3 分钟的租约每 5 秒续期，停止续期的任务在租约过期后可被重新领取。[创建材料](../backend/src/pigfive/materials/training_material_routes.py#L344) · [领取任务](../backend/src/pigfive/materials/personalized_queue.py#L321) · [心跳续租](../backend/src/pigfive/materials/personalized_operations.py#L127)

2. **从哪里继续。** 正常路径依次生成正文、阅读题和语法标注，经过质量检查后发布。每次生成有独立的 `thread_id`。接手的 worker 从 PostgreSQL 读该线程的检查点。若快照中有状态和待执行节点，就调用 `graph.ainvoke(None, config)`。这样出题节点可以拿着上一次保存的正文重新进入。[生成图与节点顺序](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L338) · [项目恢复入口](../backend/src/pigfive/agent/workflows/personalized_graph.py#L118) · [LangGraph 检查点语义](https://docs.langchain.com/oss/python/langgraph/checkpointers)

3. **节点重进是否要调模型。** 正文和题包分别用「材料 ID、组件、修订号」派生调用键。首次调用先写 `pending`，输出通过校验后写入结果并标记 `completed`。重进时核对输入哈希，相同输入可以复用有效结果。阅读题与语法标注虽然是两个图节点，同一修订下共用一份 `assessment` 输出。[调用键与账本](../backend/src/pigfive/agent/workflows/personalized_generation.py#L508) · [两个节点如何共用题包](../backend/src/pigfive/agent/workflows/personalized_graph.py#L231)

4. **学生何时拿到成品。** 发布事务核对 `claimed_by`，一起写入正文、题目、语法标注、`ready` 状态和审核通过事件。如果同一图线程已发布，再次进入发布逻辑可以返回已有材料。学生侧依据材料表判断可用状态，图的最终检查点由 LangGraph 单独提交。[发布事务及重复进入的处理](../backend/src/pigfive/materials/personalized_review_persistence.py#L335)

## 三次进程中断实验

2026 年 11 月 26 日，通过项目的材料创建接口向临时 PostgreSQL 18 提交任务，使用 LangGraph 1.2.9 和确定性模型替身（`deterministic_fixture`）。正常基线里，正文和题包生成器各执行 1 次。每个故障位置单独跑一份新材料，在指定位置直接终止 worker 子进程，再以新进程检查或接手。实验在测试库中提前将任务租约和仍为 `pending` 的账本占用设为过期。表中次数来自本地生成器。

| 结束第一个 worker 的位置 | 接手时看到什么 | 额外生成正文 | 额外生成题包 |
| --- | --- | ---: | ---: |
| 题包已登记为 `completed`，出题节点尚未返回 | 图仍待执行 `question`。重进后命中已保存的题包，接着做语法标注和审核 | 0 次 | 0 次 |
| 题包已算完，尚未把结果提交到账本 | 图同样待执行 `question`，账本只有 `pending`。占用过期后重新生成题包 | 0 次 | 1 次 |
| 发布事务已提交，图尚未写完最终检查点 | 材料已是 `ready`，队列没有再次领取。图的下一节点仍是 `publish` | 0 次 | 0 次 |

三份材料最终各有 1 条 `semantic_review_approved` 事件。前两次还依次留下 `lease_recovered`、`generation_started` 和 `checkpoint_resume_started`，恢复节点均为 `question`。两次实验结束时，题包账本都显示 `completed`。按进程查看生成器入口的计数，才能从这组记录中看出第二种情况多算了一次。

复核时，第一处和第三处可以用图工厂的 `fault_injector`，分别在 `question` 和 `publish` 的 `after` 阶段退出。第二处要在题包调用 `_complete_material_model_invocation` 之前退出。复核同一份材料的任务行、图快照的 `next`、调用账本和审核事件，即可区分三个窗口。[出题故障点](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L153) · [题包落账位置](../backend/src/pigfive/agent/workflows/personalized_generation.py#L268) · [发布故障点](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L331)

## 面试官可能继续追问什么

**供应商已经生成并扣费，本地却只有 `pending`，能保证只付一次钱吗？**

这个窗口里，本地无法区分「请求尚未完成」和「供应商已完成，但本地没有保存结果」。项目允许占用过期后重试，因此可能重复计费。若供应商支持请求幂等键，可以在重发时传入同一个键。若支持按请求号取回结果，可以先查询再决定是否重发。当前调用账本覆盖正文和题包，远程语义审核另行调用。真实成本要结合各次供应商调用及用量记录核算。[过期占用的处理](../backend/src/pigfive/agent/workflows/personalized_generation.py#L550) · [远程语义审核入口](../backend/src/pigfive/agent/workflows/personalized_graph.py#L345)

**系统自动重试、审核要求返修、学生点击重新生成，各自复用什么？**

自动恢复沿用原图线程和修订号，尽量复用有效结果。审核发现内容问题时会递增修订号，按问题回到相应节点，最多返修两轮。例如仅语法标注需要修改，就从 `language` 继续，保留正文和阅读题，再做整包检查。学生对失败或被拒材料点击重试时，接口保留 `material_id`，新建图线程并清理这份材料原有的调用账本。[质量返修路由](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L268) · [学生重试入口](../backend/src/pigfive/materials/training_material_routes.py#L491)

**用户双击生成，或者提交超时后再点一次，也只会有一份吗？**

目前的发布保护作用于同一个材料任务。新建接口每次都会分配新的 `material_id`，所以重复提交可能创建两份材料。要让同一次提交可以安全重发，可以由客户端为该操作生成幂等键，服务端按「学习者、幂等键」建立唯一约束，并在相同输入重发时返回原材料。[新建请求分配材料 ID 的位置](../backend/src/pigfive/materials/training_material_routes.py#L350)

**如果再做一版，优先改哪里？**

优先处理第三个实验暴露的状态差异。学生已经可以训练，此时查询图快照却仍会看到 `publish` 待执行。可以增加对账任务，核对 `material_id`、`graph_thread_id` 和审核事件中的 `publish_key`。确认同一版材料已经发布后，让图复用原发布结果并走到结束。验收时在同一位置再次终止进程，要求恢复后图无待执行节点、审核通过事件仍为 1 条、正文和题包的额外生成次数均为 0。若学生已开始训练，还要保留其 `in_progress` 状态。[发布键的生成](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L318) · [已发布材料的判定](../backend/src/pigfive/materials/personalized_review_persistence.py#L361)
