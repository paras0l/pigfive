# 个性化阅读材料生成的 Durable Execution 面试笔记

学生想练英语让步从句。系统根据学习目标、能力画像和选定笔记生成文章，再让阅读题引用原文证据，让语法练习定位到具体句子。如果出题时进程退出，从头生成的文章可能改写那个关键句。即使两篇文章各自都通顺，上一版题目也可能失去依据。这个场景下，断点恢复既要保住已经生成的内容，也要让学生拿到一套彼此匹配的材料。[原文证据校验](../backend/src/pigfive/agent/workflows/personalized_package.py#L89)

与断点恢复相邻的四个面试切入点，涵盖错题放行、排队期间撤权、并发额度和训练证据。[AI 个性化阅读的工程取舍与面试追问](interview-ai-reading-engineering.md)

## 一分钟口述稿

> 我们做的是个性化英语阅读。一次生成要交付文章、阅读题和语法练习，题目里的证据必须能在这版原文中找到。为了让中途退出的任务能接着跑，我们用数据库租约让新的 worker 接手，用 LangGraph 检查点找回正文和待执行节点，再用调用账本判断已经算好的题包能不能直接拿来用。
>
> 我们在出题时做了两次进程中断实验。两次都从出题节点恢复，正文都只生成了一次。差别在于题包结果有没有提交到账本。提交后中断，接手进程直接复用了结果。提交前中断，接手进程多算了一次题包。两份测试材料最后各自只有一条审核通过记录。

**简历表述**　为个性化阅读材料实现基于 PostgreSQL 租约和 LangGraph 检查点的断点恢复，按组件及修订号复用模型产物，通过三类进程中断实验验证重复计算与发布行为。

## 从请求入队到发布材料

1. **谁来接手。** `POST /v1/training-materials/personalized` 在同一事务中保存选材记录、材料任务和入队事件，返回 HTTP 202 和 `material_id`。携带同一幂等键和相同输入的重发直接取得原任务。Worker 用 `FOR UPDATE SKIP LOCKED` 领取任务，每次领取都有新的 `claimed_by`。3 分钟租约每 5 秒续期，停止续期后可交给另一 Worker 继续。[创建与重放](../backend/src/pigfive/materials/training_material_routes.py#L556) · [领取任务](../backend/src/pigfive/materials/personalized_queue.py#L332) · [心跳续租](../backend/src/pigfive/materials/personalized_operations.py#L262)

2. **从哪里继续。** 正常路径依次生成正文、阅读题和语法标注，经过质量检查后发布。接手的 Worker 从 PostgreSQL 读同一图线程的检查点。有待执行节点时以 `graph.ainvoke(None, config, durability="sync")` 续跑。以出题节点为例，续跑可直接读取上次保存的正文。同步持久化确保进入发布节点前，包含待执行节点的检查点已经落库。[生成图与节点顺序](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L434) · [项目恢复入口](../backend/src/pigfive/agent/workflows/personalized_graph.py#L137) · [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence)

3. **节点重进是否要调模型。** 正文和题包分别用「材料 ID、组件、修订号」派生调用键。首次调用先写 `pending`，输出通过校验后写入结果并标记 `completed`。重进时核对输入哈希，相同输入可以复用有效结果。阅读题与语法标注虽然是两个图节点，同一修订下共用一份 `assessment` 输出。[调用键与账本](../backend/src/pigfive/agent/workflows/personalized_generation.py#L508) · [两个节点如何共用题包](../backend/src/pigfive/agent/workflows/personalized_graph.py#L231)

4. **学生何时拿到成品。** 发布事务核对 `claimed_by` 和来源，一次写入阅读包、`ready`、审核通过事件及待补齐标记。此时学生即可开始训练。最终图检查点由 LangGraph 单独提交，成功后清除标记。标记一直保留到期时，恢复任务独立领取，核对批准事件中的 `publish_key` 与该线程待发布内容的哈希，仅补写图终态。[发布事务](../backend/src/pigfive/materials/personalized_review_persistence.py#L289) · [检查点恢复](../backend/src/pigfive/materials/published_material_checkpoint.py)

## 三次进程中断实验

2026 年 11 月 26 日，通过项目的材料创建接口向临时 PostgreSQL 18 提交任务，使用 LangGraph 1.2.9 和确定性模型替身（`deterministic_fixture`）。正常基线里，正文和题包生成器各执行 1 次。每个故障位置单独跑一份新材料，在指定位置直接终止 worker 子进程，再以新进程检查或接手。实验在测试库中提前将任务租约和仍为 `pending` 的账本占用设为过期。表中次数来自本地生成器。

| 结束第一个 worker 的位置 | 接手时看到什么 | 额外生成正文 | 额外生成题包 |
| --- | --- | ---: | ---: |
| 题包已登记为 `completed`，出题节点尚未返回 | 图仍待执行 `question`。重进后命中已保存的题包，接着做语法标注和审核 | 0 次 | 0 次 |
| 题包已算完，尚未把结果提交到账本 | 图同样待执行 `question`，账本只有 `pending`。占用过期后重新生成题包 | 0 次 | 1 次 |
| 发布事务已提交，图尚未写完最终检查点 | 材料已是 `ready`，队列没有再次领取。图的下一节点仍是 `publish` | 0 次 | 0 次 |

三份材料最终各有 1 条 `semantic_review_approved` 事件。前两次还依次留下 `lease_recovered`、`generation_started` 和 `checkpoint_resume_started`，恢复节点均为 `question`。两次实验结束时，题包账本都显示 `completed`。按进程查看生成器入口的计数，才能从这组记录中看出第二种情况多算了一次。

复核时，第一处和第三处可以用图工厂的 `fault_injector`，分别在 `question` 和 `publish` 的 `after` 阶段退出。第二处要在题包调用 `_complete_material_model_invocation` 之前退出。复核同一份材料的任务行、图快照的 `next`、调用账本和审核事件，即可区分三个窗口。[出题故障点](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L153) · [题包落账位置](../backend/src/pigfive/agent/workflows/personalized_generation.py#L268) · [发布故障点](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L331)

## 2026 年 12 月 2 日复验

- **请求重放。** 同一学习者并发提交两次，目标的空白与类型顺序做了变化。两次均返回 HTTP 202，材料 ID 相同，只有一次召回和一条入队事件。同键换目标或参考类型返回 HTTP 409，另一学习者或该学习者用新键提交可创建新材料。[并发提交回归](../backend/tests/integration/test_personalized_material_recovery.py)
- **发布中断。** 在发布事务返回后立即结束 Worker 子进程，图仍待执行 `publish`。先通过真实接口开始训练，返回 HTTP 201，再让两个恢复任务竞争。一个任务把图补到 `completed`，待执行节点为空。材料仍在训练中，批准事件为一条，正文与题包的账本记录不变。另一个用例篡改发布键，只产生一条对账诊断。[中断与凭证不匹配回归](../backend/tests/integration/test_personalized_material_recovery.py)
- **旧数据升级。** 在隔离库回退到迁移 `0012`，构造只含发布键的旧批准事件，再应用 `0013`。旧材料被纳入恢复并经 Worker 补齐；带有其他图线程的批准事件未被纳入。[迁移与补标记条件](../backend/migrations/versions/0013_material_publish_checkpoint.py)

## 面试官可能继续追问什么

**供应商已经生成并扣费，本地却只有 `pending`，能保证只付一次钱吗？**

这个窗口里，本地无法区分「请求尚未完成」和「供应商已完成，但本地没有保存结果」。项目允许占用过期后重试，因此可能重复计费。若供应商支持请求幂等键，可以在重发时传入同一个键。若支持按请求号取回结果，可以先查询再决定是否重发。当前调用账本覆盖正文和题包，远程语义审核另行调用。真实成本要结合各次供应商调用及用量记录核算。[过期占用的处理](../backend/src/pigfive/agent/workflows/personalized_generation.py#L550) · [远程语义审核入口](../backend/src/pigfive/agent/workflows/personalized_graph.py#L345)

**系统自动重试、审核要求返修、学生点击重新生成，各自复用什么？**

自动恢复沿用原图线程和修订号，尽量复用有效结果。审核发现内容问题时会递增修订号，按问题回到相应节点，最多返修两轮。例如仅语法标注需要修改，就从 `language` 继续，保留正文和阅读题，再做整包检查。学生对失败或被拒材料点击重试时，接口保留 `material_id`，新建图线程并清理这份材料原有的调用账本。[质量返修路由](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L268) · [学生重试入口](../backend/src/pigfive/materials/training_material_routes.py#L491)

**用户双击生成，或者提交超时后再点一次，也只会有一份吗？**

学生端在同一次提交的响应未确认时保留原键，在同一浏览器标签页刷新后也可用同一键重发。服务端由学习者和键派生材料主键，用事务锁把同一键的查找、选材和入队串起来。原任务已入队时返回其当前状态。同键绑定其他输入会返回 HTTP 409，给旧客户端保留了无键提交入口。[浏览器保留请求键](../apps/web/src/features/materials/use-training-material-queue.ts#L168) · [材料主键与请求校验](../backend/src/pigfive/materials/training_material_routes.py#L556)

**材料发布了，图为什么还可能挂在发布节点？怎样恢复？**

材料和图的终态由两个事务提交，两个提交之间退出就会留下待执行的 `publish`。恢复任务先核对持久化的检查点和发布凭证，再把 `publish` 的终态输出写回图。临时连接异常会保留标记，过期后可重试。线程、版本或内容对不上时写入 `publish_checkpoint_reconciliation_failed`，供排查时定位具体材料。[发布键的生成](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L91) · [恢复条件与失败记录](../backend/src/pigfive/materials/published_material_checkpoint.py#L84)
