import { learnerRequest } from "../../shared/api/api-client";

const path = "/v1/learner-assessment";

export type Phase = "untested" | "exposed" | "check" | "weak" | "independent" | "delayed";
export type Outcome = "exposure" | "missed" | "supported" | "independent";

export interface Projection {
  phase: Phase;
  measured: boolean;
  first_independent_at: string | null;
  delayed_at: string | null;
  next_review_at: string | null;
  review_due: boolean;
  independent_contexts: number;
}

export interface Evidence {
  id: string;
  point_id: string;
  scene: "reading" | "quiz";
  outcome: Outcome;
  observed_at: string;
  error: string | null;
  title: string | null;
  quote: string | null;
  response: string | null;
  explanation: string | null;
}

export interface Point {
  id: string;
  title: string;
  can_do: string;
  related: string[];
  reading: Projection;
  quiz: Projection;
  short_offer: "weak" | "check" | "due" | "untested" | "practice";
  can_review: boolean;
  recent_evidence: Evidence[];
}

export interface Progress {
  enabled: boolean;
  coverage: number;
  total: number;
  pending: boolean;
  points: Point[];
  next_reading: { key: string; title: string } | null;
}

interface ReadingChange extends Evidence {
  point_title: string;
  before: Phase;
  after: Phase;
  first_independent: boolean;
}

export interface ReadingChanges {
  status: "none" | "pending" | "ready";
  changes: ReadingChange[];
}

export type Option = "A" | "B";

export interface Quiz {
  id: string;
  completed: boolean;
  questions: {
    id: string;
    point_id: string;
    title: string;
    prompt: string;
    options: Record<Option, string>;
    feedback?: { answer: Option; correct: boolean; explanation: string };
  }[];
}

export function getProgress(signal: AbortSignal) {
  return learnerRequest<Progress>(path, { signal });
}

export function getReadingChanges(runId: string, signal: AbortSignal) {
  return learnerRequest<ReadingChanges>(`${path}/runs/${encodeURIComponent(runId)}`, { signal });
}

export function prepareReading(key: string) {
  return learnerRequest<{ material_id: string }>(`${path}/readings/${encodeURIComponent(key)}`, { method: "POST" });
}

export function startQuiz(pointIds: string[], requestId: string) {
  return learnerRequest<Quiz>(`${path}/quizzes`, {
    method: "POST", body: JSON.stringify({ point_ids: pointIds, request_id: requestId }),
  });
}

export function submitQuiz(quizId: string, answers: Record<string, Option>) {
  return learnerRequest<Quiz>(`${path}/quizzes/${encodeURIComponent(quizId)}/submit`, {
    method: "POST", body: JSON.stringify({ answers }),
  });
}
