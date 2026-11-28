"use client";

import type {
  LearnerTaskView,
  ReadingMaterialView,
  TextSelection,
} from "../../shared/api/contracts";
import { type LearnerPreferences } from "../account/experience-storage";
import {
  DEFAULT_COMPONENT_STYLES,
  resolveIntensiveSentence,
  type IntensiveReadingSession,
} from "./intensive-reading";
import { type ExplanationTemporaryTask, type TemporaryTaskItem } from "./temporary-task-panel";
import { useIntensiveReadingAgentActions } from "./intensive-reading-agent-actions";

import type { Dispatch, RefObject, SetStateAction } from "react";
import { type SelectionAnchor, type WorkspaceTab } from "./active-workspace-shared";

interface TemporaryTaskActionsContext {
  markSelectionUncertain: () => void;
  expandedTemporaryTaskId: string | null;
  intensiveSessions: Record<string, IntensiveReadingSession>;

  material: ReadingMaterialView;
  onTemporaryTaskComplete: () => void;
  preferences: LearnerPreferences;
  selection: TextSelection | null;
  setActiveIntensiveSessionId: Dispatch<SetStateAction<string | null>>;
  setAnnotationMode: Dispatch<SetStateAction<boolean>>;
  setExpandedTemporaryTaskId: Dispatch<SetStateAction<string | null>>;
  setIntensiveSessions: Dispatch<SetStateAction<Record<string, IntensiveReadingSession>>>;
  setProgressMessage: Dispatch<SetStateAction<string | null>>;
  setSelection: Dispatch<SetStateAction<TextSelection | null>>;
  setSelectionAnchor: Dispatch<SetStateAction<SelectionAnchor | null>>;
  setShowSelectionToolbar: Dispatch<SetStateAction<boolean>>;
  setTemporaryTasks: Dispatch<SetStateAction<TemporaryTaskItem[]>>;
  switchWorkspaceTab: (tab: WorkspaceTab) => void;
  task: LearnerTaskView;
  temporaryTaskCounterRef: RefObject<number>;
  temporaryTaskSourceKeysRef: RefObject<Set<string>>;
  temporaryTasks: TemporaryTaskItem[];
  text: string;
}

export function useTemporaryTaskActions(context: TemporaryTaskActionsContext) {
  const {
    expandedTemporaryTaskId,
    intensiveSessions,
    onTemporaryTaskComplete,
    preferences,
    setActiveIntensiveSessionId,
    setAnnotationMode,
    setExpandedTemporaryTaskId,
    setIntensiveSessions,
    setProgressMessage,
    setTemporaryTasks,
    switchWorkspaceTab,
    task,
    temporaryTaskCounterRef,
    temporaryTaskSourceKeysRef,
    temporaryTasks,
  } = context;
  const createTemporaryTask = (explanationTask?: ExplanationTemporaryTask) => {
    if (
      explanationTask?.sourceKey &&
      temporaryTaskSourceKeysRef.current.has(explanationTask.sourceKey)
    ) {
      const existing = temporaryTasks.find(
        (candidate) => candidate.sourceKey === explanationTask.sourceKey,
      );
      if (existing) setExpandedTemporaryTaskId(existing.id);
      return null;
    }
    temporaryTaskCounterRef.current += 1;
    const taskNumber = temporaryTaskCounterRef.current;
    const item: TemporaryTaskItem = {
      id: `${task.task_id}-temporary-${taskNumber}`,
      promptIndex: taskNumber - 1,
      answer: "",
      completed: false,
      taskType: explanationTask?.taskType ?? "self_practice",
      sourceKey: explanationTask?.sourceKey,
      copy: explanationTask,
    };
    if (explanationTask?.sourceKey) {
      temporaryTaskSourceKeysRef.current.add(explanationTask.sourceKey);
    }
    setTemporaryTasks((current) => [...current, item]);
    setExpandedTemporaryTaskId(item.id);
    return taskNumber;
  };

  const addTemporaryTask = () => {
    if (!preferences.temporaryTasksEnabled) return;
    const taskNumber = createTemporaryTask();
    if (taskNumber === null) return;
    setProgressMessage(`已新增临时任务 ${taskNumber}。主任务与当前草稿不受影响。`);
    switchWorkspaceTab("temporary");
  };

  const addExplanationTemporaryTask = (explanationTask: ExplanationTemporaryTask) => {
    if (!preferences.temporaryTasksEnabled) return;
    const taskNumber = createTemporaryTask(explanationTask);
    if (taskNumber !== null) {
      setProgressMessage(`讲解已生成，并加入临时任务 ${taskNumber} 供你立即迁移。`);
    }
  };

  const updateIntensiveSession = (
    sessionId: string,
    update: (session: IntensiveReadingSession) => IntensiveReadingSession,
  ) => {
    setIntensiveSessions((current) => {
      const session = current[sessionId];
      if (!session) return current;
      const updated = update(session);
      if (updated === session) return current;
      return {
        ...current,
        [sessionId]:
          !updated.analysis && updated.analysisSurface
            ? { ...updated, analysisSurface: null }
            : updated,
      };
    });
  };

  const enterIntensiveReading = (sessionId: string) => {
    const session = intensiveSessions[sessionId];
    if (!session) return;
    setAnnotationMode(false);
    setActiveIntensiveSessionId(sessionId);
    setExpandedTemporaryTaskId(session.taskItemId);
    switchWorkspaceTab("temporary");
    setProgressMessage("已回到这句的精读任务，之前的翻译和标记仍保留。");
  };

  const toggleTemporaryTask = (taskId: string) => {
    if (expandedTemporaryTaskId === taskId) {
      setExpandedTemporaryTaskId(null);
      return;
    }
    const taskItem = temporaryTasks.find((item) => item.id === taskId);
    if (taskItem?.intensiveSessionId) {
      enterIntensiveReading(taskItem.intensiveSessionId);
      return;
    }
    setExpandedTemporaryTaskId(taskId);
  };

  const { analyzeIntensiveReading, askIntensiveFollowUp } = useIntensiveReadingAgentActions({
    task,
    intensiveSessions,
    updateIntensiveSession,
    completeIntensiveTask: (taskItemId) => {
      if (!temporaryTasks.some((item) => item.id === taskItemId && !item.completed)) return;
      setTemporaryTasks((current) =>
        current.map((item) => (item.id === taskItemId ? { ...item, completed: true } : item)),
      );
      onTemporaryTaskComplete();
    },
  });

  const updateTemporaryTaskAnswer = (taskId: string, answer: string) => {
    setTemporaryTasks((current) =>
      current.map((item) => (item.id === taskId ? { ...item, answer } : item)),
    );
  };

  const completeTemporaryTaskItem = (taskId: string) => {
    const item = temporaryTasks.find((candidate) => candidate.id === taskId);
    if (!item?.answer.trim() || item.completed) return;
    setTemporaryTasks((current) =>
      current.map((candidate) =>
        candidate.id === taskId ? { ...candidate, completed: true } : candidate,
      ),
    );
    onTemporaryTaskComplete();
    const taskNumber = temporaryTasks.findIndex((candidate) => candidate.id === taskId) + 1;
    setProgressMessage(
      `临时任务 ${taskNumber} 已记录。它不会改变主训练进度，你可以继续新增或返回本步。`,
    );
  };
  return {
    createTemporaryTask,
    addTemporaryTask,
    addExplanationTemporaryTask,
    updateIntensiveSession,
    enterIntensiveReading,
    toggleTemporaryTask,
    startIntensiveReading: () => startIntensiveReading(context, enterIntensiveReading),
    analyzeIntensiveReading,
    askIntensiveFollowUp,
    updateTemporaryTaskAnswer,
    completeTemporaryTaskItem,
  };
}

