import { z } from "zod";

const envelope = z.object({
  run_id: z.string().min(1),
  status: z.enum(["ready", "omitted", "failed"]),
  reason_code: z.string().optional(),
});

const component = z.object({
  role: z.enum([
    "subject", "predicate", "object", "predicative", "attributive",
    "adverbial", "complement", "appositive", "connector",
  ]),
  start: z.number().int(),
  end: z.number().int(),
  text_quote: z.string(),
  explanation: z.string(),
});

const translationReview = z.object({
  summary: z.string(),
  strengths: z.array(z.string()),
  issues: z.array(z.object({
    kind: z.enum(["word_meaning", "scope", "logic", "omission", "tone", "structure"]),
    source_quote: z.string(),
    learner_excerpt: z.string().nullish(),
    explanation: z.string(),
    suggestion: z.string(),
  }).transform((issue) => ({ ...issue, learner_excerpt: issue.learner_excerpt ?? null }))),
});

const updateSchema = z.discriminatedUnion("module", [
  envelope.extend({
    module: z.literal("reference"),
    result: z.object({ translation: z.string().min(1) }).optional(),
  }),
  envelope.extend({
    module: z.literal("components"),
    result: z.object({
      sentence_components: z.array(component),
      component_map_status: z.enum(["not_requested", "complete", "omitted"]).optional(),
    }).optional(),
  }),
  envelope.extend({
    module: z.literal("translation"),
    result: z.object({
      translation: z.string().nullable(),
      translation_review: translationReview.nullish(),
    }).optional(),
  }),
  envelope.extend({
    module: z.literal("teaching"),
    result: z.object({
      agent_plan: z.object({ skill_id: z.string() }).nullable(),
    }).optional(),
  }),
]);

export type IntensiveModuleUpdate = z.output<typeof updateSchema>;

export function readIntensiveModuleUpdate(value: unknown): IntensiveModuleUpdate | null {
  const update = updateSchema.safeParse(value);
  return update.success && (update.data.status !== "ready" || update.data.result)
    ? update.data
    : null;
}
