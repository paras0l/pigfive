"use client";

import { useState } from "react";

import {
  completeTask,
  endTaskEarly,
  pauseTask,
  requestReadingHint,
  resumeTask,
  revealGrammarChallengeAnswer,
  revealGrammarChallengeHint,
  saveAttempt,
  saveRevision,
  verifyGrammarChallenge,
} from "../../shared/api/api";
import type {
  AnnotationKind,
  AttemptView,
  ImportedExerciseAnswers,
  InterventionView,
  LearnerTaskView,
  LearnerWorkspaceView,
  ReadingMaterialView,
} from "../../shared/api/contracts";
import { clearDraft, clearImportedAnswersDraft, saveDraft } from "./draft-storage";
import { type LearnerPreferences } from "../account/experience-storage";
import type { LearningAssetInput } from "../materials/learning-assets-storage";
import { attemptDraft } from "./workspace-domain";
import { type ExplanationTemporaryTask } from "./temporary-task-panel";

import type { Dispatch, RefObject, SetStateAction, TransitionStartFunction } from "react";
import { GRAMMAR_STEP_LABELS, messageFor, type ActiveWorkspace } from "./active-workspace-shared";

interface TaskProgressActionsContext {
  changeAnnotationMode: (active: boolean) => void;
  addExplanationTemporaryTask: (explanationTask: ExplanationTemporaryTask) => void;
  annotationMode: boolean;

  choice: string;
  chooseAnnotationKind: (kind: AnnotationKind, fromSelectionToolbar?: boolean) => void;

  grammarCorrection: string;
  hasUnansweredIntervention: boolean;
  interventionLabel: string;
  isComposing: boolean;
  isGrammarPending: boolean;

  latestAttempt: AttemptView | undefined;
  latestIntervention: InterventionView | undefined;
  material: ReadingMaterialView;
  materialRef: RefObject<HTMLElement | null>;
  needsRevisionLink: boolean;
  onError: (message: string | null) => void;
  onLearningAssetCapture: (input: LearningAssetInput) => void;
  onTaskChange: (task: LearnerTaskView) => void;
  onWorkspaceChange: (workspace: LearnerWorkspaceView) => void;
  persistNow: () => void;
  persistWorkspaceNoteNow: () => void;
  preferences: LearnerPreferences;
  responsePaneRef: RefObject<HTMLElement | null>;
  responseRef: RefObject<HTMLTextAreaElement | null>;
  showShortcuts: boolean;

  selectText: () => boolean;
  setChoice: Dispatch<SetStateAction<string>>;

  setGrammarCorrection: Dispatch<SetStateAction<string>>;
  setGrammarFeedback: Dispatch<SetStateAction<string | null>>;
  setIsGrammarPending: Dispatch<SetStateAction<boolean>>;
  setProgressMessage: Dispatch<SetStateAction<string | null>>;
  setSaveState: Dispatch<SetStateAction<"clean" | "pending" | "local" | "memory">>;
  setShowEarlyEndConfirm: Dispatch<SetStateAction<boolean>>;
  setShowRevisionEditor: Dispatch<SetStateAction<boolean>>;
  setShowShortcuts: Dispatch<SetStateAction<boolean>>;
  setText: Dispatch<SetStateAction<string>>;
  startTransition: TransitionStartFunction;
  task: LearnerTaskView;
  text: string;

  workspace: ActiveWorkspace;
}

