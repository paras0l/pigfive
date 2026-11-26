export const LIBRARY_ROOT = "BinnAgentX";
export const LIBRARY_FOLDERS = [
  "00-Inbox",
  "01-Vocabulary",
  "02-Grammar",
  "03-Reading",
  "04-Writing",
  "05-Templates",
  "06-Attachments",
] as const;
export const INBOX_FOLDER = `${LIBRARY_ROOT}/00-Inbox`;
export const TEMPLATE_FOLDER = `${LIBRARY_ROOT}/05-Templates`;
export const ATTACHMENT_FOLDER = `${LIBRARY_ROOT}/06-Attachments`;
export const CURRENT_LIBRARY_VERSION = 7;
export const DASHBOARD_MIGRATIONS = [
  [`${LIBRARY_ROOT}/Dashboard.md`, `${LIBRARY_ROOT}/00-Dashboard.md`],
  [`${LIBRARY_ROOT}/01-Vocabulary/Dashboard.md`, `${LIBRARY_ROOT}/01-Vocabulary/00-Dashboard.md`],
  [`${LIBRARY_ROOT}/02-Grammar/Dashboard.md`, `${LIBRARY_ROOT}/02-Grammar/00-Dashboard.md`],
] as const;


export const LEGACY_VOCABULARY_TEMPLATE =
  '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "vocabulary"\nmeaning: ""\nstatus: learning\ncreated: {{date}}\ntags:\n  - binnagent\n  - vocabulary\n---\n\n# {{title}}\n\n## 核心含义\n\n## 发音\n\n## 常用搭配\n\n## 原句与语境\n\n## 我的例句\n\n## 易混淆点\n\n## 关联\n- [[BinnAgentX/01-Vocabulary/00-Dashboard|词汇 Dashboard]]\n';

export const BIDIRECTIONAL_VOCABULARY_TEMPLATE =
  '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "vocabulary"\nmeaning: ""\nstatus: learning\ncreated: "{{date}}"\ntags:\n  - binnagent\n  - vocabulary\n  - flashcards/binnagentx/vocabulary\n---\n\n# {{title}}\n\n## 核心含义\n\n## 发音\n\n## 常用搭配\n\n## 原句与语境\n\n## 我的例句\n\n## 易混淆点\n\n## 闪卡\n\n> 先填写“核心含义”。下面两张卡会复用同一份内容，不需要重复维护释义。\n\n{{title}} 的核心含义是什么？::![[#核心含义]]\n\n下面这段含义对应哪个单词或短语？ ![[#核心含义]]::{{title}}\n\n## 关联\n- [[BinnAgentX/01-Vocabulary/00-Dashboard|词汇 Dashboard]]\n- [[BinnAgentX/Spaced Repetition 使用指南|Spaced Repetition 使用指南]]\n';

export const SIMPLE_VOCABULARY_TEMPLATE =
  '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "vocabulary"\nmeaning: ""\nstatus: learning\ncreated: "{{date}}"\ntags:\n  - binnagent\n  - vocabulary\n  - flashcards/binnagentx/vocabulary\n---\n\n# {{title}}\n\n## 核心含义\n\n## 发音\n\n## 常用搭配\n\n## 原句与语境\n\n## 我的例句\n\n## 易混淆点\n\n## 闪卡\n\n> 先填写“核心含义”。下面的卡片会复用这份内容，不需要重复维护释义。\n\n{{title}} 的核心含义是什么？::![[#核心含义]]\n\n## 关联\n- [[BinnAgentX/01-Vocabulary/00-Dashboard|词汇 Dashboard]]\n- [[BinnAgentX/Spaced Repetition 使用指南|Spaced Repetition 使用指南]]\n';

