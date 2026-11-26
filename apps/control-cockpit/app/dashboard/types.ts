export type SearchParams = Record<string, string | string[] | undefined>;

export type JobKind = "material" | "assessment" | "obsidian" | "outbox";
export type InvocationKind = "model" | "tool" | "audit";
export type AgentSection = "tools" | "prompts" | "skills";

export type Overview = {
  status: "ready";
  checked_at: string;
  users: {
    total: number;
    registered: number;
    experience: number;
    guest: number;
    active_sessions: number;
  };
  model_usage_24h: { events: number; tokens: number };
  job_counts: Array<{ kind: JobKind; status: string; count: number }>;
};

export type Page<T> = {
  items: T[];
  total: number;
  offset: number;
  limit: number;
};

export type User = {
  learner_id: string;
  nickname: string | null;
  account_type: string;
  created_at: string;
  active_sessions: number;
};

export type Job = {
  job_id: string;
  kind: JobKind;
  status: string;
  attempt_count: number;
  created_at: string;
  completed_at: string | null;
};

export type AgentTool = {
  name: string;
  version: string;
  kind: string;
  risk_level: string;
  enabled: boolean;
  policy_version: number;
  required_permission_scopes: string[];
};

export type AgentPrompt = {
  prompt_id: string;
  prompt_version: string;
  owner: string;
  purpose: string;
  source: string;
  variables: string[];
};

export type AgentSkill = {
  skill_id: string;
  version: string;
  name: string;
  description: string;
  applicable_stages: string[];
  allowed_tools: string[];
  evidence_status: string;
};

export type AgentCatalog = {
  model_adapter: string;
  remote_model_calls: boolean;
  langfuse_enabled: boolean;
  assessment_execution_mode: string;
  tools: AgentTool[];
  prompts: AgentPrompt[];
  skills: AgentSkill[];
};

export type Invocation = {
  id: string;
  name: string;
  status: string | null;
  workflow_run_id: string | null;
  created_at: string;
  provider: string | null;
  model: string | null;
  total_tokens: number | null;
  cost_usd: string | null;
  actor_type: string | null;
  target_id: string | null;
};
