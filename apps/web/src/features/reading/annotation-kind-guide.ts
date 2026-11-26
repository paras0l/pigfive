import type { AnnotationKind } from "../../shared/api/contracts";

export interface AnnotationKindGuide {
  kind: AnnotationKind;
  label: string;
  purpose: string;
  whenToUse: string;
  example: string;
}

export const ANNOTATION_KIND_GUIDES = [
  {
    kind: "vocabulary",
    label: "生词 / 短语",
    purpose: "弄清词语在当前上下文中的准确含义、词性或固定搭配。",
    whenToUse: "遇到生词、熟词生义，或认识每个词却不理解整个短语时。",
    example: "rule 在这里不是“规章”，而是可迁移的“原则”。",
  },
  {
    kind: "grammar",
    label: "语法重点",
    purpose: "拆出句子主干、从句和修饰层级，理解形式如何承载意思。",
    whenToUse: "长句读不顺，或某个语法结构值得复习和模仿时。",
    example: "标出 not only ... but also ...，辨认并列关系。",
  },
  {
    kind: "claim",
    label: "作者观点",
    purpose: "抓住作者希望读者接受的核心判断。",
    whenToUse: "一句话表达立场、结论、主张或段落中心意思时。",
    example: "熟悉一个观点，不等于真正理解它。",
  },
  {
    kind: "evidence",
    label: "论证证据",
    purpose: "识别作者用来支撑观点的事实、例子、数据或推理依据。",
    whenToUse: "内容在回答“作者凭什么这样说”时。",
    example: "实验结果表明，主动回忆比重复阅读保持得更久。",
  },
  {
    kind: "logic",
    label: "逻辑关系",
    purpose: "看清句间与段间的转折、因果、递进、对比或条件关系。",
    whenToUse: "理解单句却接不上前后文，或连接关系决定论证走向时。",
    example: "However 引出对前述常见看法的修正。",
  },
  {
    kind: "uncertain",
    label: "看不懂 / 不确定",
    purpose: "把暂时无法判断的卡点明确留下，便于稍后求助和复盘。",
    whenToUse: "不确定词义、指代、句法、逻辑或背景，但还说不清原因时。",
    example: "这里的 it 指上一句的结论，还是整个实验？",
  },
  {
    kind: "reusable_expression",
    label: "可迁移表达",
    purpose: "积累以后能在写作、口语或其他文本中主动使用的表达。",
    whenToUse: "表达自然、精确，并且换一个话题仍然可以复用时。",
    example: "transfer knowledge to a new context（把知识迁移到新语境）。",
  },
] as const satisfies readonly AnnotationKindGuide[];

export const ANNOTATION_KIND_GROUPS = [
  {
    id: "language",
    label: "读懂语言",
    description: "先解决词句本身的理解问题。",
    kinds: ["vocabulary", "grammar"],
  },
  {
    id: "argument",
    label: "看清论证",
    description: "分清作者说什么、凭什么，以及怎样推进。",
    kinds: ["claim", "evidence", "logic"],
  },
  {
    id: "difficulty",
    label: "记录卡点",
    description: "留下暂时无法判断、值得求助的地方。",
    kinds: ["uncertain"],
  },
  {
    id: "transfer",
    label: "带走应用",
    description: "把值得复用的语言带到下一次表达。",
    kinds: ["reusable_expression"],
  },
] as const satisfies ReadonlyArray<{
  id: string;
  label: string;
  description: string;
  kinds: readonly AnnotationKind[];
}>;

export const ANNOTATION_LABELS = Object.fromEntries(
  ANNOTATION_KIND_GUIDES.map(({ kind, label }) => [kind, label]),
) as Record<AnnotationKind, string>;
