"use client";

import { createClientToken } from "../../shared/ui/client-id";
import { ControlHint } from "../../shared/ui/control-hint";
import { TemporaryTaskList } from "./temporary-task-panel";

import type { ActiveTaskWorkspaceModel } from "./active-task-workspace-controller";

export function ActiveWorkspaceTemporaryPanel({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    material,

    temporaryTasks,
    expandedTemporaryTaskId,
    intensiveSessions,
    addTemporaryTask,
    updateIntensiveSession,
    toggleTemporaryTask,
    analyzeIntensiveReading,
    askIntensiveFollowUp,
    updateTemporaryTaskAnswer,
    completeTemporaryTaskItem,
    isWorkspaceTabActive,
    preferences,
  } = model;
  if (!isWorkspaceTabActive("temporary") || !preferences.temporaryTasksEnabled) return null;

  return (
    <div
      id="workspace-panel-temporary"
      className="workspace-tab-panel"
      role="tabpanel"
      aria-labelledby="workspace-tab-temporary"
    >
      <TemporaryTaskList
        material={material}
        tasks={temporaryTasks}
        expandedTaskId={expandedTemporaryTaskId}
        onToggle={toggleTemporaryTask}
        onAnswer={updateTemporaryTaskAnswer}
        onComplete={completeTemporaryTaskItem}
        onAdd={addTemporaryTask}
        intensiveSessions={intensiveSessions}
        onIntensiveTranslationChange={(sessionId, value) =>
          updateIntensiveSession(sessionId, (current) => {
            if (current.phase === "analyzing" || current.translation === value) return current;
            return {
              ...current,
              translation: value,
              analysis: null,
              analysisProgress: undefined,
              analysisTiming: undefined,
              analysisError: null,
              followUps: [],
              phase: "attempt",
            };
          })
        }
        onAnalyzeIntensive={(sessionId) => void analyzeIntensiveReading(sessionId)}
        onAskIntensiveFollowUp={(sessionId, target, question) =>
          void askIntensiveFollowUp(sessionId, target, question)
        }
      />
    </div>
  );
}

export function ActiveWorkspaceNotesPanel({ model }: { model: ActiveTaskWorkspaceModel }) {
  const {
    material,
    task,

    workspaceNoteEntries,
    setWorkspaceNoteEntries,
    activeWorkspaceNoteId,
    setActiveWorkspaceNoteId,
    activeWorkspaceNote,
    workspaceNote,
    noteSaveState,
    noteCaptured,
    setNoteCaptured,
    updateWorkspaceNote,
    isWorkspaceTabActive,
    onLearningAssetCapture,
  } = model;
  if (!isWorkspaceTabActive("notes")) return null;

  return (
    <div
      id="workspace-panel-notes"
      className="workspace-tab-panel"
      role="tabpanel"
      aria-labelledby="workspace-tab-notes"
    >
      <section className="anytime-notes" aria-labelledby="anytime-notes-title">
        <div className="workspace-panel-intro">
          <h2 id="anytime-notes-title">随时记一点正在发生的思考</h2>
        </div>
        <div className="workspace-note-entries" aria-label="本篇随时记">
          {workspaceNoteEntries.map((entry, index) => (
            <button
              id={`workspace-note-${entry.noteId}`}
              key={entry.noteId}
              type="button"
              className={entry.noteId === activeWorkspaceNoteId ? "active" : ""}
              onClick={() => {
                setActiveWorkspaceNoteId(entry.noteId);
                setNoteCaptured(false);
              }}
            >
              <span>
                {entry.anchor.scope === "article"
                  ? "本篇随想"
                  : entry.anchor.scope === "paragraph"
                    ? "段落随记"
                    : "选区随记"}
              </span>
              <small>{entry.text.trim() || `随记 ${index + 1}`}</small>
            </button>
          ))}
          <button
            type="button"
            className="workspace-note-new"
            onClick={() => {
              const now = new Date().toISOString();
              const noteId = `note-${createClientToken()}`;
              setWorkspaceNoteEntries((current) => [
                ...current,
                {
                  noteId,
                  text: "",
                  anchor: { scope: "article" },
                  createdAt: now,
                  updatedAt: now,
                },
              ]);
              setActiveWorkspaceNoteId(noteId);
              setNoteCaptured(false);
            }}
          >
            + 新建本篇随想
          </button>
        </div>
        <div className="note-starters" aria-label="笔记开头建议">
          {["我刚发现…", "这里让我疑惑的是…", "下次遇到类似句子，我会…"].map((starter) => (
            <button
              key={starter}
              type="button"
              onClick={() => {
                updateWorkspaceNote((current) =>
                  current.trim() ? `${current.trimEnd()}\n${starter}` : starter,
                );
              }}
            >
              {starter}
            </button>
          ))}
        </div>
        <label className="pigfive-floating-field">
          <span className="floating-label">
            {activeWorkspaceNote?.anchor.scope === "span"
              ? "选区随记"
              : activeWorkspaceNote?.anchor.scope === "paragraph"
                ? "段落随记"
                : "我的本篇随想"}
          </span>
          <textarea
            id="workspace-note-text"
            aria-describedby={activeWorkspaceNote?.anchor.scope === "span" ? "workspace-note-quote workspace-note-hint" : "workspace-note-hint"}
            value={workspaceNote}
            onChange={(event) => updateWorkspaceNote(event.target.value)}
            placeholder="哪怕只记一个词、一条关系或一个没想通的问题，也可以。"
          />
        </label>
        <ControlHint id="workspace-note-hint" htmlFor="workspace-note-text">随记不作为答案提交，也不计入本步进度。</ControlHint>
        {activeWorkspaceNote?.anchor.scope === "span" ? (
          <small id="workspace-note-quote">“{activeWorkspaceNote.anchor.textQuote}”</small>
        ) : null}
        <div className="anytime-note-footer">
          <span aria-live="polite">
            {noteSaveState === "pending"
              ? "正在保留…"
              : noteSaveState === "local"
                ? "已保存在此电脑"
                : noteSaveState === "memory"
                  ? "暂存在当前页面"
                  : "尚未记录"}
          </span>
          <button
            type="button"
            className="secondary-button"
            disabled={!workspaceNote.trim() || noteCaptured}
            onClick={() => {
              onLearningAssetCapture({
                kind: "reading_skill",
                title: `随时记：${material.title}`,
                content: workspaceNote.trim(),
                note: "训练中主动记录的思考笔记。",
                sourceTitle: material.title,
                sourceType: "task",
                sourceTaskId: task.task_id,
                capture: {
                  schemaVersion: "learning-asset-capture/v1",
                  segments: [
                    ...(activeWorkspaceNote?.anchor.scope !== "article" &&
                    activeWorkspaceNote?.anchor.textQuote
                      ? [
                          {
                            segmentId: "source-quote",
                            role: "source_quote" as const,
                            content: activeWorkspaceNote.anchor.textQuote,
                            origin: "source" as const,
                          },
                        ]
                      : []),
                    {
                      segmentId: "learner-note",
                      role: "learner_interpretation",
                      content: workspaceNote.trim(),
                      origin: "learner",
                    },
                  ],
                },
              });
              setNoteCaptured(true);
            }}
          >
            {noteCaptured ? "已加入学习资产" : "加入学习资产"}
          </button>
        </div>
      </section>
    </div>
  );
}
