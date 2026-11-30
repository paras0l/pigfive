# 材料处理节点状态与迁移

进度抽屉展示当前图线程内各节点的执行结果。原来接口有九种节点状态，常见路径上主要看到「等待中」「进行中」「已完成」。返修期间曾把上一轮的「质量复核」显示为「已完成」。本轮正在校验返修后的材料时，复核应等本轮校验结果，再决定是否执行。 [进度投影](../backend/src/pigfive/materials/generation_progress.py) · [生成图](../backend/src/pigfive/agent/workflows/personalized_content_graph.py)

## 节点状态

| 状态 | 节点文案 | 判定依据 |
| --- | --- | --- |
| `waiting` | 等待开始 | 已满足前序条件，等待后台开始。队列节点在任务领取前使用此状态 |
| `blocked` | 等待前序 | **新增。** 当前轮次所需的前序结果或分支决定尚未就绪 |
| `running` | 进行中 | 与当前有效领取匹配的开始事件，且该节点还没有当前轮次的结束事件 |
| `revising` | 返修中 | **新增。** 返修路线上的正文、题包或语法标注节点正在执行，使用与 `running` 相同的领取检查 |
| `completed` | 已完成 | 当前轮次记录了节点结束，或材料已发布且该步骤是发布的必要条件 |
| `reused` | 已沿用 | **新增。** 当前轮次明确沿用此前的结果，例如仅返修题包时保留现有语法标注 |
| `review` | 等待复核 | 材料已在审核处挂起，等待审核决定 |
| `retrying` | 等待重试 | 当前任务状态记录了自动重试或重新排队，原因显示在对应节点 |
| `interrupted` | 执行中断 | 有开始记录，末次领取已失效或退出，尚未收到该次执行的结束记录 |
| `failed` | 失败 | 后台已提交终止失败，按记录归因到节点，缺少归因时显示在「处理材料」 |
| `rejected` | 未通过 | 已提交最终拒绝结论，复核节点显示原因 |
| `skipped` | 未执行 | 本轮明确绕过该节点，或任务已终止且该节点未开始 |
| `unknown` | 状态待确认 | **新增。** 当前步骤可能可执行，但现有记录无法确认执行进度或路线 |

「已完成」描述节点执行结束。材料可用以保存事务提交为准。只有 `running` 和 `revising` 显示当前节点与路线动效，动效开关仅影响播放。各状态都有文字标签，详情说明等待条件、重试原因或沿用的结果。

## 状态迁移

```mermaid
stateDiagram-v2
    state "等待开始" as waiting
    state "等待前序" as blocked
    state "进行中" as running
    state "返修中" as revising
    state "已完成" as completed
    state "已沿用" as reused
    state "等待复核" as review
    state "等待重试" as retrying
    state "执行中断" as interrupted
    state "失败" as failed
    state "未通过" as rejected
    state "未执行" as skipped
    state "状态待确认" as unknown

    [*] --> waiting : 前序已满足
    [*] --> blocked : 等待前序或分支
    [*] --> unknown : 证据不足
    unknown --> waiting : 确认前序已满足
    unknown --> blocked : 确认仍在等待前序
    blocked --> waiting : 前序满足
    blocked --> skipped : 分支绕过或任务终止
    waiting --> running : 有效领取开始执行
    waiting --> revising : 有效领取开始返修
    waiting --> completed : 已确认领取或发布
    waiting --> retrying : 执行前已安排重试
    waiting --> failed : 执行前提交终止失败
    waiting --> skipped : 分支绕过或任务终止
    running --> completed : 本轮节点结束
    running --> reused : 明确沿用已有结果
    running --> review : 持久化复核挂起
    running --> retrying : 提交自动重试安排
    running --> interrupted : 领取退出或过期
    running --> failed : 提交终止失败
    running --> rejected : 提交最终拒绝
    revising --> completed : 本轮返修结束
    revising --> reused : 本轮沿用原结果
    revising --> retrying : 提交自动重试安排
    revising --> interrupted : 领取退出或过期
    revising --> failed : 提交终止失败
    review --> running : 审核决定恢复执行
    retrying --> waiting : 重新领取后等待节点
    interrupted --> waiting : 从同线程重新接续
    failed --> waiting : 显式请求从检查点续跑
    completed --> blocked : 返修使旧结果失效
    completed --> waiting : 本节点是返修入口
    reused --> blocked : 后续返修需要重新产出
    reused --> waiting : 本节点是新的返修入口
    completed --> [*] : 本轮结果保留
    reused --> [*] : 本轮结果保留
    skipped --> [*] : 本轮绕过或终止
    interrupted --> [*] : 任务已终止
    failed --> [*] : 任务已终止
    rejected --> [*] : 材料被拒绝
```

图描述单节点的有证据迁移。`unknown` 是读取旧记录或遇到证据缺口时的展示状态，补齐证据后按当前快照直接定位。轮询可能一次看到跨过多个中间状态的结果。队列领取和事务内原子发布也可以直接呈现「已完成」。手动重新生成与来源授权变化可以开启新图线程，节点按新线程的记录重新投影。同线程从检查点续跑会保留有效产出，重新执行的节点收到新的开始事件后更新状态。 [领取与恢复](../backend/src/pigfive/materials/personalized_queue.py) · [人工续跑](../backend/src/pigfive/materials/personalized_review_lifecycle.py) · [手动重新生成](../backend/src/pigfive/materials/training_material_routes.py)

