"use client";

import type { AnnotationAnalysisView, LearnerWorkspaceView } from "../../shared/api/contracts";
import {
  resolveIntensiveSentence,
  type IntensiveFollowUpTarget,
  type IntensiveReadingSession,
} from "./intensive-reading";
import { IntensiveTemporaryTaskBody } from "./intensive-reading-pane";

export interface TemporaryTaskItem {
  id: string;
  promptIndex: number;
  answer: string;
  completed: boolean;
  taskType?: TemporaryTaskType;
  sourceKey?: string;
  copy?: TemporaryTaskCopy;
  intensiveSessionId?: string;
}

export type TemporaryTaskType =
  "intensive_reading" | "annotation_review" | "method_transfer" | "self_practice";

export interface TemporaryTaskCopy {
  title: string;
  prompt: string;
  selfCheck: string;
  targetText?: string;
  sourceText?: string;
  answerHint?: string;
}

export interface ExplanationTemporaryTask extends TemporaryTaskCopy {
  sourceKey: string;
  taskType: "annotation_review" | "method_transfer";
}

function temporaryTaskCopy(promptIndex: number): TemporaryTaskCopy {
  const readingPrompts = [
    {
      title: "提炼变化链",
      prompt: "不回看选项，用一句中文写出这篇材料最核心的“变化 → 结果”关系。",
      selfCheck: "你的句子里是否同时出现了“发生了什么变化”和“带来什么结果”？",
    },
    {
      title: "补上成立边界",
      prompt: "从文中找一个容易被忽略的限制条件，用“只有当……才……”重新说明它。",
      selfCheck: "你写的是原文能支持的边界，还是自己补入了材料没有说过的条件？",
    },
    {
      title: "识别可能误读",
      prompt: "写出一种作者可能会反对的误读，再用一句话说明原文实际强调什么。",
      selfCheck: "误读与原意之间是否有清楚、可由原文验证的差别？",
    },
  ];
  return readingPrompts[promptIndex % readingPrompts.length] ?? readingPrompts[0]!;
}

export function shortTemporaryTaskTarget(value: string): string {
  return value.length > 24 ? `${value.slice(0, 24)}…` : value;
}

export function annotationTaskAnswerHint(
  focus: AnnotationAnalysisView["focus"],
  targetText: string,
): string {
  if (focus === "vocabulary") {
    return `写出替换“${targetText}”的中文短语，再说明它放回原句后为什么通顺。`;
  }
  if (focus === "syntax") {
    return "先写出最短主干“谁做了什么”，再补一句说明其余部分怎样修饰主干。";
  }
  if (focus === "reference") {
    return `写出“${targetText}”指向的具体对象，并引用原句中的一个验证线索。`;
  }
  if (focus === "logic") {
    return "写出前后两部分的逻辑关系，并指出让你这样判断的连接词或语义线索。";
  }
  return "用一句短答案写出你的判断，再引用当前原句中的一个词或短语作为依据。";
}

function restoredAnnotationTaskContext(
  task: TemporaryTaskItem,
  material: NonNullable<LearnerWorkspaceView["material"]>,
): Pick<TemporaryTaskCopy, "targetText" | "sourceText"> | null {
  if (task.copy?.targetText || task.copy?.sourceText) {
    return {
      targetText: task.copy.targetText,
      sourceText: task.copy.sourceText,
    };
  }
  if (!task.sourceKey?.startsWith("annotation-analysis:")) return null;
  const match = /^annotation-analysis:[^:]+:([^:]+):(\d+):(\d+):/u.exec(task.sourceKey);
  if (!match) return null;
  const paragraphId = match[1]!;
  const start = Number(match[2]);
  const end = Number(match[3]);
  const paragraph = material.paragraphs.find((candidate) => candidate.paragraph_id === paragraphId);
  if (!paragraph || !Number.isSafeInteger(start) || !Number.isSafeInteger(end)) return null;
  if (start < 0 || end <= start || end > paragraph.text.length) return null;
  return {
    targetText: paragraph.text.slice(start, end),
    sourceText: resolveIntensiveSentence(paragraphId, paragraph.text, start, end).textQuote,
  };
}

