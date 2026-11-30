# PigFive 学习资产 Wiki 面试文档

## 简历项目亮点

> 设计并实现 Obsidian 学习资产 Wiki，基于 TypeScript 插件与 FastAPI 同步授权笔记，将阅读原文、错题和生词编译为可回溯原句的类型化关系图，支持文章内 2–3 跳因果查询。本地核对 55 个授权笔记版本及 48 项练习资产的写入和读回回执。

## 90 秒口述

PigFive 是一个英语阅读训练应用。当时网页已经能记录阅读和作答，Obsidian 插件也能收笔记。我把这两条链路接到一个可追溯的学习 Wiki，让用户点开词条时能看到它在哪一篇、哪一句里这样用，也让 Obsidian 里的订正可以经授权回到业务。

我把文章、错题和笔记修订留在 Raw 层，用 Schema 限定实体和关系。规则和本地模型提取候选，程序核对引文和端点后生成 Obsidian 互链。例如查《The Rain Garden at Number Twelve》的因果表达，`because` 会经由原因从句走三跳到原因功能。整条路径必须指向同一处原文，所以别篇文章里的同一个词接不上这条路径。

我还核对了插件的写入回执与后续读回。服务端看到同一配对中的资产 ID、路径和哈希都匹配，才确认交付。最后在已配对的本机用 24 篇阅读和 48 份练习资产跑通了这条链路，并逐份比对 55 个当前授权笔记版本的文件哈希。

## 数据流与存储

```mermaid
flowchart LR
    A["Web 阅读与学习资产"] --> B["PostgreSQL 业务记录与笔记修订"]
    B -->|交付命令| C["Obsidian 插件写入原始笔记"]
    C -->|写入回执与笔记清单| B
    B -->|授权范围内的快照| D["FastAPI 编译类型化关系图"]
    D -->|生成清单与 Markdown| E["Obsidian Raw 快照与 Wiki"]
```

`raw/inbox/` 是插件交付和用户编辑原始笔记的入口。`raw/article/`、`raw/error/` 和 `raw/note/` 等目录存放用于编译的证据快照，同名 JSON 保存原文和哈希。真实阅读按分配时的内容版本关联原文，语法订正保留此前的错误提交。Schema 和 Wiki 页随证据更新，PostgreSQL 保存业务记录、权限和来源版本。升级时沿用插件 ID 和原配对，旧库的学习笔记迁入原始笔记目录，旧模板和示例归档。 [Raw 取证](../backend/src/pigfive/integrations/obsidian/learning_graph_sources.py) · [旧库迁移](../integrations/obsidian/src/legacy_migration.ts)

## 技术追问

### LLM 有哪些决策权？关系如何入图？

Schema 定义 `Article`、`Word`、`Phrase`、`Clause`、`Error` 和 `Function` 六类实体。本地 Ollama 提议词形、搭配、从句和语篇功能，规则和练习包标注也提供候选。每条关系须通过端点类型检查，例如搭配是 `Word → Phrase`，易混是两词之间的一条规范化边，由两页分别展示。程序还校验候选词在对应的原文片段中出现、从句 ID 在课程目录中、引文等于 Raw JSON 的 `text[start:end]`。偏移按 Unicode 字符计算，左闭右开。原文校验保证可复核性，语义分类仍需单独评估，例如 `since` 在原文出现也可能只是时间标记。 [关系约束](../backend/src/pigfive/integrations/obsidian/learning_graph.py) · [抽取校验](../backend/src/pigfive/integrations/obsidian/learning_graph_extract.py)

### 一篇文章里的因果查询怎样避免把同名词串起来？

从指定文章版本的 `CONTAINS` 边出发，只允许继续走 `MARKS_FUNCTION`，或先走 `BELONGS_TO_CLAUSE` 再走 `MARKS_FUNCTION`，最后筛出原因和结果。沿路径求每条边的 `Evidence` 集合交集，要求共享同一 Raw ID、起始偏移、引文和提取来源。因此即使两处共用一个 `Word:since` 节点，时间用法也接不上另一处的因果边。编译时把结果写入文章页，插件按标题选择并跳到该节，离线也能读取上次生成的路径与引文。这个入口支持固定的文章因果问题。 [图遍历](../backend/src/pigfive/integrations/obsidian/learning_graph.py) · [文章页渲染](../backend/src/pigfive/integrations/obsidian/learning_graph_vault.py) · [插件入口](../integrations/obsidian/src/main.ts)

这套关系和引文还能被词条搭配、易混反链和错题归类复用。因果查询在已知文章上验证具体关系，个性化选材则按关键词召回有权使用的笔记。 [笔记召回](interview-note-retrieval-and-topic-wiki.md)

### 词条之间的 Louvain 社区是怎么来的？

先用搭配、派生、易混和同段共现构建加权无向图。共现排除用于语篇连接的词，段内有 `n` 个候选词条时，每对共现词贡献 `1 / (n - 1)`，减少长段落的影响。NetworkX 用固定种子跑 Louvain，社区页以加权度较高的词作为标题。社区用于浏览关联词，某个用法的证据仍从类型图和 Raw 引文读取。 [社区构图](../backend/src/pigfive/integrations/obsidian/learning_graph_extract.py)

### 写进 Vault 就算完成同步吗？断线重试会怎样？

