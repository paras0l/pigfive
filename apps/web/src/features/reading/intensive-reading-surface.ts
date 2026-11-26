import type { AnnotationAnalysisView } from "../../shared/api/contracts";

export const INTENSIVE_READING_CATALOG = "urn:binnagent:catalog:intensive-reading:1";

const catalog = {
  sentence_structure_map: {
    slot: "reference",
    artifacts: ["sentence_components"],
  },
  knowledge_cards: { slot: "insights", artifacts: ["knowledge_cards"] },
  compatible_insights: {
    slot: "insights",
    artifacts: ["grammar_points", "collocations", "familiar_word_senses"],
  },
  self_check: { slot: "insights", artifacts: ["next_check"] },
  degradation_notice: {
    slot: "insights",
    artifacts: [
      "boundary_note",
      "reason_code",
      "component_map_status",
      "component_map_reason_codes",
    ],
  },
  translation_review: {
    slot: "review",
    artifacts: ["translation", "translation_review"],
  },
} as const;

type IntensiveComponentKind = keyof typeof catalog;
type IntensiveSlot = (typeof catalog)[IntensiveComponentKind]["slot"];

export interface IntensiveComponent {
  id: IntensiveComponentKind;
  component: IntensiveComponentKind;
  artifacts: string[];
}

/** The application's A2UI 1.0 catalog accepts one top-level Column and native teaching widgets. */
export interface IntensiveSurfaceMessage {
  version: "1.0";
  createSurface: {
    surfaceId: string;
    catalogId: typeof INTENSIVE_READING_CATALOG;
    components: [
      { id: "root"; component: "Column"; children: IntensiveComponentKind[] },
      ...IntensiveComponent[],
    ];
  };
}

function isCatalogComponent(value: unknown): value is IntensiveComponentKind {
  return typeof value === "string" && Object.hasOwn(catalog, value);
}

function surfaceId(analysisId: string): string {
  return `intensive_${analysisId.replace(/[^a-z0-9_]/gi, "_")}`;
}

function legacyComponents(): IntensiveComponent[] {
  return (Object.keys(catalog) as IntensiveComponentKind[]).map((kind) => ({
    id: kind,
    component: kind,
    artifacts: [...catalog[kind].artifacts],
  }));
}

function plannedComponents(plan: AnnotationAnalysisView["agent_plan"]): IntensiveComponent[] {
  if (plan?.protocol_version !== "1.0.0" || !Array.isArray(plan.ui_components)) {
    return legacyComponents();
  }

  const ordered = plan.ui_components
    .filter((item) => isCatalogComponent(item?.component) && Number.isFinite(item.priority))
    .sort((left, right) => left.priority - right.priority);
  const selected = new Map<IntensiveComponentKind, IntensiveComponent>();
  for (const item of ordered) {
    const kind = item.component;
    if (selected.has(kind)) continue;
    selected.set(kind, {
      id: kind,
      component: kind,
      artifacts: catalog[kind].artifacts.filter(
        (artifact) => Array.isArray(item.artifact_refs) && item.artifact_refs.includes(artifact),
      ),
    });
  }
  return [...selected.values()];
}

export function createIntensiveSurface(
  analysis: Pick<AnnotationAnalysisView, "analysis_id" | "agent_plan">,
): IntensiveSurfaceMessage {
  return intensiveSurface(analysis.analysis_id, plannedComponents(analysis.agent_plan));
}

function intensiveSurface(
  analysisId: string,
  components: IntensiveComponent[],
): IntensiveSurfaceMessage {
  return {
    version: "1.0",
    createSurface: {
      surfaceId: surfaceId(analysisId),
      catalogId: INTENSIVE_READING_CATALOG,
      components: [
        {
          id: "root",
          component: "Column",
          children: components.map(({ id }) => id),
        },
        ...components,
      ],
    },
  };
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function readIntensiveSurface(
  wire: unknown,
  analysisId: string,
): IntensiveSurfaceMessage | null {
  const message = record(wire);
  const surface = record(message?.createSurface);
  if (
    message?.version !== "1.0" ||
    surface?.surfaceId !== surfaceId(analysisId) ||
    surface.catalogId !== INTENSIVE_READING_CATALOG ||
    !Array.isArray(surface.components) ||
    surface.components.length > Object.keys(catalog).length + 1
  ) {
    return null;
  }

  const roots = surface.components.filter((node: unknown) => record(node)?.id === "root");
  const root = record(roots[0]);
  if (roots.length !== 1 || root?.component !== "Column" || !Array.isArray(root.children)) {
    return null;
  }

  const nodes = new Map<IntensiveComponentKind, IntensiveComponent>();
  for (const value of surface.components as unknown[]) {
    const node = record(value);
    if (node?.id === "root") continue;
    const kind = node?.component;
    if (!isCatalogComponent(kind) || node?.id !== kind || nodes.has(kind)) return null;
    const artifacts = node.artifacts;
    if (!Array.isArray(artifacts)) return null;
    nodes.set(kind, {
      id: kind,
      component: kind,
      artifacts: catalog[kind].artifacts.filter((artifact) => artifacts.includes(artifact)),
    });
  }

  const children = root.children as unknown[];
  if (children.length !== nodes.size || new Set(children).size !== children.length) return null;
  const ordered: IntensiveComponent[] = [];
  for (const id of children) {
    const node = isCatalogComponent(id) ? nodes.get(id) : undefined;
    if (!node) return null;
    ordered.push(node);
  }
  return intensiveSurface(analysisId, ordered);
}

export function intensiveComponentsFor(
  analysis: AnnotationAnalysisView,
  wire: unknown,
  slot: IntensiveSlot,
): IntensiveComponent[] {
  const message =
    readIntensiveSurface(wire, analysis.analysis_id) ?? createIntensiveSurface(analysis);
  const [, ...components] = message.createSurface.components;
  return components.filter((node) => catalog[node.component].slot === slot);
}
