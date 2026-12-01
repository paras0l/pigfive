import type { ThemeId } from "../../shared/theme/registry";
import type { ThemeCollectorMode } from "../../shared/theme/contracts";
import { normalizeThemeId } from "../../shared/theme/registry";

const LEGACY_EXPERIENCE_PREFIX = "pigfive:learner-experience:v1:";
const LEGACY_PREFERENCES_PREFIX = "pigfive:learner-preferences:v1:";
const TEMPORARY_TASK_COUNT_PREFIX = "pigfive:temporary-task-count:v1:";
const CORRECTION_TONES = ["gentle", "encouraging", "guided", "direct"] as const;

interface LegacyExperience {
  preferences?: unknown;
  temporaryTasksCompleted?: unknown;
}

function readLegacyExperience(learnerId: string): LegacyExperience | null {
  const raw = localStorage.getItem(`${LEGACY_EXPERIENCE_PREFIX}${learnerId}`);
  return raw ? (JSON.parse(raw) as LegacyExperience | null) : null;
}

export interface LearnerPreferences {
  assistanceMode: "ask_first" | "proactive" | "quiet";
  feedbackDetail: "concise" | "balanced" | "detailed";
  correctionTone: (typeof CORRECTION_TONES)[number];
  showDecisionTrace: boolean;
  temporaryTasksEnabled: boolean;
  readingComfort: "compact" | "comfortable" | "spacious";
  reducedMotion: boolean;
  skin: ThemeId;
  navigationCollapsed: boolean;
  collectorMode: ThemeCollectorMode;
}

export const DEFAULT_PREFERENCES: LearnerPreferences = {
  assistanceMode: "ask_first",
  feedbackDetail: "balanced",
  correctionTone: "gentle",
  showDecisionTrace: true,
  temporaryTasksEnabled: true,
  readingComfort: "comfortable",
  reducedMotion: false,
  skin: "paper",
  navigationCollapsed: false,
  collectorMode: "day",
};

export function normalizeLearnerPreferences(value: unknown): LearnerPreferences {
  const preferences =
    value && typeof value === "object" ? (value as Partial<LearnerPreferences>) : {};
  return {
    ...DEFAULT_PREFERENCES,
    ...preferences,
    correctionTone: CORRECTION_TONES.find((tone) => tone === preferences.correctionTone)
      ?? DEFAULT_PREFERENCES.correctionTone,
    skin: normalizeThemeId(preferences.skin),
    collectorMode: preferences.collectorMode === "night" ? "night" : "day",
  };
}

export function loadLegacyLearnerPreferences(learnerId: string): LearnerPreferences | null {
  try {
    const raw = localStorage.getItem(`${LEGACY_PREFERENCES_PREFIX}${learnerId}`);
    return raw ? normalizeLearnerPreferences(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function clearLegacyLearnerPreferences(learnerId: string): void {
  try {
    localStorage.removeItem(`${LEGACY_PREFERENCES_PREFIX}${learnerId}`);
  } catch {
    // A stale browser projection is harmless once the account record exists.
  }
}

export function loadLearnerPreferences(learnerId: string): LearnerPreferences {
  const standalone = loadLegacyLearnerPreferences(learnerId);
  if (standalone) return standalone;

  try {
    return normalizeLearnerPreferences(readLegacyExperience(learnerId)?.preferences);
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

export interface CompletedSessionRecord {
  workflowRunId: string;
  runVersion: number;
  completedAt: string;
  difficultyRating: string | null;
  completedTaskCount: number;
  supportedTaskCount: number;
  matchedContentVersionId: string | null;
  materialTitle: string | null;
}

export function loadTemporaryTasksCompleted(learnerId: string): number {
  try {
    const saved = localStorage.getItem(`${TEMPORARY_TASK_COUNT_PREFIX}${learnerId}`);
    const count = saved === null ? readLegacyExperience(learnerId)?.temporaryTasksCompleted : Number(saved);
    return typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? count : 0;
  } catch {
    return 0;
  }
}

export function recordTemporaryTask(learnerId: string, currentCount = 0): number {
  const count = Math.max(loadTemporaryTasksCompleted(learnerId), currentCount) + 1;
  try {
    localStorage.setItem(`${TEMPORARY_TASK_COUNT_PREFIX}${learnerId}`, String(count));
  } catch {
    // Keep the count in memory when local storage is unavailable.
  }
  return count;
}
