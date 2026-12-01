"use client";

import { useState } from "react";

import type {
  ImportedExercise,
  ImportedExerciseAnswers,
  LearnerTaskView,
} from "../../shared/api/contracts";
import { loadImportedAnswersDraft, saveImportedAnswersDraft } from "./draft-storage";

export function ImportedReadingTaskPanel({
  task,
  exercises,
  isActive,
  isPending,
  onComplete,
}: {
  task: LearnerTaskView;
  exercises: ImportedExercise[];
  isActive: boolean;
  isPending: boolean;
  onComplete: (answers: ImportedExerciseAnswers) => void;
}) {
  const [answers, setAnswers] = useState(() => loadImportedAnswersDraft(task, exercises));
  if (!isActive) return null;

  const selectAnswer = (number: number, optionId: string) => {
    const next = { ...answers, [number]: optionId };
    setAnswers(next);
    saveImportedAnswersDraft(task, next);
  };

  return (
    <div
      id="workspace-panel-task"
      className="workspace-tab-panel task-tab-panel"
      role="tabpanel"
      aria-labelledby="workspace-tab-task"
    >
      <form onSubmit={(event) => {
        event.preventDefault();
        onComplete(answers);
      }}>
        {exercises.length > 0 && (
          <section aria-labelledby="imported-exercises-title">
            <h2 id="imported-exercises-title" className="question-prompt">
              习题 · {exercises.length} 道
            </h2>
            {exercises.map(({ number, prompt, options }) => (
              <fieldset className="option-list imported-exercise-options" key={number} disabled={isPending}>
                <legend>{number}. {prompt}</legend>
                {options.map(({ option_id, text }) => (
                  <label key={option_id}>
                    <input
                      type="radio"
                      name={`${task.task_id}-exercise-${number}`}
                      value={option_id}
                      checked={answers[number] === option_id}
                      onChange={() => selectAnswer(number, option_id)}
                    />
                    <strong>{option_id}.</strong>
                    <span>{text}</span>
                  </label>
                ))}
              </fieldset>
            ))}
          </section>
        )}
        <div className="action-footer">
          {exercises.length > 0 && (
            <p className="progress-message" aria-live="polite">
              已作答 {Object.keys(answers).length} / {exercises.length} 道
            </p>
          )}
          <button type="submit" className="primary-button" disabled={isPending}>
            {isPending ? "正在保存…" : "完成阅读"}
          </button>
        </div>
      </form>
    </div>
  );
}