export function useTaskProgressActions(context: TaskProgressActionsContext) {
  const [earlyEndError, setEarlyEndError] = useState<string | null>(null);
  const {
    changeAnnotationMode,
    addExplanationTemporaryTask,
    annotationMode,

    choice,
    chooseAnnotationKind,

    grammarCorrection,
    hasUnansweredIntervention,
    interventionLabel,
    isComposing,
    isGrammarPending,

    latestAttempt,
    latestIntervention,
    material,
    materialRef,
    needsRevisionLink,
    onError,
    onLearningAssetCapture,
    onTaskChange,
    onWorkspaceChange,
    persistNow,
    persistWorkspaceNoteNow,
    responsePaneRef,
    responseRef,
    showShortcuts,

    selectText,
    setChoice,

    setGrammarCorrection,
    setGrammarFeedback,
    setIsGrammarPending,
    setProgressMessage,
    setSaveState,
    setShowEarlyEndConfirm,
    setShowRevisionEditor,
    setShowShortcuts,
    setText,
    startTransition,
    task,
    text,

    workspace,
  } = context;
  const outputIsValid = () => {
    if (material.content_type === "imported_reading") return true;
    if (material.grammar_challenge.status !== "resolved") {
      const step = GRAMMAR_STEP_LABELS[material.grammar_challenge.task_kind];
      setProgressMessage(`请先完成这项语法练习：${step}。`);
      responsePaneRef.current
        ?.querySelector<HTMLElement>(".grammar-correction-form input:checked, .grammar-correction-form input")
        ?.focus();
      return false;
    }
    if (!choice) {
      setProgressMessage("请先选择一个答案。");
      responsePaneRef.current?.querySelector<HTMLElement>(".option-list input")?.focus();
      return false;
    }
    if (!text.trim()) {
      setProgressMessage("请用自己的话解释，原文为什么支持你的答案。");
      responseRef.current?.focus();
      return false;
    }

    if (task.task_type === "matched_reading" && task.annotation_count === 0) {
      setProgressMessage("请先选中一处原文，保存一条带说明的标注。");
      const instructions = materialRef.current?.querySelector<HTMLElement>("#enter-annotation-mode");
      (instructions?.getClientRects().length ? instructions : materialRef.current)?.focus();
      return false;
    }
    return true;
  };

  const applyGrammarChallengeUpdate = (
    update: Awaited<ReturnType<typeof verifyGrammarChallenge>>,
  ) => {
    if (material.content_type === "imported_reading") return;
    const readingMaterial = material;
    onWorkspaceChange({
      ...workspace,
      material: {
        ...readingMaterial,
        paragraphs: update.paragraphs,
        grammar_challenge: update.grammar_challenge,
      },
    });
  };

  const revealGrammarHint = async () => {
    if (isGrammarPending) return;
    onError(null);
    setIsGrammarPending(true);
    try {
      const update = await revealGrammarChallengeHint(task.task_id);
      applyGrammarChallengeUpdate(update);
    } catch (error) {
      onError(messageFor(error));
    } finally {
      setIsGrammarPending(false);
    }
  };

  const revealGrammarAnswer = async () => {
    if (isGrammarPending) return;
    onError(null);
    setGrammarFeedback(null);
    setIsGrammarPending(true);
    try {
      const update = await revealGrammarChallengeAnswer(task.task_id);
      applyGrammarChallengeUpdate(update);
      setGrammarCorrection("");
      setGrammarFeedback(update.feedback);
      setProgressMessage("已显示语法找茬答案，文章也已恢复为正确原文。");
    } catch (error) {
      onError(messageFor(error));
    } finally {
      setIsGrammarPending(false);
    }
  };

  const submitGrammarCorrection = async () => {
    if (!grammarCorrection.trim() || isGrammarPending) {
      if (!grammarCorrection.trim()) setGrammarFeedback("先输入你认为正确的英文写法。");
      return;
    }
    onError(null);
    setGrammarFeedback(null);
    setIsGrammarPending(true);
    try {
      const update = await verifyGrammarChallenge(task.task_id, grammarCorrection.trim());
      applyGrammarChallengeUpdate(update);
      setGrammarFeedback(update.feedback);
      if (update.verification_correct) {
        setGrammarCorrection("");
        setProgressMessage("语法找茬已通过，文章中的错误已改回正确原文。");
      }
    } catch (error) {
      onError(messageFor(error));
    } finally {
      setIsGrammarPending(false);
    }
  };

  const submitTask = (importedAnswers?: ImportedExerciseAnswers) => {
    if (!outputIsValid()) return;
    const attemptText = `选择 ${choice}。\n${text.trim()}`;
    if (hasUnansweredIntervention && latestAttempt?.text === attemptText) {
      setProgressMessage(`${interventionLabel}已经指出新的检查方向。请修改作答后再保存。`);
      responseRef.current?.focus();
      return;
    }
    onError(null);
    persistWorkspaceNoteNow();
    startTransition(async () => {
      let currentTask = task;
      try {
        if (material.content_type === "imported_reading") {
          const completedTask = await completeTask(currentTask, importedAnswers);
          clearImportedAnswersDraft(currentTask);
          onTaskChange(completedTask);
          return;
        }
        if (currentTask.attempts.length === 0) {
          currentTask = await saveAttempt(currentTask, attemptText, choice);
          onTaskChange(currentTask);
          clearDraft(task.task_id);
          setSaveState("clean");
          setProgressMessage("V1 已保存。你可以保持独立直接完成，也可以领取一次 H1 后亲自写 V2。");
          return;
        }
        if (hasUnansweredIntervention && latestIntervention) {
          currentTask = await saveAttempt(currentTask, attemptText, choice);
          onTaskChange(currentTask);
          const v2 = currentTask.attempts.at(-1);
          if (!v2) throw new Error("V2 save was not confirmed");
          currentTask = await saveRevision(
            currentTask,
            latestIntervention.input_attempt_version_id,
            v2.attempt_version_id,
            latestIntervention.intervention_id,
          );
          onTaskChange(currentTask);
          clearDraft(task.task_id);
          setSaveState("clean");
          setProgressMessage(
            `修改版与 ${interventionLabel} 的关联已保存。可以对照前后作答，再确认完成本步。`,
          );
          return;
        }
        if (needsRevisionLink && latestIntervention && latestAttempt) {
          currentTask = await saveRevision(
            currentTask,
            latestIntervention.input_attempt_version_id,
            latestAttempt.attempt_version_id,
            latestIntervention.intervention_id,
          );
          onTaskChange(currentTask);
          clearDraft(task.task_id);
          setProgressMessage(`修改版与 ${interventionLabel} 的关联已保存，可以确认完成本步。`);
          return;
        }
        currentTask = await completeTask(currentTask);
        onTaskChange(currentTask);
        clearDraft(task.task_id);
        setProgressMessage("本步已经完整保存。先停一下，准备好后再进入下一步。");
      } catch (error) {
        onError(messageFor(error));
      }
    });
  };

  const requestReadingHelp = (hintLevel: 1 | 2 | 3 | 4) => {
    if (!latestAttempt || (hintLevel === 1 && latestIntervention)) return;
    onError(null);
    startTransition(async () => {
      try {
        const updated = await requestReadingHint(task, hintLevel);
        const v1 = attemptDraft(latestAttempt);
        setChoice(v1.choice);
        setText(v1.text);
        saveDraft({
          schemaVersion: 1,
          taskId: task.task_id,
          contentVersionId: task.current_content_version_id,
          choice: v1.choice,
          text: v1.text,
          updatedAt: new Date().toISOString(),
        });
        onTaskChange(updated);
        setShowRevisionEditor(true);
        const intervention = updated.interventions.at(-1);
        if (intervention) {
          onLearningAssetCapture({
            kind: "reading_skill",
            title: `本次 H${hintLevel} 纠偏`,
            content: intervention.delivered_content,
            note: "回到自己的判断，按这个帮助层级形成一个新的亲自输出版本。",
            sourceTitle: material.title,
            sourceType: "intervention",
            sourceTaskId: task.task_id,
            sourceInterventionId: intervention.intervention_id,
            capture: {
              schemaVersion: "learning-asset-capture/v1",
              segments: [
                {
                  segmentId: `agent-hint-h${hintLevel}`,
                  role: "agent_hint",
                  content: intervention.delivered_content,
                  origin: "agent",
                  hintLevel,
                },
                {
                  segmentId: "next-check",
                  role: "next_check",
                  content: "换到另一处原文，用同一检查动作形成自己的新判断。",
                  origin: "agent",
                },
              ],
            },
          });
          if (hintLevel >= 3) {
            addExplanationTemporaryTask({
              sourceKey: `reading-hint:${intervention.intervention_id}`,
              taskType: "method_transfer",
              title:
                hintLevel === 3
                  ? "把 H3 的线索比较迁移到自己的判断"
                  : "把 H4 的最小示范迁移到另一处原文",
              prompt:
                hintLevel === 3
                  ? "不复述提示，写出两个可能的局部理解，并各用一处原文说明为什么保留或排除它。"
                  : "不要复制示范；换到文中另一段，用同样的检查动作写出一句新判断和对应原文依据。",
              selfCheck:
                hintLevel === 3
                  ? "是否真的比较了两个候选理解，并让原文决定取舍？"
                  : "是否更换了原文位置和具体措辞，只迁移了检查方法？",
            });
          }
        }
        setProgressMessage(
          `H${hintLevel} 已给出${hintLevel < 3 ? "一个更具体的检查方向" : hintLevel === 3 ? "可比较的局部线索" : "最小示范"}。现在请亲自形成新版本。`,
        );
        window.requestAnimationFrame(() => responseRef.current?.focus());
      } catch (error) {
        onError(messageFor(error));
      }
    });
  };

  const requestMinimalHint = () => requestReadingHelp(1);

  const requestMoreReadingHelp = () => {
    const nextLevel = Math.min(task.highest_hint_level + 1, 4) as 2 | 3 | 4;
    requestReadingHelp(nextLevel);
  };

  const togglePause = () => {
    persistNow();
    persistWorkspaceNoteNow();
    onError(null);
    startTransition(async () => {
      try {
        onTaskChange(task.state === "paused" ? await resumeTask(task) : await pauseTask(task));
      } catch (error) {
        onError(messageFor(error));
      }
    });
  };

  const confirmEarlyEnd = () => {
    persistNow();
    persistWorkspaceNoteNow();
    onError(null);
    setEarlyEndError(null);
    startTransition(async () => {
      try {
        const updated = await endTaskEarly(task);
        onTaskChange(updated);
        setShowEarlyEndConfirm(false);
      } catch (error) {
        setEarlyEndError(messageFor(error));
      }
    });
  };

  const onWorkspaceKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    const target = event.target;
    if (
      event.nativeEvent.isComposing ||
      isComposing ||
      (target instanceof Element && target.closest("dialog[open]"))
    ) return;

    const isTyping =
      target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement ||
      target instanceof HTMLSelectElement ||
      (target instanceof HTMLElement && target.isContentEditable);
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      persistNow();
      persistWorkspaceNoteNow();
      return;
    }
    if (event.key === "Escape" && showShortcuts) {
      event.preventDefault();
      setShowShortcuts(false);
      if (target instanceof HTMLElement && target.closest("#workspace-shortcut-panel")) {
        document.getElementById("workspace-shortcut-trigger")?.focus();
      }
      return;
    }
    if (event.key === "Escape" && annotationMode && !isTyping) {
      event.preventDefault();
      changeAnnotationMode(false);
      return;
    }
    if (event.altKey && (event.code === "Digit1" || event.key === "1")) {
      event.preventDefault();
      materialRef.current?.focus();
    } else if (event.altKey && (event.code === "Digit2" || event.key === "2")) {
      event.preventDefault();
      (responseRef.current?.getClientRects().length ? responseRef.current : responsePaneRef.current)?.focus();
    } else if (event.altKey && (event.code === "KeyM" || event.key.toLowerCase() === "m") && !isTyping) {
      event.preventDefault();
      selectText();
    } else if (event.altKey && (event.code === "KeyU" || event.key.toLowerCase() === "u") && !isTyping) {
      event.preventDefault();
      if (selectText()) chooseAnnotationKind("uncertain", true);
    } else if (event.key === "?" && !isTyping) {
      setShowShortcuts((current) => !current);
    }
  };
  return {
    outputIsValid,
    applyGrammarChallengeUpdate,
    revealGrammarHint,
    revealGrammarAnswer,
    submitGrammarCorrection,
    submitTask,
    requestReadingHelp,
    requestMinimalHint,
    requestMoreReadingHelp,

    togglePause,
    confirmEarlyEnd,
    earlyEndError,
    openEarlyEndConfirmation: () => {
      setEarlyEndError(null);
      setShowEarlyEndConfirm(true);
    },
    onWorkspaceKeyDown,
  };
}
