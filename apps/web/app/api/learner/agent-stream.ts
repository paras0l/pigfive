import type { AnnotationAnalysisView } from "../../../src/shared/api/contracts";
import { publicErrorBody } from "../../../src/shared/api/api-client";
import { createIntensiveSurface } from "../../../src/features/reading/intensive-reading-surface";
import {
  AG_UI_CONTENT_TYPE,
  EventType,
  INTENSIVE_SURFACE_EVENT,
  UNAVAILABLE_AGENT_RUN,
  type LearnerAgentEvent,
} from "../../../src/shared/api/learner-agent-protocol";

// Leave room for the API's capped tool execution and its final response.
export const AGENT_TIMEOUT_MS = 305_000;
// A constrained provider can run both modules and one repair in sequence.
const INTENSIVE_AGENT_TIMEOUT_MS = 3 * AGENT_TIMEOUT_MS;

export function requestsIntensiveSurface(body: string | undefined): boolean {
  if (!body) return false;
  try {
    const input = JSON.parse(body);
    return input?.analysis_mode === "intensive_reading" && input.follow_up == null;
  } catch {
    return false;
  }
}

export function requestsIntensiveModules(body: string | undefined): boolean {
  try {
    return body !== undefined && JSON.parse(body)?.delivery === "modules";
  } catch {
    return false;
  }
}

interface AgentStreamRequest {
  threadId: string;
  requestSignal: AbortSignal;
  upstream: (signal: AbortSignal) => Promise<Response>;
  intensiveAnalysis: boolean;
}

export async function forwardIntensiveAgentRun(options: AgentStreamRequest): Promise<Response> {
  const abort = new AbortController();
  const signal = AbortSignal.any([
    options.requestSignal,
    abort.signal,
    AbortSignal.timeout(INTENSIVE_AGENT_TIMEOUT_MS),
  ]);
  const response = await options.upstream(signal).catch(() => null);
  if (
    response?.ok &&
    response.headers.get("content-type")?.split(";")[0] === AG_UI_CONTENT_TYPE
  ) {
    return new Response(response.body, { headers: agentStreamHeaders() });
  }
  return streamLearnerAgentRun({
    ...options,
    upstream: async (fallbackSignal) => {
      if (!response) throw new Error("Learner API unreachable");
      fallbackSignal.addEventListener("abort", () => abort.abort(fallbackSignal.reason), {
        once: true,
      });
      return response;
    },
  });
}

export function streamLearnerAgentRun({
  threadId,
  requestSignal,
  upstream,
  intensiveAnalysis,
}: AgentStreamRequest): Response {
  const runId = crypto.randomUUID();
  const abort = new AbortController();
  const signal = AbortSignal.any([
    requestSignal,
    abort.signal,
    AbortSignal.timeout(AGENT_TIMEOUT_MS),
  ]);
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encode({ type: EventType.RUN_STARTED, threadId, runId }));
    },
    async pull(controller) {
      try {
        const response = await upstream(signal);
        if (!response.ok) {
          const body = publicErrorBody(await response.json().catch(() => null));
          if (!abort.signal.aborted) {
            controller.enqueue(
              encode({
                type: EventType.RUN_ERROR,
                message: "学习 Agent 请求未完成。",
                code: body.code,
                metadata: { httpStatus: response.status, publicError: body },
              }),
            );
          }
          return;
        }

        const result: unknown = await response.json();
        if (abort.signal.aborted) return;
        signal.throwIfAborted();
        if (!result || typeof result !== "object" || Array.isArray(result)) {
          throw new TypeError("Expected an object from the learner API");
        }
        controller.enqueue(encode({ type: EventType.STATE_SNAPSHOT, snapshot: { result } }));
        if (
          intensiveAnalysis &&
          "agent_plan" in result &&
          result.agent_plan &&
          "analysis_id" in result &&
          typeof result.analysis_id === "string"
        ) {
          controller.enqueue(
            encode({
              type: EventType.CUSTOM,
              name: INTENSIVE_SURFACE_EVENT,
              value: createIntensiveSurface(result as AnnotationAnalysisView),
            }),
          );
        }
        controller.enqueue(encode({ type: EventType.RUN_FINISHED, threadId, runId }));
      } catch {
        if (!abort.signal.aborted) {
          controller.enqueue(
            encode({
              type: EventType.RUN_ERROR,
              message: "学习 Agent 暂时不可用。",
              code: UNAVAILABLE_AGENT_RUN.code,
              metadata: { httpStatus: 503, publicError: UNAVAILABLE_AGENT_RUN },
            }),
          );
        }
      } finally {
        if (!abort.signal.aborted) controller.close();
      }
    },
    cancel(reason) {
      abort.abort(reason);
    },
  });

  function encode(event: LearnerAgentEvent) {
    return encoder.encode(`data: ${JSON.stringify(event)}\n\n`);
  }

  return new Response(stream, { headers: agentStreamHeaders() });
}

function agentStreamHeaders(): HeadersInit {
  return {
    "Content-Type": `${AG_UI_CONTENT_TYPE}; charset=utf-8`,
    "Cache-Control": "no-cache, no-store, no-transform",
    "X-Accel-Buffering": "no",
    Vary: "Accept",
  };
}
