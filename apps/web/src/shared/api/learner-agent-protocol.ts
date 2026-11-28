import { EventType } from "@ag-ui/core";
import type {
  CustomEvent,
  RunErrorEvent,
  RunFinishedEvent,
  RunStartedEvent,
  StateSnapshotEvent,
} from "@ag-ui/core";

export { EventType };

export const AG_UI_CONTENT_TYPE = "text/event-stream";
export const INTENSIVE_SURFACE_EVENT = "binnagent.a2ui.surface";
export const INTENSIVE_MODULE_EVENT = "binnagent.intensive.module";
export const INTENSIVE_MODULE_DELIVERY_ENABLED =
  process.env.NEXT_PUBLIC_INTENSIVE_READING_MODULES !== "0";

export type LearnerAgentEvent =
  RunStartedEvent | RunFinishedEvent | RunErrorEvent | StateSnapshotEvent | CustomEvent;

export const UNAVAILABLE_AGENT_RUN = {
  code: "TEMPORARY_UNAVAILABLE",
  reason: "learner_agent_run_unavailable",
} as const;

export function agentTaskForPath(path: string[]): string | null {
  if (path.length !== 5 || path[0] !== "v1" || path[1] !== "tasks" || !path[2]) return null;
  const endpoint = path.slice(3).join("/");
  switch (endpoint) {
    case "annotations/analyze":
    case "hints/h1":
    case "hints/2":
    case "hints/3":
    case "hints/4":
    case "feedback/priority":
      return path[2];
    default:
      return null;
  }
}