function selfContainedTemporaryPrompt(prompt: string, targetText?: string): string {
  return targetText && prompt.includes("替换它")
    ? prompt.replace("替换它", `替换“${targetText}”`)
    : prompt;
}

const TEMPORARY_TASK_TYPE_ORDER: TemporaryTaskType[] = [
  "intensive_reading",
  "annotation_review",
  "method_transfer",
  "self_practice",
];

const TEMPORARY_TASK_TYPE_LABELS: Record<TemporaryTaskType, string> = {
  intensive_reading: "整句精读",
  annotation_review: "标注自查",
  method_transfer: "方法迁移",
  self_practice: "自主加练",
};

function temporaryTaskType(task: TemporaryTaskItem): TemporaryTaskType {
  if (task.taskType) return task.taskType;
  if (task.intensiveSessionId || task.sourceKey?.startsWith("intensive-reading:")) {
    return "intensive_reading";
  }
  if (task.sourceKey?.startsWith("annotation-analysis:")) return "annotation_review";
  if (task.sourceKey?.startsWith("reading-hint:")) return "method_transfer";
  return "self_practice";
}

function groupTemporaryTasks(tasks: TemporaryTaskItem[]) {
  const groups = new Map<
    TemporaryTaskType,
    Array<{ task: TemporaryTaskItem; taskNumber: number }>
  >();
  tasks.forEach((task, index) => {
    const type = temporaryTaskType(task);
    const group = groups.get(type) ?? [];
    group.push({ task, taskNumber: index + 1 });
    groups.set(type, group);
  });
  return TEMPORARY_TASK_TYPE_ORDER.flatMap((type) => {
    const items = groups.get(type);
    return items?.length ? [{ type, label: TEMPORARY_TASK_TYPE_LABELS[type], items }] : [];
  });
}

