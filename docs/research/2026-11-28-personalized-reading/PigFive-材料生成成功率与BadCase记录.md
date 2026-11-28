# PigFive 个性化阅读材料：成功率与 Bad Case 记录

2026-11-28｜项目基线 `20ca097dedd8f45ba6f94a9d2593684bba81e6ca`｜补丁仅在隔离检出验证，未合入或部署。

## 本轮结果

**目标：提高用户实际能开始训练的整包材料比例。** 文章生成返回、接口返回 202、单个组件通过、重复重试，本身都不计作成功。本轮用真实 API、PostgreSQL 17.12、材料 Worker 和发布门禁跑了脚本化模型输出。**合成回放 1/10 → 4/10，项目现有 48 项后端测试通过。真实模型与线上成功率暂未测。**

实际复现了一类不需要本体解决的误拒绝：项目要求正文里目标短语的固定锚点恰好出现一次。以目的构式 `so that` 为例，两个空格、不间断空格、制表符，均能让这段文本被判为“目标缺失”。试验补丁只在生成正文进入校验、缓存和证据定位前统一横向空白，不改词序、段落边界或目标约束。导入文章与个人笔记不经此步骤。正常样本仍成功；真正缺少目标、目标重复、重复段落和非法引用仍被拦截。

**旧日志状态：** 公共仓库与可见记录没有那批请求的原始失败分布，Mac 未连接，本轮未读生产库或个人 Vault。下表是人为构造的回归集，不是历史事故统计；10 条用例也不是随机线上样本。与上轮使用 30 条笔记、35 条查询的离线检索实验分开看。

## 1. 配对回放结果

同一目标、同一输入、同一套固定模型响应、同一发布校验。目标由真实语法计划从隔离学习者的状态中选出；模型入口以脚本化返回代替网络调用，其他组件用项目的确定性适配器。失败任务推进已有 3 次 Worker 尝试上限，仅跳过等待时间。真实供应商的内部重试、随机输出及语义审核效果不在此测量范围。

| Bad case | 原版 | 空白归一候选版 | 后续处理 |
| --- | --- | --- | --- |
| 正常材料 | 可训练 | 可训练 | 正向控制 |
| 双空格 | 失败 | 可训练 | 格式归一；1 次脚本调用而非 3 次 |
| 不间断空格 | 失败 | 可训练 | 同上 |
| 制表符 | 失败 | 可训练 | 同上 |
| 真实缺少目标短语 | 失败 | 失败 | 对照验证目标对齐和审核过的正例 |
| 真实重复目标短语 | 失败 | 失败 | 要求有且仅有一次，定位重复后定向修正文；不放松约束 |
| 重复段落 | 失败 | 失败 | 正文重写该段并重新检查所有题目证据，不能仅调排序 |
| 虚构来源标题 | 失败 | 失败 | 现有校验继续拦截；后续考虑由程序绑定可用来源 ID，别让模型猜标题 |
| 格式缺字段/段数不足通道（本轮为段数不足） | 失败 | 失败 | 契约约束／定向修复；不为提高分数放宽 schema |
| 模拟持续超时 | 失败 | 失败 | 有界退避、限流或备用模型，单独统计供应商与本地失败 |

实验将失败原因按一条材料记为一个结果，重试不增加分母。候选版 4 条成功均在首个 Worker 尝试成为 `ready`，有 `semantic_reviewed`，API 返回可训练，含至少 3 道题和已解析的语法标注。这里的审核由固定测试适配器完成，不等于真实人工盲审。另有原有 48 项后端测试通过，实验脚本在基线和候选版各通过一次。

## 2. 本体实验怎么接到最终成功率

上轮只有检索证据。下一步只在可信 `construction_id` 已有的路径接入，先冻结目标和可用来源，从生成前实际使用的上下文做实验。不能拿“检索命中”当成功。

| 组 | 按相同目标生成时取什么 |
| --- | --- |
| A 当前实现 | 原词面检索上下文 |
| B 目标 ID 对齐 | 按目标 ID 找笔记；不使用关系挑正例 |
| C 目标 ID + 本体角色 | 使用相同候选与预算，按规则／正例角色挑选；正文只给审核通过的兼容正例，易混对照放进讲解或出题 |