export const VOCABULARY_TEMPLATE =
  '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "vocabulary"\nmeaning: ""\nstatus: learning\ncreated: "{{date}}"\ntags:\n  - binnagent\n  - vocabulary\n  - flashcards/binnagentx/vocabulary\n---\n\n# {{title}}\n\n## 核心含义\n\n## 发音\n\n## 常用搭配\n\n## 原句与语境\n\n## 我的例句\n\n## 易混淆点\n\n## 闪卡\n\n> [!binn-prompt] 单词回忆\n> # {{title}}\n> 先说出核心含义，再回忆一个搭配或例句。\n?\n> [!binn-meaning] 核心释义\n> ![[#核心含义]]\n---\n> [!binn-sound] 发音\n> ![[#发音]]\n---\n> [!binn-collocations] 常用搭配\n> ![[#常用搭配]]\n---\n> [!binn-example] 我的例句\n> ![[#我的例句]]\n---\n> [!binn-contrast] 易混淆点\n> ![[#易混淆点]]\n\n## 关联\n- [[BinnAgentX/01-Vocabulary/00-Dashboard|词汇 Dashboard]]\n- [[BinnAgentX/Spaced Repetition 使用指南|Spaced Repetition 使用指南]]\n';

export const REVIEW_STYLE_SNIPPET_NAME = "binnagentx-spaced-repetition";
export const REVIEW_STYLE_SNIPPET = `/* BinnAgentX vocabulary review cards */
.sr-card-container .sr-scroll-wrapper {
  background:
    radial-gradient(
      circle at 12% 0%,
      color-mix(in srgb, var(--interactive-accent) 14%, transparent),
      transparent 38%
    ),
    var(--background-primary);
}

.sr-card-container .sr-content,
.sr-card-container .sr-context {
  width: min(920px, 100%);
  margin-inline: auto;
}

.sr-card-container .sr-content {
  padding: clamp(18px, 3vw, 38px);
}

.sr-card-container .sr-context {
  padding: 10px clamp(18px, 3vw, 38px) 4px;
  font-size: 0.78em;
  letter-spacing: 0.02em;
  opacity: 0.72;
}

.sr-card-container .callout[data-callout^="binn-"] {
  margin: 12px 0;
  padding: 14px 16px;
  border: 1px solid color-mix(in srgb, rgb(var(--callout-color)) 34%, transparent);
  border-radius: 16px;
  background: color-mix(
    in srgb,
    rgb(var(--callout-color)) 10%,
    var(--background-primary)
  );
  box-shadow: 0 8px 24px rgb(0 0 0 / 0.06);
}

.sr-card-container .callout[data-callout^="binn-"] .callout-title {
  gap: 8px;
  font-size: 0.78rem;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.sr-card-container .callout[data-callout="binn-prompt"] {
  --callout-color: 78, 121, 255;
  --callout-icon: lucide-brain-circuit;
  padding: clamp(22px, 4vw, 44px);
  text-align: center;
  background:
    linear-gradient(145deg, rgb(78 121 255 / 0.18), rgb(126 86 224 / 0.1)),
    var(--background-primary);
}

.sr-card-container
  .callout[data-callout="binn-prompt"]
  > .callout-title {
  justify-content: center;
}

.sr-card-container .callout[data-callout="binn-prompt"] h1 {
  margin: 0.2em 0;
  font-size: clamp(2.5rem, 8vw, 5rem);
  line-height: 1;
  letter-spacing: 0.025em;
}

.sr-card-container .callout[data-callout="binn-prompt"] p:last-child {
  margin-bottom: 0;
  color: var(--text-muted);
  font-size: 0.96rem;
}

.sr-card-container .callout[data-callout="binn-meaning"] {
  --callout-color: 117, 83, 210;
  --callout-icon: lucide-languages;
}

.sr-card-container .callout[data-callout="binn-sound"] {
  --callout-color: 14, 151, 178;
  --callout-icon: lucide-volume-2;
}

.sr-card-container .callout[data-callout="binn-collocations"] {
  --callout-color: 217, 139, 25;
  --callout-icon: lucide-blocks;
}

.sr-card-container .callout[data-callout="binn-example"] {
  --callout-color: 42, 157, 92;
  --callout-icon: lucide-message-square-quote;
}

.sr-card-container .callout[data-callout="binn-contrast"] {
  --callout-color: 214, 82, 116;
  --callout-icon: lucide-git-compare-arrows;
}

.sr-card-container .callout[data-callout^="binn-"] .markdown-embed {
  margin: 0;
  padding: 0;
  border-inline-start: 0;
}

.sr-card-container .callout[data-callout^="binn-"] .markdown-embed-link {
  display: none;
}

.sr-card-container .callout[data-callout^="binn-"] h2 {
  display: none;
}

.sr-card-container .sr-response > hr {
  display: none;
}

.sr-card-container .sr-response {
  gap: 10px;
  padding: 12px clamp(14px, 2vw, 24px);
  background: color-mix(in srgb, var(--background-secondary) 86%, transparent);
  backdrop-filter: blur(14px);
}

.sr-card-container .sr-response-button {
  min-height: 52px;
  border-radius: 13px;
  font-weight: 750;
  box-shadow: 0 6px 16px rgb(0 0 0 / 0.1);
}

.sr-card-container .sr-show-answer-button {
  border: 0;
  color: white;
  background: linear-gradient(135deg, #4e79ff, #7656d8);
}
`;

