# PigFive 个性化阅读生成可靠性面试笔记

开场可以拿出一道阅读题。它准确引用了原文，整包审核也曾给出通过，但题目把原因误判成了让步。用这道题讲怎么发现错题，再用正文只改一句的对照讲失败后怎样恢复。两条路径最后都回到原有审核标准。[本轮实测记录](research/2026-11-28-personalized-reading/Mac本地历史实测与下一步.md#L48)

| 面试方向 | 可以展示的能力 | 现场证据 |
| --- | --- | --- |
| AI 应用、评测、Harness Engineering | 设计能拦截语义错判的发布门槛 | 同一道题带答案键审核曾放行，去掉答案键后盲审选出另一个答案 |
| 后端、工作流 | 根据失败范围重试，保护已经合格的产物 | 题目修复前后，正文、另外两题和语法标注逐项相同 |
| 实验与交付 | 固定模型和调用预算做对照，把验收到学生能开始训练 | 两组正文恢复对照，另有受控集成验证收到启动接口 HTTP 201 |

## 一分钟口述稿

> PigFive 会把学生授权的笔记生成英语阅读练习。有一道题引用了正确的原句，却把原因判成了让步，整包模型还给了通过。我给歧义题和刚修过的题加了一次盲审。它只看原文、题干和选项，独立指出原文支持哪些答案。系统发现和答案键不一致后，先锁定新的证据句，再重出这一题，保住正文和其他练习。这道合成反例在本地模型上首轮修复后通过。正文也用了同样的思路。能定位多出来的让步句时，只重写那一句。用同一个模型和一次调用做了两组对照，局部改写两份整包通过，整篇重写通过一份。真实请求的发布率还要用后续样本验证。

## 现场排障　2026 年 12 月 2 日

材料尾号 `d3d3343` 的首次生成和 03:59 手动重试各有三份候选题包。用数据库事件回放进度接口，得到「生成阅读题已完成」「语法标注已沿用」「质量复核未通过」「保存训练材料未执行」。六轮结构校验全部通过，六份整包语义报告均为 `revise`。语义门槛要求 `approve`、七项各至少 4/5，且无 `high` 或 `critical` 问题。[进度投影](../backend/src/pigfive/materials/generation_progress.py#L72) · [放行条件](../backend/src/pigfive/agent/agents/content_reviewer.py#L53)

| 本机拒绝时间（PST） | 三轮都存在的上游问题 | 实际返修 |
| --- | --- | --- |
| 首次 03:58:17，事件 `483` | 第 1 段写 1973 年取胜，第 2 段把紧接的次年写成第三冠，全文没有交代另一冠。复核三轮都将 `paragraphs[1].text` 标为高严重度，事实自洽得分均为 3/5。 | 两轮都回到题包，正文哈希相同。有一轮把有问题的胜场数直接写进第 2 题的证据。 |
| 手动重试 03:59:09，事件 `518` | 新正文把次年写成第二冠。`focus_points[2]` 承诺练习赛马词 `lengths`，逐词核对确认全文没有该词，三轮均为高严重度。 | 两轮都重建三道题，正文和语法标注的哈希各自保持一致。最终可答性 4/5，题型多样性 3/5，题包未发布。 |

### 根因

1. **混合问题被路由到题包。** 当时的 `_review_repair_scope` 看到 `question` 字段便优先返回 `question_bank`。题包返修读入固定正文，只能写回题目，上游缺陷一直留到最终复核。程序按返修范围把失败归为 `QUESTION_NOT_ANSWERABLE`，前端由此展示阅读题复核未通过。三道题的答案唯一性均获最终报告认可。用首次的原始报告在旧版复跑路由得到 `question_bank`，只保留同一条正文问题则得到 `article`。[题包返修入参和产物](../backend/src/pigfive/agent/workflows/personalized_generation.py#L233) · [学员文案映射](../backend/src/pigfive/materials/generation_failures.py#L110)
2. **画像、出题和复核对难度与题型的约束不一致。** 03:54 的能力评估给出 `foundation/developing` 与主旨、细节、词义、语法填空。这份约束直接传入旧版复核。旧出题 Schema 接受 `foundation/standard/advanced`，重建要求主旨、细节以及推断或证据推理。照复核要求逐字改成 `developing` 或词义题，Schema 就会拒绝。手动重试前两份题包实际是 `foundation/standard/advanced`，最后一轮三题都变成 `foundation`，难度匹配升到 4/5，审核依然指出缺少适合 `developing` 的认知操作。[评估约束](../backend/src/pigfive/progress/learner_level_service.py#L336)
3. **题型标签可以满足 Schema，题目本身仍可能退化。** 最终第 3 题问能从第二次获胜「推断」什么，标答是首次获胜并非侥幸。第 3 段已经直接说 `This second win showed that his first victory was not just luck.`，学生定位这句即可作答。复核要求推断题体现额外的推理步骤。三轮报告都在整包门槛被拦，调用审计中没有这一任务的盲审，符合整包通过后才盲审的顺序。[题型多样性返修](../backend/src/pigfive/agent/workflows/personalized_graph.py#L688) · [盲审前置条件](../backend/src/pigfive/agent/workflows/personalized_graph.py#L505)

首次运行还因 DeepSeek 正文请求的传输错误自动续跑两次，退避共约 92 秒，首次请求至拒绝约 178 秒。手动重试约 42 秒，`deepseek-flash` 的 7 次调用均返回，其中 2 次整套重出、3 次整包审核。这个对照说明为什么有时等得久，连接恢复后仍会因内容和返修路径失败。

### 部署后复发　07:26 重试

第二张截图同样对应 `d3d3343`。07:26:32 提交，约 0.85 秒后领取，07:27:20 拒绝，总耗时 48.5 秒。`deepseek-flash` 的七次调用均返回。三份题包沿用同一篇正文和语法活动，三次整包审核均要求返修，题型多样性始终为 3/5。

- 题目把「有人认为首胜只靠运气」和「第二场的观众为冲刺惊讶」连成因果。原文没有确认是同一批人，也没有说明首胜受质疑导致后来的惊讶。审核的建议题干继续问同一个因果，并建议拼接跨段引文。两次重出采纳了这些示例，推断仍缺前提。整包返修现在接收审核指出的缺陷，由模型重新从原文选考点。单题继续使用锁定证据。主旨看全文并选能体现主线的一处引文，其余题用同一段的一处连续引文包含作答前提。[返修信息](../backend/src/pigfive/agent/workflows/personalized_graph.py#L688) · [整包重出入口](../backend/src/pigfive/agent/workflows/personalized_generation.py#L276)
- 第三次题包的三道题都带着同一句第四条提示。模型只交三条时，兼容旧数据的转换会自动填这句，末轮的提示递进因此降到 3/5。新模型输出现在须实际提供四条非空且不同的提示。初稿缺字段走有字段反馈的重出路径，返修仍需接受结构校验。旧材料和旧检查点仍可读取。[提示校验](../backend/src/pigfive/agent/workflows/personalized_model_outputs.py#L39) · [结构错误反馈](../backend/src/pigfive/agent/workflows/personalized_generation.py#L421)

### 实机复测发现的问题

- 07:40 的重试中，复核代理收到的摘要缺少冻结的 `reading_question_guidance`。模型还把约 3,000 个可用输出词元中的 2,159 个用在返修推理，首份返修产物未通过结构校验。次轮的 3,000 个输出词元全部用于推理，接口没有返回题包。现在复核和出题使用相同的题型与难度信息，整包重出用完整题包的输出额度，结构失败把字段和错误码传给下一轮。评分按实际阅读操作区分多样性，提示可逐步引导学生查找原文。[复核摘要](../backend/src/pigfive/agent/agents/content_reviewer.py#L210) · [结构反馈](../backend/src/pigfive/agent/workflows/personalized_generation.py#L315)
- 07:43 的重试中，正文即时修复、题包结构重试与一次整包语义返修均已完成。下一次模型调用被用量门拦住时，同一材料 ID 的历史总量已经累计到 115,582，单轮上限为 120,000。手动重新生成从最近一次手动请求开始计算本轮预算，账号的用量账仍累计全部调用。自动恢复继续计入同一轮，预算耗尽立即结束本轮。[用量统计范围](../backend/src/pigfive/identity/learner_usage.py#L310) · [入队与续跑回归](../backend/tests/integration/test_personalized_material_recovery.py)
- 07:47 的重试完整跑完两轮返修。审核指出 `raw talent` 的引文缺少能把词义缩小到「天生且未经训练」的线索，同时仍因题包没有推断题而扣多样性。现在出题先选引文，语义复核逐题提交实际阅读操作和理由，程序计算题包多样性。三种不同操作可以达到 5 分，两种不同操作且重复操作使用不同证据可以达到 4 分。把摘答标成推断、所有题做同一种操作、或者在同一引文重复同一操作时降到 3 分。其余六项仍由语义复核判定，证据不足继续阻断发布。[逐题操作分类](../backend/src/pigfive/agent/agents/content_reviewer.py) · [生成字段顺序](../backend/src/pigfive/integrations/models/model_adapters.py)
- 07:51 的重试首轮因真实赛果的时间线问题返修正文。第二轮从题目实际操作识别出伪推断，最后一轮的多样性达到 5 分，复核仍拦下了与语法练习重复的连词题。整包重出原先只知道语法目标，现收到已保留语法活动的原句和题干，避免重复考查。首稿先确定语法活动，再依据引文出阅读题。正文生成遇到零散史实时，可用自洽的新语境练习表达，减少凭空补日期和名次的机会。[题包返修输入](../backend/src/pigfive/agent/workflows/personalized_generation.py#L276) · [原文和练习提示](../backend/src/pigfive/agent/skills/prompts/catalog.py)

### 原卡片发布验收　07:53

在同一张失败卡片上从学习者页面重试。07:53:19 受理，07:53:51 发布，耗时 32.3 秒。真实 `deepseek-flash` 的八次调用全部返回。首轮审核指出主旨题所引的开头句只有愿望，没有体现正文主线，系统只换这一题。第二轮只修改学习焦点，保留正文、题包和语法活动。第三次整包复核七项全部达标，单题盲审确认唯一答案，批准事件 `772` 提交后图进入 `completed`，批准事件总数为一条。

发布内容是三道阅读题和一道语法题。阅读题含两道引用不同段落的细节题和一道借助上下文理解词组的题，三道题的第四条提示各不相同。可答性、证据和提示递进均为 5/5，多样性和难度为 4/5。隔离 PostgreSQL 的 234 项后端回归全部通过，包含工作流预算边界、伪推断拦截、不同题型组合和发布恢复。单卡实测记录可验证这次故障已修复，跨题材发布率仍需扩大样本。

### 新旧知识点占比与冷启动

当前生成规则没有新旧知识点配额。普通生成最多召回六条摘录，零条也可以根据课程目录和学习目标生成。目标包冻结一个语法构式及相关阅读目标，正文要求自然用到该构式；学习焦点目前以自由文本保存，缺少逐点的历史熟悉度标记。[入队与选材](../backend/src/pigfive/materials/training_material_routes.py#L608) · [目标包](../backend/src/pigfive/agent/agents/grammar_curriculum.py#L493) · [正文输出](../backend/src/pigfive/agent/workflows/personalized_model_outputs.py#L22)

07:53 发布的跑步文章选中了六条摘录，归属三份笔记。只读核对了四条学习焦点及生成前的记录。`the very next year` 的用法在笔记中已有明确讲解，正文用新的跑步情境复现。`although` 让步关系由课程目录补入，重试前没有对应的站内语法证据。利用上下文猜词和整句精读这两项策略缺少可核实的熟悉度证据。两个可追溯的具体语言焦点按来源计为 **1 个笔记复用、1 个课程补入**。全部四条焦点中有两条仍待确认，无法计算学习者的完整新旧占比。发布记录的引用来源为空，所以复用关系来自这次人工核对。`source_context_count` 统计入队时的摘录条数。[摘录数口径](../backend/src/pigfive/materials/training_material_routes.py#L217) · [发布来源记录](../backend/src/pigfive/materials/personalized_review_persistence.py#L189)

冷启动优先调整目标规划中的复习点数量。按授权、与当前目标相关且去重后能在正文落地的知识点计数。没有可用复习点时，用课程目录提供一个可验证的主目标。只有一个时，在新语境中练这一点；更多时，根据本篇目标再选能自然共存的点。记录每个目标的来源和已有学习证据，保留熟悉度未知状态。正文和题目仍按原有质量规则验收。[课程选点依据](../backend/src/pigfive/agent/agents/grammar_curriculum_routing.py#L174)

## 从入队到发布的脆弱点

| 阶段 | 脆弱点与已有保障 |
| --- | --- |
| 提交与入队 | 旧版每次 POST 都分配新材料 ID，服务端已提交但回包超时时，重发可能再建一份。浏览器现在为一次提交保留幂等键，服务端在选材前按学习者和键去重。同键同目标与类型返回已有材料，同键改输入返回 HTTP 409。新任务的召回记录、任务行与 `generation_requested` 一起提交，选材历史另行保存。[普通入队与重放](../backend/src/pigfive/materials/training_material_routes.py#L556) |
| 领取与排队 | 领取用 `FOR UPDATE SKIP LOCKED`，只拿已到重试时间的任务，并写入本次独有的租约持有人。每个 Worker 的材料循环一次等一份做完，慢模型会增加后续材料的排队时间。配置启用时，DeepSeek 峰段会推迟自动复习任务。[领取条件](../backend/src/pigfive/materials/personalized_queue.py#L332) · [Worker 派发](../backend/src/pigfive/entrypoints/worker.py#L79) |
| 中断与恢复 | Worker 每 5 秒续签 3 分钟租约，租约过期后重新入队。捕获的可重试异常按 30、60 秒退避，第三次失败终止。进程反复被外部终止时，租约回收路径仍会重新排队。模型响应已落调用账本时可复用。响应回来但账本还没提交时，中断仍可能多做一次模型调用。[续租](../backend/src/pigfive/materials/personalized_operations.py#L262) · [中断实验](interview-personalized-reading-durable-execution.md#L25) |
| 目标与来源 | 过去每次领取都读最新能力画像。若上轮已落模型账本但未写完节点检查点，画像改变会让同一调用键的输入哈希不一致。现在普通请求随目标冻结生成画像，其他入队方式在首次建立目标时保存。已存在且没有快照的目标沿用原合同。来源依然按版本和授权重新检查，撤回时开新线程重建，避免继续使用旧草稿。[画像读取](../backend/src/pigfive/materials/personalized_operations.py#L32) · [授权变动](../backend/src/pigfive/materials/personalized_operations.py#L139) |
| 生成与复核 | 整包复核先修可修改的高严重度正文或焦点缺陷。正文哈希相同时复用已有的题包和标注，修完重新验整包。模型题包结构失败后，基于同一篇文章带着字段错误重出一次。两次都不合格就交给队列的有限重试，发布仍须通过原有语义门槛。[文章修复与复用](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L128) · [结构反馈与重出](../backend/src/pigfive/agent/workflows/personalized_generation.py#L337) |
| 发布与可训练 | 发布事务核验来源与租约，并同时提交成品、批准事件和图补齐标记。若 Worker 在图结束前退出，独立恢复任务依据材料 ID、图线程和发布键补上终态。学生可先开始训练，恢复过程只推进图检查点。[发布事务](../backend/src/pigfive/materials/personalized_review_persistence.py#L289) · [图状态补齐](../backend/src/pigfive/materials/published_material_checkpoint.py) |

### Rubric 与避免模板化

保留现有七项评分和发布门槛，补清楚容易混淆的 3 分与 4 分边界。首稿、返修和复核共用一份题型与难度配置。能力评估的 `developing` 映射为阅读题的 `standard`，词义题进入阅读题契约，语法填空由独立语法活动承担。出题根据正文证据和学生目标选择题型、题目顺序和认知操作，正文里的语法目标出现在语境自然的位置。[冻结目标](../backend/src/pigfive/agent/agents/grammar_curriculum.py#L457) · [出题与复核规则](../backend/src/pigfive/agent/skills/prompts/catalog.py#L92)

| 检查项 | 达到发布要求的证据 | 检出问题后 |
| --- | --- | --- |
| 正文与学习焦点 | 明确承诺教授的词或构式能在正文定位。题目依赖的人物、时间和数量在上下文自洽。 | 附带焦点缺词时修改焦点。冻结的目标词缺失或事实冲突时先修正文，再检查受影响的题和标注。 |
| 唯一答案 | 隐藏答案键后能从相应范围的原文独立找出唯一选项，且与标答一致。主旨使用全文，其他题使用足够作答的证据范围。 | 保留零个、一个或多个受支持选项的判断和依据，按题号修复。 |
| 题型与认知操作 | 推断题能指出原文前提以及学生必须完成的一步推理，主旨题能概括全文。标作推断但答案可直接从一句里读出时，该项最多 3 分。 | 复核指出重复的题位和认知操作，按题目计划重写受影响的题。 |
| 难度与覆盖 | 程序校验题型契约及允许难度，复核根据推理步骤、语言负荷和提示判断标注难度是否合适。 | 指出实际操作强度偏离目标的题和证据。只有正文能提供依据时才优先采用画像偏好的题型。 |

复核本案可用 `personalized_material_events` 的拒绝事件追溯图线程，逐轮查看检查点中的 `review_evidence`、`article` 和 `questions`，用调用账本核对重试的题型与难度。本机 11 月 28 日 00:00 至 12 月 2 日 04:00 共 9 份手动或自动生成材料，按材料去重，全部是同一 `although` 目标。1 份发布，5 份语义拒绝，3 份生成失败。该分布用于本机排查，其他构式和运行环境需要独立样本。[历史发布统计口径](research/2026-11-28-personalized-reading/发布成功率事件口径.md)

### 验证记录

- 隔离 PostgreSQL 中用两个 Worker 并发领取同一任务，只有一个取到租约。人为令租约过期后只重新入队一次，新持有人沿用原图线程，旧持有人写入被拒绝。任务发布后有一条批准事件，学习者启动训练返回 HTTP 201。[领取与过期恢复](../backend/src/pigfive/materials/personalized_queue.py#L47)
- 并发重发同一普通请求得到同一个材料 ID，选材执行一次，入队事件一条。浏览器重挂载后仍可携带原键重发，确认入队后再次主动生成会使用新键。发布事务提交后直接退出 Worker，学生先获 HTTP 201，再由两个恢复任务竞争补齐图终态。批准事件仍为一条，正文与题包账本未增加调用。[入队与发布回归](../backend/tests/integration/test_personalized_material_recovery.py) · [浏览器重放回归](../apps/web/src/features/materials/training-task-queue.test.tsx)
- 受控集成用例在正文模型响应落账本后中断节点，并模拟入队后能力档案变化。恢复沿用原档案，正文生成器总共只调用一次。另一条回归让模型同时改写正文和学习焦点，最终落地的只有焦点，原题和语法标注被复用。[恢复用例](../backend/tests/test_training_material_pipeline.py#L398) · [焦点返修用例](../backend/tests/test_personalized_repairs.py#L390)
- 两组受控题包覆盖词义加细节、推断加词义及主旨两种组合。另用本机 Ollama 的 Qwen 跑了两篇合成正文。一篇生成了推断、主旨和证据推理，题包通过结构校验，语法采用回退。另一篇仍有结构错误。后续试跑定位到干扰项缺少错误理由，重出时本地模型连接失败。模型输出 Schema 现已要求显式给出该字段。样本只覆盖结构生成，语义质量及发布率还需要真实请求评估。[题型组合回归](../backend/tests/test_personalized_repairs.py#L566)

后续对照用同一批不同题材、体裁和学习目标的正文，逐项标注「可直接摘答的伪推断」「真正的推断」和「两个选项都有证据」。从提交到入队、入队到领取、首轮生成到发布分别计时，记录 15 分钟内完整发布率、好题误退、坏题误放、返修调用数，以及跨文章的认知操作与题干重复率。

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

同一份审核报告同时指出可编辑正文的严重矛盾和题目证据问题时，当前路由优先修正文。档案 A2 的两轮历史返修均进入题库，用同一份审核报告跑当前路由会回到正文。[当前路由](../backend/src/pigfive/agent/workflows/personalized_graph.py#L775) · [档案回放脚本](research/2026-11-28-personalized-reading/replay_archived_a2_d.py)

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
