import type { AttemptView } from "../../shared/api/contracts";
import type { LearnerPreferences } from "../account/experience-storage";

const CORRECTION_TONE_INTROS: Record<LearnerPreferences["correctionTone"], string> = {
  gentle: "先看这一处：",
  encouraging: "接下来可以从这一步开始。",
  guided: "你会从哪里开始核对？",
  direct: "需要修改：",
};

export function preferenceAdjustedFeedback(
  content: string,
  preferences: Pick<LearnerPreferences, "correctionTone" | "feedbackDetail">,
): string {
  const normalized = content.trim();
  const firstSentence = normalized.match(/^.*?[。！？.!?]/u)?.[0]?.trim();
  const detail =
    preferences.feedbackDetail === "concise" ? (firstSentence ?? normalized) : normalized;
  return `${CORRECTION_TONE_INTROS[preferences.correctionTone]}${detail}`;
}

export function attemptDraft(attempt: AttemptView | undefined) {
  if (!attempt) return { choice: "", text: "" };

  const match = /^选择 ([^。\n]+)。\n([\s\S]*)$/u.exec(attempt.text);
  return match
    ? { choice: match[1] ?? "", text: match[2] ?? "" }
    : { choice: "", text: attempt.text };
}

export function readingOptionLabel(optionId: string): string {
  const normalized = optionId.trim();
  const internalId = /^(?:option|choice)[_-]?([a-z])$/iu.exec(normalized);
  if (internalId?.[1]) return internalId[1].toUpperCase();
  return /^[a-z]$/iu.test(normalized) ? normalized.toUpperCase() : normalized;
}

export function conciseQuestionPrompt(prompt: string): string {
  const instructionStart = prompt.indexOf("? Choose ");
  return instructionStart >= 0 ? prompt.slice(0, instructionStart + 1) : prompt;
}
