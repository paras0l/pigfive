# PigFive 轻量本体验证报告

**日期：2026-11-28｜基线：`20ca097dedd8f45ba6f94a9d2593684bba81e6ca`｜状态：离线原型实测，未合入产品**

## 结论

值得试，但先把关系检索接在**已知语法目标**的入口，例如当前训练任务已经带有 `construction_id`。别先让自由文本自动决定练什么，也不需要搬笔记或上图数据库。

- **检索**：在 30 条有目标的合成查询上，现有检索有 23 条前三命中；已知目标后，平面标签和带类型关系都达到 30 条。**从平面标签升级到关系，主要改善的是先给哪条，以及能不能一次配齐规则、正例和对照例**。换成项目现有的保守别名解析器，只有 4/30 确定目标，关系版的前三命中回到 23/30。自动识别目标是目前更大的瓶颈。
- **更新**：两条独立笔记支持**完全相同的断言**时，当前系统能在同一版本保留两份来源。如果 A 改了断言正文，系统会启用该构式的新版本。删除 A 后，仍存在的 B 不会自动使旧版本重新可检索。**关键是别把构式 ID 当成所有个人笔记的合并键**：共用一个构式节点，但规则、释义、收藏例句各有自己的身份和来源版本。
- **撤回**：用真实的 PostgreSQL 和材料 Worker 验证。笔记被撤销召回权限或标记删除后，已经排队并选中了它的两个任务均失败关闭，注入记录分别为 0；撤回后新检索均不再选中该笔记。这是生成前门禁检查，不等于清除已生成历史，也没测试模型请求已发出后的撤回。

## 1. 实验怎么做

使用项目现有的 60 个构式目录，从中选 10 个作为目标，另选相关构式作为对照。写入 **30 条合成笔记**：每个目标配一条规则、一条正确例句、一个相似构式的对照例句。**没有读取私人 Obsidian Vault**。建立 35 条写死的查询与期望：10 条查规则、10 条用真实风格错句或意图找练习、10 条要求对照、5 条与语法复习无关的请求。合成不代表这些是用户真实错误。

笔记在独立测试库中通过项目的来源观察和断言提交函数进入真实索引。A 直接运行项目原有的检索函数；其余实验组使用相同资格筛选、同一语料、同一词面打分及并列规则，然后做下面的受控变化。不改线上代码与数据，不调用模型。模式（查规则、用法、对照）由样本提供；本实验不评估自动识别模式。

- **A 现有检索**：词面重合、规范键精确匹配。
- **B 平面标签＋人工给定正确目标**：目标构式标签优先；对照查询直接给同一对构式标签，不区别规则、正例和对照例。作为较强的无类型对照。
- **C 类型关系＋人工给定正确目标**：沿构式查规则与 `EXAMPLE_OF`；只在对照模式打开一跳的易混/对照关系，按角色取材。目标对照连接由人工补齐。不是自由文本生产效果。
- **D 类型关系＋原目录别名解析器**：沿用项目 `resolve_construction_from_text`。解析不出时回到词面检索；关系元数据与 C 一样。
- **E 同 C，只使用目录已有的对照链接**：示例的 `EXAMPLE_OF` 仍为实验标注。10 对中有 2 对已经存在允许的对照边，按两端任一方向判断。
- **F 同 B，改用原目录别名解析器**：与 D 共享同一个解析目标和对照候选，用来区分定位收益与排序收益。

**前三命中**：至少一条符合该请求预期。**首条正确**：查规则首条应为规则，练习首条应为同构正确例句，对照首条应为目标规则。**对照齐套**：前三须同时含目标规则、目标正例、邻近构式对照例。对照齐套并不等于生成材料已经合格。

## 2. 实测结果

| 组别 | 首条正确 /30 | 前三命中 /30 | 练习首条例句 /10 | 对照齐套 /10 | 无关请求返回笔记 /5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A 现有检索 | 14 | 23 | 2 | 3 | 3 |
| B 平面标签＋正确目标 | 19 | 30 | 7 | 7 | 3 |
| C 类型关系＋正确目标 | 30 | 30 | 10 | 10 | 3 |
| D 类型关系＋原解析器 | 15 | 23 | 2 | 4 | 3 |
| E 仅现存对照边＋正确目标 | 30 | 30 | 10 | 8 | 3 |
| F 平面标签＋原解析器 | 14 | 23 | 2 | 3 | 3 |