交付命令绑定资产 ID、配对和租约代次。插件按资产 ID 找本机文件，写入后回传路径和 SHA-256，服务记录 `APPLIED_REPORTED`。后续笔记清单独立报回该资产，服务按配对、资产、路径及哈希核对，再记录 `OBSERVED_BACK`，把交付转为 `RECONCILED`。重试沿用资产标识，重复写入回执也不会把已核对的状态退回。回传笔记的新版本则用 `base_content_hash` 与服务端当前版本比较，基线不符时记录冲突。 [插件同步顺序](../integrations/obsidian/src/main.ts) · [交付与核对](../backend/src/pigfive/integrations/obsidian/vault_delivery_service.py) · [来源修订](../backend/src/pigfive/integrations/obsidian/source_revision_service.py)

### 模型正在编译时撤回授权，会发生什么？

Wiki 读取条件包含学习者、当前配对、当前已观测修订和有效召回授权。笔记默认使用获授权的摘录，正文需要单篇显式开启。服务在 PostgreSQL 的只读 `REPEATABLE READ` 事务中收集证据，事务结束后编译，返回前重验配对、同步范围版本及授权代次。期间范围或授权变化时返回 `409`，客户端下次同步再生成。离线 Vault 里的上次生成页要等下一次成功发布才会更新。 [授权读取](../backend/src/pigfive/integrations/obsidian/learning_graph_sources.py) · [编译接口](../backend/src/pigfive/integrations/obsidian/learning_asset_routes.py)

### 同步会重跑模型、重写文件吗？发布一半中断如何恢复？

普通同步可用来源摘要跳过整版生成。来源发生变化时重新构图、按文件哈希跳过相同内容，成功的模型抽取按 Schema、抽取版本、模型、来源类型和批次文本复用。缓存属于服务进程，手动补充模型每轮有 50 秒抽取预算，规则、练习标注和已有缓存可以先产出结果。插件先校验清单并记录新旧哈希，再写文件，索引与图谱清单最后写入。中途可以看到部分新文件，下一轮用已记录的哈希判断哪些写入可以接续，遇到用户改过的生成页就停在冲突处。 [编译与缓存](../backend/src/pigfive/integrations/obsidian/wiki_service.py) · [发布与恢复](../integrations/obsidian/src/wiki_files.ts)

### 数据规模上来，先改哪两处？

当前一次完整清单最多 80 篇，先做分批上传、最终一次提交，保持“提交完成才判断哪些笔记已移出范围”的语义。其次给整个图一份可复用的邻接表。现在编译每篇文章的查询段落时都会扫边建表，文章数增加会放大这部分开销。先测清单体积和编译耗时，再决定何时做按来源版本的增量编译。 [清单限制](../integrations/obsidian/src/source_notes.ts) · [查询实现](../backend/src/pigfive/integrations/obsidian/learning_graph.py)

## 验收口径

| 核查项 | 2026-11-30 本机结果 |
| --- | --- |
| 业务与插件闭环 | 24 篇就绪阅读对应 48 份练习资产，48 项交付都有写入及读回回执。55 个当前授权笔记版本的 SHA-256 与本机文件一致。 |
| 练习数据 | 63 天、9 周的模拟排程，包括 24 篇原创阅读、24 条模拟错题、72 条词汇记录及 39 次间隔复习，共 159 条模拟 Raw。真实训练活动按实际提交统计。 |
| Wiki 产物 | 全量同步产物含 228 条 Raw 快照、175 个实体、219 条关系。核对了 655 个生成文件的哈希、1,621 个 Wiki 链接的目标和 314 处关系引文的原文切片。 |
| 自动化回归 | 升级相关前端测试 40 项、PostgreSQL 集成测试 26 项、图谱单测 4 项通过。图谱测试覆盖跨文同词误连、伪造证据偏移及重复生成。 |

数据量与同步数字来自单个配对 Vault 的功能验收。语义准确率可用人工标注的多义表达分别测原因关系的精确率和召回率。生产延迟和学习效果需要各自的评测。 [本机验收记录](obsidian-learning-graph.md#插件改版验收与代码审查) · [图谱测试](../backend/tests/test_obsidian_learning_graph.py) · [业务集成测试](../backend/tests/integration/test_reading_progress_journey.py)

## 面试现场演示

1. 在已配对的 Vault 打开「打开 Wiki」，展示 `raw/`、`schema.md`、`wiki/` 三层。切到 Web 阅读材料和学习资产，打开同一篇练习的词汇笔记，核对它落在 `raw/inbox/`。
2. 运行「查询文章因果表达」，选择 *The Rain Garden at Number Twelve*。从结果点进 Raw，检查下表的路径与字符偏移。再运行「检查 Wiki 文件和链接」核对生成清单。
3. 需要展示回归时运行 `.venv/bin/pytest -o 'addopts=--strict-config --strict-markers' -q backend/tests/test_obsidian_learning_graph.py`。其中使用两篇都含 `since` 的文章验证只有因果用法能走出完整路径。

| 表达 | 图谱路径 | 原文偏移及引文 |
| --- | --- | --- |
| `because` | `Article → Word → Clause → Function(cause)` | `[89:172]` Water had collected on the pavement because compacted soil could not absorb runoff. |
| `therefore` | `Article → Word → Function(result)` | `[432:505]` The gardeners therefore asked the council to make room for another basin. |

练习的原文、题目和标注随项目保存。 [练习包原稿](../backend/resources/learning-graph/practice-pack.json)