三组固定请求、学习状态、目标构式、提示模板、模型、调用上限、上下文条数和字数预算、校验版本。模型不能固定随机种子时，交错三组的执行顺序并报告重复波动。先在未参与提示开发的样本上测，保留所有失败与未完成请求。若 B 优于 A 而 C 并未优于 B，先上简单的目标对齐；若 C 真能提高整包可用率再投入维护本体关系。注意目前 Worker 先选笔记再选目标；真实接入要先确定并持久化目标，重试沿用它，并对最终使用的真实来源重新做授权检查。

## 3. 怎么持续排 Bad Case

- **主指标**：预先定义观察窗口（例如取发起后 15 分钟，同时另报最终状态）；每个在观察窗口已成熟的生成请求只记一次。分子是窗口内达到可训练的完整材料，分母是全部有效生成请求。重试、人工审核未完成以及超时都不能从分母里消失。自动复习与手动生成分开。已有训练占用不算内容失败，单列为可用材料暂不能启动。
- **定位指标**：首稿结构/语法通过率，最终可用率，人工审核拒绝、组件回退率，各失败分类每百单、总尝试数、P50/P95 时延及调用成本。发布成功后再盲审一小批题目，检查答案唯一、原文证据能推出答案、目标构式使用正确。严禁靠放宽审核“涨成功率”。
- **记录方法**：每次记录基线版本、样本、预期可用状态、首先失败环节、最终状态、修改内容、修复后结果以及原本成功的对照是否退化。优先修“失败占比高且能稳定复现”的类别。正文、题目、语法标注、来源和基础设施分开记录；现有组件回退保持定向，不因题目坏了同时重写正文。
- **采集现有基线**：复现包里的 `baseline-diagnostics.sql` 只读输出请求与原因的聚合，不导出正文、笔记、问题内容或运行中的密钥。它统计的是当前落库状态、结构上的已审材料及 Worker 尝试数，不是窗口内的前端全量成功率；真实 A/B 要额外记每次达到就绪的时间和待审状态。SQL 已用隔离库里的合成记录试跑。真实模型实验需要能访问原来的生成环境，或拿到授权的脱敏历史失败样本和模型配置；不要求聊天发送 API 密钥。

## 4. 复现

复现包包含本报告、补丁、回放用例、两组逐条 JSON、只读统计 SQL。请在一次性专用测试库运行，不要连生产或已有学习库。建议用项目 Compose 在本地创建一个空的 `pigfive_reliability_test`，两组各自使用不同测试用户，补丁只应用在一次性 checkout。

```bash
git clone https://github.com/paras0l/pigfive.git
cd pigfive
git checkout 20ca097dedd8f45ba6f94a9d2593684bba81e6ca
uv sync --locked
# export PACK=/absolute/path/to/unpacked-bundle
# docker compose up -d postgres
# docker compose exec postgres createdb -U pigfive pigfive_reliability_test
export PIGFIVE_DATABASE_URL='postgresql+asyncpg://pigfive:pigfive_local_dev@127.0.0.1:5545/pigfive_reliability_test'
export PIGFIVE_TEST_DATABASE_URL="$PIGFIVE_DATABASE_URL"
export PIGFIVE_ENV=test PIGFIVE_ENABLE_REMOTE_MODEL_CALLS=false
export PIGFIVE_MODEL_ADAPTER=deterministic_fixture PIGFIVE_LANGFUSE_ENABLED=false
uv run pigfive-db
PIGFIVE_REPLAY_VARIANT=baseline PIGFIVE_REPLAY_RESULT="$PWD/baseline.json" \
  uv run pytest -c pyproject.toml "$PACK/test_pigfive_reliability.py"
git apply --check "$PACK/generated-whitespace.patch"
git apply "$PACK/generated-whitespace.patch"
PIGFIVE_REPLAY_VARIANT=candidate PIGFIVE_REPLAY_RESULT="$PWD/candidate.json" \
  uv run pytest -c pyproject.toml "$PACK/test_pigfive_reliability.py"
uv run pytest
```

源码：[固定构式锚点校验](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/agents/grammar_curriculum.py#L407-L431) · [生成和定向修复](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/agent/workflows/personalized_generation.py) · [生成 Worker](https://github.com/paras0l/pigfive/blob/20ca097dedd8f45ba6f94a9d2593684bba81e6ca/backend/src/pigfive/materials/personalized_queue.py#L421-L435)