export const LEARNING_TEMPLATES: Record<string, string> = {
  "词汇.md": VOCABULARY_TEMPLATE,
  "语法.md":
    '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "grammar"\nstatus: learning\ncreated: {{date}}\ntags:\n  - binnagent\n  - grammar\n---\n\n# {{title}}\n\n## 一句话规则\n\n## 结构公式\n\n## 判断线索\n\n## 原句拆解\n\n## 常见误区\n\n## 新语境验证\n\n## 关联\n- [[BinnAgentX/02-Grammar/00-Dashboard|语法 Dashboard]]\n',
  "写作表达.md":
    '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "writing_expression"\ncreated: {{date}}\ntags:\n  - binnagent\n  - writing-expression\n---\n\n# {{title}}\n\n## 表达功能\n\n## 句式骨架\n\n## 原始范例\n\n## 我的改写\n\n## 可替换词槽\n',
  "阅读策略.md":
    '---\nbinnagent_schema: "learning-context/v1"\nbinnagent_kind: "reading_skill"\ncreated: {{date}}\ntags:\n  - binnagent\n  - reading-skill\n---\n\n# {{title}}\n\n## 适用场景\n\n## 操作步骤\n\n## 证据定位\n\n## 失败信号\n\n## 新文章验证\n',
};

export const LIBRARY_NOTES: Record<string, string> = {
  [`${LIBRARY_ROOT}/00-Dashboard.md`]: `# BinnAgentX 学习地图

第一次使用请先读 [[使用指南]] 和 [[Spaced Repetition 使用指南]]。之后从 [[00-Inbox/收集箱使用说明|收集箱]] 开始，把碎片定期整理到下面的领域目录。

## 内容地图（MOC）

- [[01-Vocabulary/00-Dashboard|词汇 Dashboard]]
- [[02-Grammar/00-Dashboard|语法 Dashboard]]
- [[03-Reading/阅读笔记示例|阅读]]
- [[04-Writing/写作练习示例|写作]]
- [[05-Templates/词汇|笔记模板]]
- [[01-Vocabulary/Spaced Repetition 闪卡示例|可复习的闪卡示例]]

## 最近更新（Dataview）

\`\`\`dataview
TABLE WITHOUT ID file.link AS "笔记", binnagent_kind AS "类型", file.mtime AS "更新时间"
FROM "BinnAgentX"
WHERE file.name != "00-Dashboard" AND file.name != "Dashboard" AND !contains(file.path, "/05-Templates/")
SORT file.mtime DESC
LIMIT 12
\`\`\`

> 未安装 Dataview 时，上面的查询会显示为代码块；MOC 链接仍可正常使用。
`,
  [`${LIBRARY_ROOT}/使用指南.md`]: `---
binnagent_sync: false
tags:
  - binnagent
  - guide
---

# BinnAgentX 学习库使用指南

这套目录把“快速记录”和“长期整理”分开。最简单的用法只有三步：**先收集、再整理、常回顾**。

## 目录说明

| 文件夹 | 用途 | 什么时候放进去 |
| --- | --- | --- |
| \`00-Inbox/\` | 收集箱 | BinnAgentX 同步来的标注、随手记下的句子、还不知道如何分类的碎片 |
| \`01-Vocabulary/\` | 词汇 | 已经补充了含义、搭配、语境或例句的单词和短语 |
| \`02-Grammar/\` | 语法 | 能说清规则、结构、误区和验证例句的语法点 |
| \`03-Reading/\` | 阅读 | 文章原文、书籍摘记、摘要、证据和阅读策略 |
| \`04-Writing/\` | 写作 | 英文写作练习、V1/V2 修改过程和可迁移表达 |
| \`05-Templates/\` | 模板 | Obsidian Templates 核心插件使用的笔记模板 |
| \`06-Attachments/\` | 附件 | 图片、PDF、音频等非 Markdown 文件 |

## 推荐工作流

1. **随时收集**：先把内容放进 \`00-Inbox/\`，不要因为分类而打断学习。
2. **每周整理**：为有价值的碎片补上自己的解释和例句，再移动到词汇、语法、阅读或写作目录。
3. **建立连接**：用 \`[[笔记名]]\` 把相关词汇、语法和阅读笔记互相链接。
4. **回到地图**：从 [[00-Dashboard|总 Dashboard]]、[[01-Vocabulary/00-Dashboard|词汇 Dashboard]] 或 [[02-Grammar/00-Dashboard|语法 Dashboard]] 浏览和复习。

## 模板怎么用

插件会把 Obsidian 的模板文件夹设为 \`BinnAgentX/05-Templates\`。启用 Obsidian 的 **Templates（模板）核心插件** 后，新建笔记并执行“插入模板”，再选择词汇、语法、阅读策略或写作表达模板。

## 间隔重复怎么用

BinnAgentX Learning Sync 可配合社区插件 **Spaced Repetition** 提供闪卡复习。BinnAgentX 不会自动下载、安装或启用第三方插件；如需使用，请按 [[Spaced Repetition 使用指南]] 在 Obsidian 官方社区插件界面手动安装，再打开 [[01-Vocabulary/Spaced Repetition 闪卡示例]] 做一次练习。

## Dashboard 和 Dataview

Dashboard 本身是内容地图（MOC），里面的普通链接不依赖任何插件。安装并启用社区插件 **Dataview** 后，词汇、语法和最近更新列表会自动生成；未安装时只会看到查询代码块，不影响其他笔记。

## 附件

插件会把 Obsidian 的默认附件位置设为 \`BinnAgentX/06-Attachments\`。之后粘贴图片或加入 PDF 时，附件会集中存放，正文仍可用 Obsidian 链接引用。

## 不会发生什么

- 初始化可以重复执行，但不会覆盖同名文件或你已经修改的模板。
- 插件不会自动替你移动、删除或“整理完成”收集箱里的内容。
- 指南、Dashboard 和初始化示例带有 \`binnagent_sync: false\`，不会作为你的个人学习上下文上传。
`,
  [`${LIBRARY_ROOT}/Spaced Repetition 使用指南.md`]: `---
binnagent_sync: false
tags:
  - binnagent
  - guide
  - spaced-repetition
---

# Spaced Repetition 使用指南

BinnAgentX Learning Sync 负责把学习材料整理到这个 Vault；社区插件 **Spaced Repetition** 负责判断哪些闪卡今天需要复习。BinnAgentX 不会自动下载、安装或启用任何第三方社区插件。

## 1. 安装并启用插件

1. 打开 Obsidian 的 **设置 → 第三方插件（Community plugins）**。
2. 如果仍处于受限模式，按 Obsidian 提示关闭受限模式。
3. 点击“浏览”，搜索 **Spaced Repetition**，核对发布者与权限后由你手动安装并启用。
4. 初次使用不需要修改算法或分隔符设置，保留默认值即可。

## 2. 用样例完成第一次复习

1. 打开 [[01-Vocabulary/Spaced Repetition 闪卡示例]]。
2. 打开命令面板：macOS 按 \`⌘ P\`，Windows / Linux 按 \`Ctrl P\`。
3. 搜索 **Spaced Repetition**，执行“**复习此笔记中的卡片**”（英文界面为 \`Review flashcards in this note\`）。
4. 先在心里回答，再显示答案，并按真实回忆情况选择评分。插件会据此安排下次复习。

如果只想立刻重做全部样例、不考虑复习日期，请执行“**集中复习此笔记中的卡片**”（英文界面为 \`Cram flashcards in this note\`）。

## 3. 创建自己的闪卡

先在包含卡片的笔记中加入卡组标签。默认卡组标签是：

\`\`\`markdown
#flashcards
\`\`\`

也可以用层级标签分组，例如：

\`\`\`markdown
#flashcards/binnagentx/vocabulary
\`\`\`

然后选择一种卡片格式：

\`\`\`markdown
resilient 是什么意思？::有韧性的；能从困难中迅速恢复的。

有韧性的；能迅速恢复的:::resilient

although 和 despite 后面分别接什么？
?
although 后接完整从句；despite 后接名词、代词或动名词。
\`\`\`

- \`::\` 创建单向卡：左边是问题，右边是答案。
- \`:::\` 创建双向卡：两个方向都会被提问。
- 单独一行的 \`?\` 适合较长的多行答案。

## 4. 每天怎么复习

打开命令面板，搜索 **Spaced Repetition** 并执行“**复习所有笔记中的卡片**”，选择卡组后开始复习。建议先回忆再看答案；评分反映“这次想起来有多难”，不必追求全部选 Easy。

复习后，Spaced Repetition 会在卡片附近写入类似 \`<!--SR:...-->\` 的调度注释。这是复习记录，不是错误；不要手动修改或删除。

## 常见问题

- **找不到卡组**：确认 Spaced Repetition 已启用，并且笔记正文含有 \`#flashcards\` 或其层级标签。
- **卡片没有被识别**：先使用默认分隔符，并确认 \`::\`、\`:::\` 或 \`?\` 不在代码块中。
- **今天没有到期卡片**：执行“集中复习此笔记中的卡片”可随时练习，不会受到期日限制。
- **想复习整篇笔记**：这是另一种工作流，可给笔记加 \`#review\`；入门阶段只使用闪卡即可。
`,
  [`${INBOX_FOLDER}/收集箱使用说明.md`]: `---
binnagent_sync: false
inbox_status: reference
tags:
  - binnagent
  - inbox
---

# 收集箱使用说明

标注、灵感、不会归类的表达先放在这里，不需要一开始就写得完整。

## 每周整理

1. 能复用的单词或短语，整理到 [[../01-Vocabulary/00-Dashboard|词汇]]。
2. 句子背后的规则，整理到 [[../02-Grammar/00-Dashboard|语法]]。
3. 原文与阅读记录，整理到 [[../03-Reading/阅读笔记示例|阅读]]。
4. 自己写的段落，整理到 [[../04-Writing/写作练习示例|写作]]。
5. 已处理的碎片可归档、移动或删除；插件不会替你覆盖这些内容。
`,
  [`${LIBRARY_ROOT}/01-Vocabulary/00-Dashboard.md`]: `# 词汇 Dashboard

这是词汇库的内容地图。新建笔记时使用 [[../05-Templates/词汇|词汇模板]]。

## 全部词汇（Dataview）

\`\`\`dataview
TABLE WITHOUT ID file.link AS "词汇", meaning AS "核心含义", status AS "状态", file.mtime AS "更新"
FROM "BinnAgentX/01-Vocabulary"
WHERE file.name != "00-Dashboard" AND file.name != "Dashboard"
SORT file.mtime DESC
\`\`\`

## 建议的 MOC

- 按主题：学习、工作、旅行、情绪
- 按关系：同义词、反义词、易混词、固定搭配
- 示例：[[resilient]]
`,
  [`${LIBRARY_ROOT}/01-Vocabulary/resilient.md`]: `---
binnagent_sync: false
binnagent_schema: "learning-context/v1"
binnagent_kind: "vocabulary"
meaning: "有韧性的；能迅速恢复的"
status: learning
tags:
  - binnagent
  - vocabulary
  - character
---

# resilient

## 核心含义

Able to recover quickly after difficulty or change.

## 发音

/rɪˈzɪliənt/

## 常用搭配

- resilient people
- a resilient economy
- remain resilient

## 原句与语境

The team remained resilient after an early setback.

## 我的例句

I want to become more resilient when a plan changes unexpectedly.

## 易混淆点

**resilient** 强调受挫后的恢复能力；**persistent** 强调持续坚持。

## 关联

- [[00-Dashboard]]
`,
  [`${LIBRARY_ROOT}/01-Vocabulary/Spaced Repetition 闪卡示例.md`]: `---
binnagent_sync: false
binnagent_schema: "learning-context/v1"
binnagent_kind: "vocabulary"
status: example
tags:
  - binnagent
  - vocabulary
  - spaced-repetition
---

# Spaced Repetition 闪卡示例

这是一组可以立即复习的入门卡片。请保留下一行卡组标签，然后打开命令面板，搜索 **Spaced Repetition** 并执行“**复习此笔记中的卡片**”。

#flashcards/binnagentx/vocabulary

## 单向卡

resilient 的核心含义是什么？::有韧性的；能在困难或变化后迅速恢复的。

## 双向卡

有韧性的；能迅速恢复的:::resilient

## 多行卡

resilient 和 persistent 的侧重点有什么不同？
?
**resilient** 强调受挫后的恢复能力；**persistent** 强调不放弃、持续坚持。

---

复习完成后，Spaced Repetition 会自动在卡片附近加入调度注释。接下来可以参考 [[../Spaced Repetition 使用指南|使用指南]]，把自己的学习内容改写成卡片。
`,
  [`${LIBRARY_ROOT}/02-Grammar/00-Dashboard.md`]: `# 语法 Dashboard

这是语法库的内容地图。新建笔记时使用 [[../05-Templates/语法|语法模板]]。

## 全部语法点（Dataview）

\`\`\`dataview
TABLE WITHOUT ID file.link AS "语法点", status AS "状态", file.mtime AS "更新"
FROM "BinnAgentX/02-Grammar"
WHERE file.name != "00-Dashboard" AND file.name != "Dashboard"
SORT file.mtime DESC
\`\`\`

## 建议的 MOC

- 时态与语态
- 从句
- 非谓语动词
- 连接与衔接
- 示例：[[although 与 despite]]
`,
  [`${LIBRARY_ROOT}/02-Grammar/although 与 despite.md`]: `---
binnagent_sync: false
binnagent_schema: "learning-context/v1"
binnagent_kind: "grammar"
status: learning
tags:
  - binnagent
  - grammar
  - concession
---

# although 与 despite

## 一句话规则

**although** 后接完整从句；**despite** 后接名词、代词或动名词。

## 结构公式

- Although + 主语 + 谓语, 主句。
- Despite + 名词 / doing, 主句。

## 原句拆解

Although it was raining, we kept walking.

Despite the rain, we kept walking.

## 常见误区

不要写成 “despite it was raining”。可改为 “despite the rain” 或 “despite the fact that it was raining”。

## 新语境验证

Although the task was difficult, she finished it on time.

## 关联

- [[00-Dashboard]]
`,
  [`${LIBRARY_ROOT}/03-Reading/阅读笔记示例.md`]: `---
binnagent_sync: false
binnagent_schema: "learning-context/v1"
binnagent_kind: "reading_skill"
status: example
tags:
  - binnagent
  - reading
---

# 阅读笔记示例

## 来源

在这里记录文章标题、作者和链接。

## 一句话摘要

先用自己的话写一句，再补细节。

## 关键段落与证据

摘录少量关键句，并说明它为什么重要。

## 新词与语法

- 词汇可整理到 [[../01-Vocabulary/00-Dashboard|词汇 Dashboard]]。
- 语法可整理到 [[../02-Grammar/00-Dashboard|语法 Dashboard]]。

## 我的观点

写下赞同、质疑或可以迁移到其他文章的想法。
`,
  [`${LIBRARY_ROOT}/04-Writing/写作练习示例.md`]: `---
binnagent_sync: false
binnagent_schema: "learning-context/v1"
binnagent_kind: "writing_skill"
status: draft
tags:
  - binnagent
  - writing
---

# 写作练习示例

## 题目

Describe a habit that has improved your learning.

## V1 草稿

先写完，不在第一遍追求完美。

## 修改记录

- 内容：观点是否清楚？
- 结构：段落是否有主题句和证据？
- 语言：是否能用更准确的词汇或句式？

## V2 定稿

根据修改记录重写，并保留 V1 方便比较。
`,
};