function startIntensiveReading(
  context: TemporaryTaskActionsContext,
  enterIntensiveReading: (sessionId: string) => void,
) {
  const {
    markSelectionUncertain,
    intensiveSessions,

    material,
    preferences,
    selection,
    setActiveIntensiveSessionId,
    setAnnotationMode,
    setExpandedTemporaryTaskId,
    setIntensiveSessions,
    setProgressMessage,
    setSelection,
    setSelectionAnchor,
    setShowSelectionToolbar,
    setTemporaryTasks,
    switchWorkspaceTab,
    task,
    temporaryTaskCounterRef,
    temporaryTaskSourceKeysRef,
  } = context;
  if (!selection) return;
  if (!preferences.temporaryTasksEnabled) {
    markSelectionUncertain();
    return;
  }
  const readingMaterial = material;
  const paragraphIndex = readingMaterial.paragraphs.findIndex(
    (paragraph) => paragraph.paragraph_id === selection.paragraphId,
  );
  const paragraph = readingMaterial.paragraphs[paragraphIndex];
  if (!paragraph) return;
  const sentence = resolveIntensiveSentence(
    paragraph.paragraph_id,
    paragraph.text,
    selection.start,
    selection.end,
  );
  const sourceKey = `intensive-reading:${task.task_id}:${sentence.paragraphId}:${sentence.start}:${sentence.end}`;
  const existing = Object.values(intensiveSessions).find((item) => item.id === sourceKey);
  if (existing) {
    enterIntensiveReading(existing.id);
    setShowSelectionToolbar(false);
    return;
  }

  temporaryTaskCounterRef.current += 1;
  const taskNumber = temporaryTaskCounterRef.current;
  const taskItemId = `${task.task_id}-temporary-${taskNumber}`;
  const session: IntensiveReadingSession = {
    id: sourceKey,
    taskItemId,
    sentence,
    paragraphNumber: paragraphIndex + 1,
    phase: "attempt",
    translation: "",
    marks: [],
    styles: { ...DEFAULT_COMPONENT_STYLES },
    analysis: null,
    analysisError: null,
    followUps: [],
  };
  setIntensiveSessions((current) => ({ ...current, [sourceKey]: session }));
  setTemporaryTasks((current) => [
    ...current,
    {
      id: taskItemId,
      promptIndex: taskNumber - 1,
      answer: "",
      completed: false,
      taskType: "intensive_reading",
      sourceKey,
      intensiveSessionId: sourceKey,
      copy: {
        title: `整句精读：第 ${paragraphIndex + 1} 段`,
        prompt: "一边写整句翻译，一边自主标出句子成分，完成后再核对相关识别内容。",
        selfCheck: "你的翻译和成分判断是否都能回到原句逐字验证？",
      },
    },
  ]);
  temporaryTaskSourceKeysRef.current.add(sourceKey);
  setAnnotationMode(false);
  setActiveIntensiveSessionId(sourceKey);
  setExpandedTemporaryTaskId(taskItemId);
  setSelection(null);
  setSelectionAnchor(null);
  setShowSelectionToolbar(false);
  window.getSelection()?.removeAllRanges();
  switchWorkspaceTab("temporary");
  setProgressMessage(`已新增整句精读临时任务 ${taskNumber}，翻译和成分标记可以并行完成。`);
}