export function TemporaryTaskList({
  material,
  tasks,
  expandedTaskId,
  onToggle,
  onAnswer,
  onComplete,
  onAdd,
  intensiveSessions,
  onIntensiveTranslationChange,
  onAnalyzeIntensive,
  onAskIntensiveFollowUp,
}: {
  material: NonNullable<LearnerWorkspaceView["material"]>;
  tasks: TemporaryTaskItem[];
  expandedTaskId: string | null;
  onToggle: (taskId: string) => void;
  onAnswer: (taskId: string, value: string) => void;
  onComplete: (taskId: string) => void;
  onAdd: () => void;
  intensiveSessions: Record<string, IntensiveReadingSession>;
  onIntensiveTranslationChange: (sessionId: string, value: string) => void;
  onAnalyzeIntensive: (sessionId: string) => void;
  onAskIntensiveFollowUp: (
    sessionId: string,
    target: IntensiveFollowUpTarget,
    question: string,
  ) => void;
}) {
  const taskGroups = groupTemporaryTasks(tasks);
  return (
    <section className="temporary-task-panel" aria-label="临时任务内容">
      <div className="temporary-task-toolbar">
        <p>{tasks.length === 0 ? "暂无临时任务" : `共 ${tasks.length} 项`}</p>
        <button type="button" className="secondary-button" onClick={onAdd}>
          + 新增临时任务
        </button>
      </div>
      {tasks.length === 0 ? (
        <div className="temporary-task-empty-inline" aria-hidden="true" />
      ) : null}
      <div className="temporary-task-groups" role="list" aria-label="临时任务列表">
        {taskGroups.map((group) => (
          <section className="temporary-task-group" key={group.type}>
            <div className="temporary-task-group-heading">
              <h3 id={`temporary-task-group-${group.type}`}>{group.label}</h3>
              <span>{group.items.length}</span>
            </div>
            <ol
              className="temporary-task-list"
              aria-labelledby={`temporary-task-group-${group.type}`}
            >
              {group.items.map(({ task, taskNumber }) => {
                const copy: TemporaryTaskCopy = task.copy ?? temporaryTaskCopy(task.promptIndex);
                const sourceContext = restoredAnnotationTaskContext(task, material);
                const displayTitle =
                  sourceContext?.targetText && !copy.title.includes(sourceContext.targetText)
                    ? `“${shortTemporaryTaskTarget(sourceContext.targetText)}”${copy.title}`
                    : copy.title;
                const expanded = expandedTaskId === task.id;
                const answerId = `temporary-answer-${task.id}`;
                const intensiveSession = task.intensiveSessionId
                  ? intensiveSessions[task.intensiveSessionId]
                  : null;
                return (
                  <li
                    key={task.id}
                    className={`temporary-task-item${intensiveSession ? " intensive" : ""}${task.completed ? " completed" : ""}`}
                  >
                    <button
                      type="button"
                      className="temporary-task-item-heading"
                      aria-expanded={expanded}
                      aria-controls={`temporary-task-body-${task.id}`}
                      onClick={() => onToggle(task.id)}
                    >
                      <span className="temporary-task-number">
                        {String(taskNumber).padStart(2, "0")}
                      </span>
                      <span>
                        <strong>{displayTitle}</strong>
                        <small>
                          {task.completed
                            ? "已完成 · 点击查看"
                            : expanded
                              ? "正在填写"
                              : "待完成 · 点击展开"}
                        </small>
                      </span>
                      <span className="temporary-task-status" aria-hidden="true">
                        {task.completed ? "✓" : expanded ? "−" : "+"}
                      </span>
                    </button>
                    {expanded ? (
                      <div
                        className="temporary-task-item-body"
                        id={`temporary-task-body-${task.id}`}
                      >
                        {!intensiveSession ? (
                          <>
                            {sourceContext?.sourceText ? (
                              <div className="temporary-task-source">
                                <span>原句</span>
                                <blockquote>{sourceContext.sourceText}</blockquote>
                                {sourceContext.targetText ? (
                                  <p>
                                    本次处理：
                                    <strong>{sourceContext.targetText}</strong>
                                  </p>
                                ) : null}
                              </div>
                            ) : null}
                            <div className="temporary-task-prompt">
                              <span>你要做什么</span>
                              <p>
                                {selfContainedTemporaryPrompt(
                                  copy.prompt,
                                  sourceContext?.targetText,
                                )}
                              </p>
                            </div>
                          </>
                        ) : null}
                        {intensiveSession ? (
                          <IntensiveTemporaryTaskBody
                            session={intensiveSession}
                            onTranslationChange={(value) =>
                              onIntensiveTranslationChange(intensiveSession.id, value)
                            }
                            onAnalyze={() => onAnalyzeIntensive(intensiveSession.id)}
                            onFollowUp={(target, question) =>
                              onAskIntensiveFollowUp(intensiveSession.id, target, question)
                            }
                          />
                        ) : (
                          <>
                            <label className="pigfive-floating-field" htmlFor={answerId}>
                              <span className="floating-label">你的回答</span>
                              <textarea
                                aria-label={`临时任务 ${taskNumber} 的回答`}
                                id={answerId}
                                value={task.answer}
                                onChange={(event) => onAnswer(task.id, event.target.value)}
                                disabled={task.completed}
                                placeholder={
                                  copy.answerHint ??
                                  (sourceContext?.targetText
                                    ? `围绕“${sourceContext.targetText}”写一个短答案。`
                                    : "写一个短答案即可，不追求完整。")
                                }
                              />
                            </label>
                            {task.completed ? (
                              <div className="temporary-task-feedback" role="status">
                                <strong>迁移尝试已记录</strong>
                                <p>现在自查：{copy.selfCheck}</p>
                                <small>这是结构自检，不自动判定正误。</small>
                              </div>
                            ) : (
                              <div className="temporary-task-item-actions">
                                <button
                                  type="button"
                                  className="primary-button strong-action"
                                  onClick={() => onComplete(task.id)}
                                  disabled={!task.answer.trim()}
                                >
                                  完成并查看自检
                                </button>
                              </div>
                            )}
                          </>
                        )}
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          </section>
        ))}
      </div>
    </section>
  );
}
