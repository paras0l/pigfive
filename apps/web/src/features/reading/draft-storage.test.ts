import { beforeEach, describe, expect, it } from "vitest";

import type { LearnerWorkspaceView } from "../../shared/api/contracts";
import {
  clearDraft,
  clearResumeRunId,
  loadDraft,
  loadResumeRunId,
  loadTemporaryTaskWorkspace,
  loadWorkspaceNote,
  saveDraft,
  saveResumeRunId,
  saveTemporaryTaskWorkspace,
  saveWorkspaceNote,
} from "./draft-storage";
import { DEFAULT_COMPONENT_STYLES } from "./intensive-reading";

const workspace = {
  task: {
    task_id: "task_frontend_0001",
    current_content_version_id: "calibration_reading_a_v1",
  },
} as LearnerWorkspaceView;

describe("versioned local recovery", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it("stores only the run pointer needed for resume", () => {
    saveResumeRunId("learner_test_0001", "workflow_run_frontend_0001");
    expect(loadResumeRunId("learner_test_0001")).toBe("workflow_run_frontend_0001");
    expect(localStorage.getItem("pigfive:learner-resume:v1:learner_test_0001")).toBe(
      '{"schemaVersion":1,"workflowRunId":"workflow_run_frontend_0001"}',
    );
    clearResumeRunId("learner_test_0001");
    expect(loadResumeRunId("learner_test_0001")).toBeNull();
  });

  it("rejects a draft after the assigned content version changes", () => {
    expect(
      saveDraft({
        schemaVersion: 1,
        taskId: "task_frontend_0001",
        contentVersionId: "calibration_reading_a_v1",
        choice: "B",
        text: "My own explanation.",
        updatedAt: "2026-07-16T00:00:00Z",
      }),
    ).toBe(true);
    expect(loadDraft(workspace)?.choice).toBe("B");
    expect(
      loadDraft({
        ...workspace,
        task: {
          ...workspace.task!,
          current_content_version_id: "calibration_reading_b_v1",
        },
      }),
    ).toBeNull();
    clearDraft("task_frontend_0001");
    expect(loadDraft(workspace)).toBeNull();
  });

  it("keeps an optional thinking note scoped to the assigned material", () => {
    expect(
      saveWorkspaceNote({
        schemaVersion: 1,
        taskId: "task_frontend_0001",
        contentVersionId: "calibration_reading_a_v1",
        text: "作者先描述资源浪费，再用规则变化说明共享效率。",
        updatedAt: "2026-07-16T00:00:00Z",
      }),
    ).toBe(true);
    expect(loadWorkspaceNote("task_frontend_0001", "calibration_reading_a_v1")?.text).toContain(
      "规则变化",
    );
    expect(loadWorkspaceNote("task_frontend_0001", "calibration_reading_b_v1")).toBeNull();
  });

  it("migrates a v1 note losslessly to one article-level v2 entry", () => {
    const legacyText = "  第一行保留空格。\n第二行也不能丢。  ";
    localStorage.setItem(
      "pigfive:workspace-note:v1:task_frontend_0001",
      JSON.stringify({
        schemaVersion: 1,
        taskId: "task_frontend_0001",
        contentVersionId: "calibration_reading_a_v1",
        text: legacyText,
        updatedAt: "2026-07-16T00:00:00Z",
      }),
    );

    const restored = loadWorkspaceNote("task_frontend_0001", "calibration_reading_a_v1");
    expect(restored).toMatchObject({ schemaVersion: 2, text: legacyText });
    expect(restored?.entries).toEqual([
      {
        noteId: "legacy:task_frontend_0001:calibration_reading_a_v1",
        text: legacyText,
        anchor: { scope: "article" },
        createdAt: "2026-07-16T00:00:00Z",
        updatedAt: "2026-07-16T00:00:00Z",
      },
    ]);
  });

  it("stores v2 entries, removes empty duplicates, and joins compatibility text predictably", () => {
    expect(
      saveWorkspaceNote({
        schemaVersion: 2,
        taskId: "task_frontend_0001",
        contentVersionId: "calibration_reading_a_v1",
        entries: [
          {
            noteId: "note-1",
            text: "先确认作者的转折。",
            anchor: {
              scope: "span",
              paragraphId: "p1",
              start: 3,
              end: 8,
              textQuote: "shift",
            },
            createdAt: "2026-08-09T01:00:00Z",
            updatedAt: "2026-08-09T01:00:00Z",
          },
          {
            noteId: "empty",
            text: "   ",
            anchor: { scope: "article" },
            createdAt: "2026-08-09T01:01:00Z",
            updatedAt: "2026-08-09T01:01:00Z",
          },
          {
            noteId: "note-1",
            text: "重复项不应覆盖首条。",
            anchor: { scope: "article" },
            createdAt: "2026-08-09T01:02:00Z",
            updatedAt: "2026-08-09T01:02:00Z",
          },
          {
            noteId: "note-2",
            text: "再看结尾如何回扣。",
            anchor: {
              scope: "paragraph",
              paragraphId: "p2",
              start: null,
              end: null,
              textQuote: "",
            },
            createdAt: "2026-08-09T01:03:00Z",
            updatedAt: "2026-08-09T01:03:00Z",
          },
        ],
        text: "调用者提供的旧聚合值会被重算",
        updatedAt: "2026-08-09T01:03:00Z",
      }),
    ).toBe(true);

    const restored = loadWorkspaceNote("task_frontend_0001", "calibration_reading_a_v1");
    expect(restored?.entries.map((entry) => entry.noteId)).toEqual(["note-1", "note-2"]);
    expect(restored?.text).toBe("先确认作者的转折。\n\n再看结尾如何回扣。");
  });

  it.each([
    { scenario: "a ready result", hasReview: false, hasReference: false, keepTranslation: true },
    { scenario: "an unverified echo", hasReview: true, hasReference: false, keepTranslation: false },
    { scenario: "an independent match", hasReview: true, hasReference: true, keepTranslation: true },
  ])("restores temporary tasks across navigation with $scenario", ({ hasReview, hasReference, keepTranslation }) => {
    expect(
      saveTemporaryTaskWorkspace({
        schemaVersion: 1,
        taskId: "task_frontend_0001",
        contentVersionId: "calibration_reading_a_v1",
        tasks: [
          {
            id: "temporary-1",
            promptIndex: 0,
            answer: "我的翻译",
            completed: false,
            taskType: "intensive_reading",
            sourceKey: "intensive-reading:task_frontend_0001:p1:0:12",
            intensiveSessionId: "session-1",
          },
        ],
        expandedTaskId: "temporary-1",
        intensiveSessions: {
          "session-1": {
            id: "session-1",
            taskItemId: "temporary-1",
            sentence: {
              paragraphId: "p1",
              start: 0,
              end: 12,
              textQuote: "Useful effort",
              usedParagraphFallback: false,
            },
            paragraphNumber: 1,
            phase: "analyzing",
            translation: "有效的努力",
            marks: [],
            styles: { ...DEFAULT_COMPONENT_STYLES },
            analysis: null,
            analysisProgress: {
              taskVersion: 3,
              runId: "intensive-attempt",
              modules: {
                ...(hasReference && { reference: {
                  run_id: "intensive-attempt", module: "reference" as const, status: "ready" as const,
                  result: { translation: "有效的努力" },
                } }),
                translation: {
                  run_id: "intensive-attempt",
                  module: "translation",
                  status: "ready",
                  result: {
                    translation: "有效的努力",
                    ...(hasReview && { translation_review: { summary: "核对了原文中的核心动作。", issues: [], strengths: [] } }),
                  },
                },
              },
            },
            analysisError: null,
            followUps: [],
          },
        },
        activeIntensiveSessionId: "session-1",
        taskCounter: 1,
        updatedAt: "2026-08-04T00:00:00Z",
      }),
    ).toBe(true);

    const restored = loadTemporaryTaskWorkspace("task_frontend_0001", "calibration_reading_a_v1", 3);
    expect(restored?.tasks).toHaveLength(1);
    expect(restored?.tasks[0]?.taskType).toBe("intensive_reading");
    expect(restored?.intensiveSessions["session-1"]?.translation).toBe("有效的努力");
    expect(restored?.intensiveSessions["session-1"]).toMatchObject({
      phase: "attempt",
      analysisError: "上次识别因离开页面中断，请重试。",
    });
    const modules = restored?.intensiveSessions["session-1"]?.analysisProgress?.modules;
    expect(modules?.translation?.status).toBe(keepTranslation ? "ready" : undefined);
    expect(modules?.reference?.status).toBe(hasReference ? "ready" : undefined);
    const changedVersion = loadTemporaryTaskWorkspace("task_frontend_0001", "calibration_reading_a_v1", 4);
    expect(changedVersion?.intensiveSessions["session-1"]?.analysisProgress).toBeUndefined();
    expect(loadTemporaryTaskWorkspace("task_frontend_0001", "calibration_reading_b_v1")).toBeNull();
  });
});
