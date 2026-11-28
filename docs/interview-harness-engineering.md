# PigFive 的 Harness Engineering 面试笔记

PigFive 根据学生授权的笔记生成英语阅读材料，再对学生的译文和句子标记提供反馈。最适合面试开场的是一道**引文正确、答案却错了的阅读题**。现场只改两个选项的文字，就能讲清楚程序能验收什么、哪里需要语义审核，以及一次失败究竟该重做多少工作。

OpenAI 在讨论 Harness Engineering 时，把工程师的工作落到开发环境、可执行约束和反馈循环上。PigFive 有两处可以直接展示这种思路。修改仓库的人或编码 Agent 可以用检查器和浏览器测试发现回归。产品里的教学 Agent 则有单独设计的输入范围、工具权限、验收条件和恢复路径。前者可以从一条失败的命令讲起，后者可以从学生看到的一道题讲起。[OpenAI 原文](https://openai.com/index/harness-engineering/)

| 面试官关注什么 | 建议先展示 | 能用证据回答的问题 |
| --- | --- | --- |
| AI 应用与评测 | [阅读题的两种错误](#题目的证据如何验收)、[精读的局部重试](#精读如何把一次失败变成有针对性的下一步) | 为什么 JSON 合法仍会教错学生？失败后下一次调用多知道了什么？ |
| 后端与平台 | [生成途中撤权与 worker 中断](#生成中断和笔记撤权分别从哪里继续)、并发额度 | 什么时候能复用旧结果？哪一次外部调用可能重复付费？ |
| AI 辅助研发 | [主题检查器、浏览器故障用例与笔记评测集](#给修改仓库的-agent-哪些反馈) | 接手项目的 Agent 怎样自己发现错误？修复后怎样判断有没有引入新问题？ |

## 一分钟口述稿

> 我们做个性化英语阅读，模型要根据文章出题，还要指出哪句原文支持答案。我们用同一道题做了个对照。把正确项和干扰项交换文字，保留答案编号和引文，程序检查仍然通过。再把引文换成文章里没有的一句，程序立即定位到第一道题。在这条链路里，程序负责核对原句、位置和答案编号，独立的语义审核负责判断证据能否推出答案。审核退回时带上问题字段，流程最多返修两轮。只坏了题库，就保住已经合格的语法解析。至于审核模型能拦住多少错题，我们会用人工标注的留出题集单独测。

## 题目的证据如何验收

本次用同一篇社区花园短文、同一份题包做了三次检查。第一题问首段的作用，正确项 B 原本说它引出后文的情境，干扰项把它说成全文的最终结论。

| 只改变这一处 | 实际观察 | 系统据此能判断什么 |
| --- | --- | --- |
| 保留原题 | 确定性结构检查返回 `pass` | 这份题包满足当前结构约束 |
| 交换 B 与干扰项的文字，保留原答案编号和引文 | 同一检查仍返回 `pass` | 原文中确有引文，B 也是有效选项。文字与答案的对应关系仍需审核 |
| 把第一题引文换成虚构的灯塔句子 | 产生 `question_evidence_not_in_article:1`。修复只替换 `question_bank`，原语法解析逐项相同 | 可以从失败定位到题库，沿用同一篇正文完成修复 |

<details>
<summary>在仓库根目录复现社区花园对照（本地 Python，无需数据库和模型服务）</summary>

三行结果依次显示原题和错配题都通过且替换清单为空，虚构引文则给出首个错误和被替换的组件。每次同时检查语法解析与基线逐项相同。

```sh
uv run --locked python - <<'PY'
from pigfive.agent.agents.grammar_curriculum import build_objective_bundle, imported_article_target_plan
from pigfive.agent.workflows import personalized_package as package
from pigfive.agent.workflows.personalized_assessment_fallback import deterministic_assessment
from pigfive.agent.workflows.personalized_generation import _validated_component_fallback

paragraphs = [
    "The town started a shared garden on an empty piece of public land.",
    "Although the soil was poor, volunteers improved it over several seasons.",
    "The garden now gives neighbors a reason to spend time outdoors together.",
]
material_id = "harness_garden"
plan, *_ = imported_article_target_plan(paragraphs)
objective = build_objective_bundle(
    material_id=material_id, learner_id="harness_demo", source_asset_ids=[material_id + "_article"],
    goal="Determine the main purpose and meaning", adaptation_profile={}, plan=plan,
)
article = package.build_imported_article(
    material_id=material_id, objective=objective, title="The Shared Garden",
    paragraphs=paragraphs, focus_points=[],
)
inputs = dict(material_id=material_id, article=article, objective=objective)
baseline = deterministic_assessment(article=article, objective=objective)

def inspect(label, draft):
    output, error, replaced = _validated_component_fallback(
        **inputs, candidate=draft, repair_scope=None, repair_attempt=0, repair_issue_code=None,
    )
    structure, _ = package.structural_quality_reports({
        "article": article, "objective_bundle": objective,
        "questions": package.build_question_artifacts(**inputs, assessment=output),
        "grammar_annotations": package.build_grammar_artifacts(**inputs, assessment=output),
    })
    assert output.grammar_annotations == baseline.grammar_annotations
    reason = (error.__cause__ or error) if error else "无"
    print(label, "最终结构", structure.result.value, "首个错误", reason, "替换", list(replaced))

inspect("原题", baseline.model_dump(mode="json"))
swapped = baseline.model_dump(mode="json")
question = swapped["questions"][0]
answer = next(o for o in question["options"] if o["option_id"] == question["answer_option_id"])
distractor = next(o for o in question["options"] if o["option_id"] != question["answer_option_id"])
answer["text"], distractor["text"] = distractor["text"], answer["text"]
inspect("答案错配", swapped)

missing_quote = baseline.model_dump(mode="json")
missing_quote["questions"][0]["evidence_quote"] = "An invented quotation about a lighthouse."
inspect("虚构引文", missing_quote)
PY
```

</details>

生成器交付的引文要定位到指定段落，题目保存原文版本及字符区间。整包还要通过学习目标与语法目标的一致性检查。配置远程审核时，审核器一起读取正文、选项、答案键和证据。放行条件是结论为 `approve`、七项分数**每项**至少 4/5，且没有 high 或 critical 问题。审核返回的问题字段和修改意见随返修传到相应节点，达到两轮上限后仍未通过就拒绝发布。替换无效组件与按审核意见返修是两条不同的代码路径。[原文定位](../backend/src/pigfive/agent/workflows/personalized_package.py#L89) · [整包检查](../backend/src/pigfive/agent/workflows/personalized_package.py#L253) · [组件替换](../backend/src/pigfive/agent/workflows/personalized_generation.py#L314) · [语义阈值](../backend/src/pigfive/agent/agents/content_reviewer.py#L46) · [返修决策](../backend/src/pigfive/agent/workflows/personalized_graph.py#L513) · [次数与去向](../backend/src/pigfive/agent/workflows/personalized_content_graph.py#L252)

**面试官问「审核器自己也会错，怎么衡量？」** 可以把同一篇文章的合格题与改坏的题配对，由教师先独立标注，按文章划分调试集和留出集。分别报告坏题放行数／坏题总数、好题被退数／好题总数，再报告每百套题的审核与返修用量。本次对照测到的是结构检查的边界。确定性测试适配器给语义审核环节提供通过结果，真实审核模型的错判率要由上述评测取得。[测试审核分支](../backend/src/pigfive/agent/workflows/personalized_graph.py#L295) · [既有内容实验](interview-ai-reading-engineering.md)

要继续讲盲审和单题修复，可以换成引号里的 `although` 错题。另一份笔记记录了真实模型如何拦下这道题、怎样保留其余产物，以及句级重试的两组对照。[个性化阅读生成可靠性面试笔记](interview-personalized-reading-reliability.md)

## 谁决定模型能看什么、能做什么

**先选教学方法，再装入本次需要的指令。** 各 Skill 用 `skill.json` 声明版本、适用阶段、工具、前置条件、成功标准和何时减少提示。目录可供检索，完整指令在选中后解析并缓存。本次新建注册表能列出 9 个 Skill，此时已加载详情数为 0。选中「成分与边界优先」后，详情数变为 1，版本为 `1.0.0`，允许的工具只有 `reading.analyze_selection.v1`。学习端按任务、学生已有标记和提示记录等构造调用上下文，并把所选 Skill 的 ID 和版本纳入调用键。切换版本后会得到不同的键。[目录与按需加载](../backend/src/pigfive/agent/skills/catalog.py#L137) · [成分分析 Skill](../backend/src/pigfive/agent/skills/resources/reading-sentence-analysis-component-mapping/skill.json) · [调用键](../backend/src/pigfive/reading/route_support.py#L66)

**工具清单由执行器强制检查。** 工具执行前会核对启用策略、当前 Skill 的工具清单、调用者、工具要求的权限和版本字段，再验证输入结构。具体工具还能要求调用记账和审计。学习端的选区分析显式接入数据库策略。控制舱操作要提交预期策略版本。测试模拟两名操作者同时从版本 0 禁用同一工具，得到一个 HTTP 200、一个 409，库内只有一条禁用审计。第二位操作者再次修改时需要带上新的策略版本。[工具执行顺序](../backend/src/pigfive/agent/tools/executor.py#L43) · [学习端调用入口](../backend/src/pigfive/reading/annotation_routes.py#L648) · [策略与审计事务](../backend/src/pigfive/control/agent.py#L170) · [并发断言](../backend/tests/integration/test_cockpit_agent.py#L60)

有一个容易混淆的细节。普通结构化模型调用支持注入当前 Skill，精读的专用子模块显式关闭通用 Skill 指令，分别构造自己的输入。生成参考译文时只给选区与原段落，诊断时才并列提供选区、独立参考译文和学生译文。这样可以单独测试学生的错误译文是否影响了参考答案。最后的教学计划由代码根据已验证的证据选择 Skill，可以说明触发原因和要展示的组件。[子模块输入](../backend/src/pigfive/integrations/models/model_prompting.py#L118) · [子模块调用配置](../backend/src/pigfive/integrations/models/model_adapters.py#L578) · [教学决策](../backend/src/pigfive/agent/workflows/intensive_reading_react.py#L28) · [无关作答反例](../backend/tests/test_annotation_analysis_gateway.py#L462)

## 生成中断和笔记撤权，分别从哪里继续

学生授权笔记 A、B 生成练习。worker 退出时，重新写文章可能让已出的题失去原文依据。可如果学生恰好撤回了 A，复用旧正文又会把 A 带进新题。决定能不能续跑，需要同时看**任务进度**和**输入是否仍有授权**。[选材复核](../backend/src/pigfive/agent/memory/factual_memory_retrieval.py#L288) · [生成入口](../backend/src/pigfive/materials/personalized_queue.py#L423)

```mermaid
flowchart TD
    A["worker 领取同一份材料"] --> B{"固定的来源仍有授权？"}
    B -->|是| C["读取原图线程的检查点"]
    C --> D["进入待执行节点，核对调用账本"]
    B -->|部分来源撤权| E["保留有效来源，换图线程，清理旧产物与调用账本"]
    E --> F["用剩余来源和画像重新生成"]
    D --> G["整包校验与审核"]
    F --> G
    G -->|通过| H["发布事务复核来源与任务归属，写入可训练状态"]
```

| 面试时改变的条件 | 运行时的决定 | 可以展示的证据 |
| --- | --- | --- |
| 仅编辑笔记，授权连续有效 | 旧任务可按固定的来源修订完成，新任务在新修订发布后可选到新句 | 同一测试从旧任务读到旧句，从新任务读到订正句。[修订与授权测试](../backend/tests/integration/test_note_study_publication.py#L166) |
| 正文刚生成就撤回 A | 保留材料 ID，筛出 B，换图线程，清空旧正文及调用账本后重新排队 | 本次集成测试第一次观察到 A、B，第二次只观察到 B。中途状态为 `requested`，最终为 `ready`。撤回后重新授权也会改变授权版本。[重建事务](../backend/src/pigfive/materials/personalized_operations.py#L120) · [中途撤权测试](../backend/tests/integration/test_note_study_publication.py#L302) |
| worker 在出题时退出，输入仍有效 | PostgreSQL 租约决定谁能接手，LangGraph 检查点决定从哪一步继续，调用键、输入哈希和已提交的结果决定是否重算 | 仓库的进程中断实验里，题包落账后退出，额外生成 0 次。落账前退出，额外生成题包 1 次。两份材料都保住正文，各自仅有一条审核通过事件。[领取与租约](../backend/src/pigfive/materials/personalized_queue.py#L323) · [图恢复](../backend/src/pigfive/agent/workflows/personalized_graph.py#L127) · [调用账本](../backend/src/pigfive/agent/workflows/personalized_generation.py#L523) · [历史实验记录](interview-personalized-reading-durable-execution.md) |

**面试官问「撤权和故障恢复能保证到哪一步？」** 生成路径在向模型发送请求前再次复核输入来源。发布事务还会按稳定顺序锁定来源行，再读一次授权，并核对图线程及领取标识。已送到供应商的文本仍受供应商保留策略约束。另一个边界是供应商已完成、本地账本尚未提交时进程退出，此时重试可能再次计费。同一任务的发布保护和供应商账单要分别核对。[发送前复核](../backend/src/pigfive/integrations/models/remote_model_transport.py#L158) · [发布前复核](../backend/src/pigfive/materials/personalized_operations.py#L99) · [发布事务](../backend/src/pigfive/materials/personalized_review_persistence.py#L369)

## 精读如何把一次失败变成有针对性的下一步

**失败信息要能指导修复。** 一条测试长句包含房间可预约、预约会消失以及无人到场三个分句。模型若只标出开头状语、主语和谓语，这三处都能在原文找到，却画不成一张完整的成分图。校验器检查引文与字符区间、跨度重叠、分句主谓及连接词，丢弃残图，并给出 `connector_missing:and@86`、`clause_predicate_missing:2` 等原因。在成分模块的下一次尝试里，提示会附上相应分句和修正要求。前端可以继续展示已就绪的译文和反馈。[残图反例](../backend/tests/test_sentence_component_quality.py#L61) · [校验器](../backend/src/pigfive/agent/language/sentence_component_quality.py#L122) · [返修提示的输入断言](../backend/tests/test_annotation_analysis_gateway.py#L132)

**重复请求要能解释每一次调用。** 注入译文诊断超时后，再提交同一请求，测试观察到成分模块 1 次、独立参考译文 1 次、译文诊断 2 次。完整结果再次回放时，响应只发启动、结果快照和结束三个事件。另一个浏览器用例故意扣住成分结果，检查学生能先读译文，重试期间仍能读，并且已完成模块的耗时保持一致。这两组断言分别验证后台实际执行了什么、学生实际看到了什么。[模块调度](../backend/src/pigfive/reading/intensive_delivery.py#L167) · [调用次数与回放](../backend/tests/integration/test_reading_progress_journey.py#L258) · [浏览器延迟与重试](../apps/web/e2e/learner.smoke.ts#L376)

**并发额度要在调用前分配。** 精读模块按估计输入加最大输出预占 token。按学习者加事务级锁，在一个数据库快照里核对用户和工作流的实际用量与有效预占，随即释放锁再等模型。上限 100、两个模块各申请 70，测试中只放行一个。它实际记入 10 后，另一个模块申请 80 成功，即使原账本仍为 `pending`。同一调用键已有实耗时便跳过该笔预占。估算误差和预占过期后的迟到响应仍可能造成实际用量与本地额度的差异。[预占与结算](../backend/src/pigfive/identity/learner_usage.py#L214) · [并发与跨工作流断言](../backend/tests/integration/test_intensive_token_reservation.py#L98)

## 给修改仓库的 Agent 哪些反馈

仓库里有一条从用户问题追到验收条件的短路径。体验审计 R32 记录了提交精读后等待过长时的反馈问题，写明等待、出错和重试期间都应保留键盘焦点。对应的组件测试把状态切到超时，断言「重试识别」仍是原按钮、焦点仍在、学生刚才的输入仍有保留提示。接手修改的人可以从这条记录找到设计理由，也可以直接运行检查。[体验审计 R32](frontend-ux-audit.md#r32-整句精读的识别反馈) · [焦点与重试测试](../apps/web/src/features/reading/intensive-reading-pane.test.tsx#L105)

**一次代码审查意见可以变成下一次修改的自检命令。** 在学习端，业务组件使用主题变量，已有 CSS 的硬编码颜色受数量上限约束。检查器扫描指定目录内的 TSX，发现颜色字面量或按具体主题名分支，就输出文件和修正方向。它已经接入学习端的 `lint` 命令。本次在临时副本放入一个含 `#123456` 和 `theme === "ocean"` 的业务组件，基线退出码为 0，加入组件后为 1 并报告两项问题，移除分支并改用项目的 `--theme-ink` 后恢复为 0。[检查规则与错误消息](../apps/web/scripts/check-theme-contract.mjs#L47) · [项目命令入口](../apps/web/package.json#L8)

**把浏览器里的失败写成操作次数。** 「进入阅读回顾」会先推进训练，再读取工作区。浏览器测试让推进在服务端实际成功，分别向页面返回成功或 409，又让随后的首次读取返回 503。学生按键重试后能进入回顾，两个用例都要求总共只有 **1 次推进、2 次读取**。这些断言给修改 UI 的人一个明确的验收条件，也捕获了只看最终页面会漏掉的重复写入。[浏览器故障注入与断言](../apps/web/e2e/workspace-recovery.smoke.ts#L78)

**把检索失败留在评测集中。** Obsidian 评测使用 12 篇合成笔记，查询和预期原句放在笔记库外。运行时复用生成任务的课程规划、检索和授权复核，固定前六条，检查引文、偏移、授权范围和排序。比如保持查询不变，只把「已到期且上次依赖提示」从银行义项移到河岸义项，首位应随学习证据切换。本次重跑黄金样例 **10/10**、边界样例 **8/9**。「交接海图」有标注的英文原句却返回空，保留为 B09 `KNOWN_MISS`。默认模式把新增失败作为非零退出条件，`--strict` 也会拦下 B09。下一次修改跨语检索时，同一套样本能同时显示旧漏召是否补回、原有约束是否失守。[标注与 B09](../evals/obsidian/cases.json#L247) · [复用检索路径](../evals/obsidian/benchmark.py#L32) · [失败分类及退出条件](../evals/obsidian/benchmark.py#L240) · [数据集与桌面回放说明](../evals/obsidian/README.md)

## 面试官继续追问时

**「控制舱里的成功率，分母到底是什么？」** 材料按 ID 的当前状态计数，成功数包含已就绪、正在训练和已完成的材料，分母是已有成功或失败结果的材料。重试、修复和终止另按事件计数，所以一份后来成功的材料仍保留早先失败的记录。精读则按实际首答或追问尝试计数。测试分别提交首答和追问、各回放一次，再提交一次过期版本，成功数只增 2，失败数增 1。回答事件保存任务、类型、时间、Skill 和原因码，足以按失败类型定位。[统计实现](../backend/src/pigfive/control/statistics.py#L171) · [回答事件](../backend/src/pigfive/reading/intensive_answer_events.py#L47) · [回放与统计断言](../backend/tests/integration/test_reading_progress_journey.py#L343)

**「新的水平评估 Agent 什么时候可以写学生画像？」** `shadow` 模式下评估图没有主写权限。申请 `primary_write` 要核对发布报告哈希、Agent／图／工具／策略四个版本，以及逐层评测阈值。本次在缺少报告时申请主写，实际得到 `primary_write_gate_failed`，由显式状态机承接主写。仓库清单列出 12 个场景，评估器依赖的默认 fixtures 与 schema 目录在这份工作树中缺失，因此可现场展示报告缺失时的回退。完整认证通过率需要补齐评测包后验证。[运行时准入](../backend/src/pigfive/progress/learner_level_service.py#L114) · [阈值清单](../backend/resources/assessment/manifest.json) · [评测包路径与检查](../backend/src/pigfive/agent/evaluation/level_assessment.py#L143)

**「Agent 能交付结果，学生就学会了吗？」** 一条端到端用例让学生先答错、取提示、再订正并完成。系统记完成 1 次、独立完成 0 次，冻结快照仍用首次作答计分，并能回指具体作答事件。它验证了系统怎样解释学习证据。若要声称教学策略让学生进步，应另测匹配难度、未见过的同类题在延迟复测时的独立正确率。[作答证据与回放](../backend/tests/integration/test_reading_progress_journey.py#L768) · [学习证据对选材的影响](../backend/tests/integration/test_note_study_publication.py#L223)

## 现场演示与本次验证

**三分钟演示。** 开场可直接运行上文的社区花园对照。如果面试官关注 Agent 怎样根据反馈调整，在仓库根目录运行下面两项测试。第一项演示如何从失败定位到具体分句，第二项演示如何把结构化原因送回下一次请求。切到代码 Agent 话题时，再运行主题检查器。[残图输入及期望](../backend/tests/test_sentence_component_quality.py#L61) · [下一次请求的断言](../backend/tests/test_annotation_analysis_gateway.py#L132)

```sh
uv run --locked pytest -v \
  backend/tests/test_sentence_component_quality.py::test_screenshot_style_partial_map_is_omitted_instead_of_exposed \
  backend/tests/test_annotation_analysis_gateway.py::test_component_retry_prompt_targets_the_previous_validation_failure
pnpm --filter @pigfive/web theme:check
```

**后端追问。** 使用 Python 3.13 和独立 PostgreSQL 测试库，把 `PIGFIVE_TEST_DATABASE_URL` 指向以 `_test` 结尾的测试库，运行项目迁移后即可用下面两项复核撤权和并发额度。笔记的静态基线另需已同步的专用评测站点和评测账号，运行方式见评测说明。[项目依赖](../pyproject.toml) · [数据库与图检查点初始化](../backend/src/pigfive/entrypoints/setup_database.py) · [笔记评测运行说明](../evals/obsidian/README.md)

```sh
export PIGFIVE_DATABASE_URL="${PIGFIVE_TEST_DATABASE_URL:?请先设置独立测试库地址}"
export PIGFIVE_ENV=test PIGFIVE_MODEL_ADAPTER=deterministic_fixture
export PIGFIVE_ENABLE_REMOTE_MODEL_CALLS=false PIGFIVE_LANGFUSE_ENABLED=false
uv run --locked pigfive-db
uv run --locked pytest -v \
  backend/tests/integration/test_note_study_publication.py::test_withdrawal_after_article_discards_checkpoint_and_rebuilds \
  backend/tests/integration/test_intensive_token_reservation.py::test_intensive_module_reserves_tokens_until_actual_usage_is_recorded
```

| 2026-11-27 本地验证，基于 `20ca097` 和当时的未提交工作区 | 实际结果 |
| --- | --- |
| 全部 `backend/tests`，临时 PostgreSQL 18.4、确定性模型和受控替身 | 102 项通过，包含数据库集成测试 |
| 学习端 Vitest | 30 个文件，164 项通过 |
| Chromium 定向运行，独立学习端、API 与测试库 | 3 项通过，覆盖两种阅读回顾故障和精读模块延迟重试 |
| 主题契约、阅读题对照、Skill 详情加载、水平评估准入 | 本文记录的退出码、错误码、加载数和回退结果均在本次取得 |
| Obsidian 静态评测 | 19 项中 18 项通过，1 项已知漏召。桌面同步回放和 worker 进程中断沿用各专题中的历史实验记录 |

面试中引用这些数字时，可用「本地故障实验」「合成笔记评测」说明样本和环境。真实供应商的质量、费用以及学生复测成绩，各自需要相应的数据。[笔记检索专题](interview-note-retrieval-and-topic-wiki.md) · [worker 中断专题](interview-personalized-reading-durable-execution.md)

## 可以写进简历的项目表述

- **AI 应用方向**　为个性化英语阅读设计原文证据校验、独立语义审核和按组件返修，用引文缺失与答案错配反例检验放行条件，并将精读校验原因反馈到后续模型调用。
- **后端方向**　以 PostgreSQL 租约、LangGraph 检查点和模型调用账本实现生成任务恢复，按来源修订与授权版本控制可复用的上下文，通过生成中途撤权和并发 token 预占测试验证行为。
- **研发效能方向**　将主题约束、页面故障恢复和笔记检索标注落成可执行检查，利用浏览器读写次数、已知漏召及严格退出码，为修改代码的人与编码 Agent 提供回归反馈。