- **明确查规则**：A 已是 10/10 首条正确。这里不值得加复杂度。
- **定位瓶颈**：原解析器 4 条正确、26 条未解析、0 条误解析。它本来就是保守的组织器别名匹配，不能当作针对错句的一般语法诊断器。D 的 15/30 对比 F 的 14/30，不能证明有稳定的实际收益。
- **具体例子**：`She can to ride a bike` 要找同类新练习，A 首条是情态动词规则，真正的正例没有进前三；B 把正例放到第二；C 把正例 `You should check the microphone.` 放到第一；D 因为未定位构式，仍沿用 A。用关系找对的前提是选对构式。
- **无关查询**：`How can I check the train timetable?` 在原检索和所有实验组仍返回笔记。关系没有解决意图过滤；正式接入时，对明确非学习任务应不注入个人笔记。
- **样本偏乐观**：同一作者写语料、关系和期望角色，目标是验证机制，不是估计线上效果。C/E 直接得到正确构式和模式，C 还拿到人工补全的边。不能用 30/30 当成线上准确率。未测生成文章质量、长期学习效果、个人笔记维护耗时或线上延迟。好词好句里，本轮只测**语法例句**；义项、搭配和表达功能检索还没有数据。

## 3. 更新与撤回验收

| 场景 | 实际观察 | 判断 |
| --- | --- | --- |
| 同构式，同正文，两份来源 | 同一个断言版本，2 条支持记录 | 能复用完全相同的断言 |
| A 保持构式 ID，修订正文 | 同一断言身份，产生新版本 | 构式身份和断言版本可以分别追踪 |
| A 修订后删除 A，B 的原笔记来源仍有效 | 无可检索断言；没有自动回退 | 不应自动复活旧规则；若 B 本来是独立可用例句，应有独立例句身份，不能靠旧规则回退 |
| 未撤回的正向对照 | 生成前上下文包含预期正例 | 门禁没有因夹具错误而一直拒绝 |
| 排队后撤销召回权限 / 排队后删除来源 | 两次真实 Worker 均 `generation_failed`，`INJECTED=0` | 旧任务不会使用失效来源 |
| 权限撤销 / 删除后重新检索 | 两次均排除该笔记；权限撤销后仍可使用独立规则 | 新检索只在有效来源内扩展 |

项目已有回归测试 **9 项通过**，覆盖材料管线、学习证据策略和已有阅读流程。新的实验脚本独立执行，不计入这 9 项。

## 4. 推荐接入顺序

1. **只接有目标的入口**：从当前语法练习或任务状态拿 `construction_id`，先拿一条规则、一条例句；明确需要区分时才取一条对照。没有可信构式就保留现有检索，不把猜测固化为边。让检索日志说明候选来自词面、构式还是对照关系。
2. **笔记更新按来源走**：保留 `construction_id`、独立断言/例句 ID、来源版本三个层次；关系只引用当前可用的证据，不另存一份可绕过撤回的笔记正文。先观察新增和审核耗时再扩大标注范围。
3. **上线前做一次盲测**：本人授权后，抽取真实、去标识的查规则/改错/对照请求，用同一候选库比较 A、平面标签与关系排序；由未参与建边的人评「首条是否能用、前三是否齐套、无关信息是否误入」。另用固定生成设置抽检材料是否真的用了正确构式。若带类型排序在真实对照需求上不胜平面标签，先保留简单方案。

## 5. 如何复现

压缩包含 `run.py`、`fixtures.py`、`results.json`、`run-summary.json` 与本文。运行要求 Python 3.13 和独立 PostgreSQL（实测 17.12；项目 Compose 声明 18）。在单独 checkout 中检出固定提交；下方假设使用项目 Compose 的开发账号，并已另建空的 `pigfive_ontology_test`。**不要指向已有或生产库**。脚本会写入独立前缀的测试笔记与队列行，复现结束可清理整个专用测试库。

```bash
git clone https://github.com/paras0l/pigfive.git
cd pigfive
git checkout 20ca097dedd8f45ba6f94a9d2593684bba81e6ca
uv sync --locked
# 如使用 Compose，可先启动 postgres，再创建专用数据库：
# docker compose up -d postgres
# docker compose exec postgres createdb -U pigfive pigfive_ontology_test
export PIGFIVE_DATABASE_URL='postgresql+asyncpg://pigfive:pigfive_local_dev@127.0.0.1:5545/pigfive_ontology_test'
export PIGFIVE_TEST_DATABASE_URL="$PIGFIVE_DATABASE_URL"
export PIGFIVE_ENV=test PIGFIVE_ENABLE_REMOTE_MODEL_CALLS=false
export PIGFIVE_MODEL_ADAPTER=deterministic_fixture PIGFIVE_LANGFUSE_ENABLED=false
uv run pigfive-db
uv run python /path/to/pigfive-ontology/run.py
uv run pytest backend/tests/test_training_material_pipeline.py \
  backend/tests/test_evidence_policy.py \
  backend/tests/integration/test_reading_progress_journey.py
```

代码定位：[构式目录与别名解析](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/reading/grammar_ontology.py) · [现有检索及复验](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/memory/factual_memory_retrieval.py) · [断言版本](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/integrations/obsidian/knowledge_assertion_service.py) · [材料上下文](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/materials/personalized_operations.py)。