```mermaid
flowchart TD
    Q[校验材料] -->|本轮通过| P[保存训练材料]
    Q -->|需要复核| R[质量复核]
    R -->|同意发布| P
    R -->|最终拒绝| X[结束 未通过]
    R -->|正文返修| A[生成或整理正文]
    R -->|题包返修| B[生成阅读题]
    R -->|语法返修| L[准备语法标注]
    A --> B --> L --> Q
```

| 返修入口 | 保留的产出 | 重新等待或执行的节点 |
| --- | --- | --- |
| 正文 | 学习目标 | 正文、题包、语法、校验、复核、保存 |
| 题包 | 学习目标、正文。已有语法标注可由本轮显式沿用 | 题包、语法、校验、复核、保存 |
| 语法 | 学习目标、正文、题包 | 语法、校验、复核、保存 |

同一份复核意见同时要求修题和修语法时，题包成功返修后重做语法标注，校验读取本轮两项产出。

每轮校验都会决定后续路线。再次校验期间，历史上出现过的复核节点显示「等待前序」。若本轮直接进入保存，已展示的复核节点标记「未执行」，详情说明本轮校验已通过。一直未进入复核分支的任务可以省略该节点。若题包无法定向返修而复用旧校验报告，报告只供复核处理，最终放行以本轮路线及发布事务为准。

### 按事件投影

1. 在一个数据库快照中读取任务、有效领取与本图线程的步骤事件，按 `event_id` 顺序应用。`started` 只有在领取标识匹配且租约未过期时才显示为执行中。当前失败、拒绝或重试安排优先于相关节点的步骤事件。 [事件写入](../backend/src/pigfive/materials/personalized_operations.py) · [当前问题筛选](../backend/src/pigfive/materials/generation_failures.py)
2. 在现有 `generation_step` 的校验、复核结束记录中写入可选的 `next_step`。复核结束若指向返修入口，下游旧结果立即失去展示资格。复核检查点重新开始时先撤回尚未开始的返修路线，再用新的决定更新。内容节点从更早检查点重进时，撤下之后的旧步骤结果。旧事件缺少 `next_step` 时，通过复核后重新出现的内容节点或校验节点推断回退。路线未明确时使用「状态待确认」。
3. 节点完成和发布使用各自的证据。`ready`、`in_progress` 和 `completed` 都表示保存已提交，即使保存结束事件在释放领取后缺失，保存节点也显示「已完成」。外部复核恢复时任务行可能暂时仍是 `awaiting_review`，当前有效开始事件和新返修路线决定哪些节点在运行或等待。 [复核候选与发布事务](../backend/src/pigfive/materials/personalized_review_persistence.py)
4. 历史任务若只有总体状态，使用「处理材料」表达总体进度，节点明细缺失时按证据显示待确认。`updated_at` 取对应步骤或结果事件的时间。缺少时间证据时可以省略时间。

## 完备性检查

| 场景 | 应观察到的结果 |
| --- | --- |
| 新建、排队、领取 | 队列待开始，内容等前序。领取后队列完成，第一个有效开始事件点亮对应节点 |
| 直接校验通过 | 当前校验完成，保存可开始。此前出现过的复核显示本轮未执行 |
| 复核挂起、恢复、批准 | 复核等待，恢复后按实际事件执行，批准后进入保存 |
| 正文、题包、语法返修 | 三条路线都回到校验。每条路线将旧的受影响结果撤下，保留范围内的上游结果 |
| 同轮返修题包与语法 | 语法节点执行返修。本轮两项产出一同进入校验，发布读取对应产出 |
| 题包沿用语法、校验沿用旧报告 | 只给有沿用事件的节点显示「已沿用」，旧报告沿用后可继续处理复核 |
| 同线程从检查点重新执行 | 重进复核会撤回未开始的返修路线。重进内容节点会撤下后续旧结果，等待本次执行结果 |
| 自动退避、过期重新排队、人工续跑 | 当前重试原因可见，过期领取熄灭。同线程保留已有结果，重进后按新领取显示 |
| 重试耗尽、失败步骤未知、最终拒绝 | 分别显示失败归因、总体失败或未通过。已开始的无结束节点显示中断，未开始的下游显示未执行 |
| 用户重新生成、来源变更 | 新线程与旧失败、旧完成事件隔离。来源变更重新排队时说明原因 |
| 发布提交后缺少结束事件 | 保存仍显示已完成。进入训练中、完成训练后维持相同的生成结果 |
| 导入材料、旧运行时、无节点事件 | 导入沿用相同迁移并显示「整理导入原文」。旧运行时按总体状态展示，缺少足够证据时显示待确认 |
| 轮询中断、同秒事件、旧领取 | 刷新失败显示独立反馈并保留最近快照。同秒按事件序号排序，失效领取无法点亮节点 |

材料行的九种状态都可落入上述场景。`requested` 覆盖初次排队与续跑，`generating`、`validating` 覆盖执行和返修，`awaiting_review` 覆盖外部挂起及领取恢复，`ready`、`in_progress`、`completed` 覆盖已发布，`generation_failed` 与 `rejected` 覆盖两类终止。恢复来自同线程检查点或新线程重启两种路径。任务侧动作以实际后台接口为准。

事件扩展使用现有 JSON 字段，无需回填。发布时先上线能识别新旧状态的前端，再开启服务端的新状态投影。
