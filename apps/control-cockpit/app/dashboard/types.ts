export type SearchParams = Record<string, string | string[] | undefined>;

export type JobKind = "material" | "assessment" | "obsidian" | "outbox";
export type InvocationKind = "model" | "tool" | "audit";
export type AgentSection = "models" | "tools" | "prompts" | "skills";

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

export type LangfuseLinks = {
  langfuse_dashboard_url?: string | null;
  langfuse_traces_url?: string | null;
};

export type InvocationPage = Page<Invocation> & LangfuseLinks;

export type Outcomes = {
  succeeded: number;
  failed: number;
  success_rate: number | null;
};

export type Statistics = {
  checked_at: string;
  materials: Outcomes & {
    pending: number;
    failures: {
      stage: string;
      count: number;
      causes: { reason: string; count: number; terminal: number; retry: number; repair: number }[];
    }[];
  };
  intensive_reading: Outcomes & {
    initial: Outcomes;
    follow_up: Outcomes;
    skills: { skill_id: string | null; name: string | null; count: number }[];
    failures: { reason: string; count: number }[];
    optional_details?: {
      kind: "knowledge_cards" | "grammar_points";
      mode: "eager" | "deferred";
      offered: number;
      opened: number;
      open_rate: number;
    }[];
  };
};

export type User = {
  learner_id: string;
  nickname: string | null;
  account_type: string;
  created_at: string;
  active_sessions: number;
};

export type UserUsage = Pick<User, "learner_id" | "nickname" | "account_type"> & {
  used_tokens: number;
  remaining_tokens: number;
  token_limit: number;
  default_token_limit: number;
  token_limit_override: number | null;
  reset_at: string | null;
};

export type Job = {
  job_id: string;
  kind: JobKind;
  status: string;
  attempt_count: number;
  created_at: string;
  completed_at: string | null;
};

export type JobDetail = Job & {
  checked_at: string;
  learner_id: string | null;
  stage: string | null;
  runtime_kind: string | null;
  claimed_by: string | null;
  lease_expires_at: string | null;
  next_attempt_at: string | null;
  started_at: string | null;
  updated_at: string | null;
  max_attempts: number | null;
  error_code: string | null;
  trigger: string | null;
  reference_id: string | null;
  outcome: string | null;
  events: {
    event_id: string;
    name: string;
    occurred_at: string;
    stage: string | null;
    attempt: number | null;
    result: string | null;
    reason_code: string | null;
  }[];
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

export type McpServer = {
  server_id: string;
  name: string;
  transport: string;
  tool: string;
  policy_key: string;
  enabled: boolean;
  policy_version: number;
  installation_issue: string | null;
  recent_invocations: { invocation_id: string; occurred_at: string; reason: string }[];
};

export type McpTestResult = { ok: boolean; reason: string | null; elapsed_ms: number };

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

export type ModelProvider = "environment" | "deterministic_fixture" | "ollama" | "deepseek" | "longcat";

export type ModelConfigIssue = "api_key_required" | "remote_model_calls_disabled" | "fixture_disabled";

export type ModelConfig = {
  provider: ModelProvider;
  model: string | null;
  version: number;
  active_model: string | null;
  issue: ModelConfigIssue | null;
  providers: {
    provider: ModelProvider;
    default_model: string | null;
    api_key_configured: boolean | null;
    issue: ModelConfigIssue | null;
  }[];
};

export type ModelConnectionTest = { ok: boolean; reason: string | null; elapsed_ms: number };

export type AgentCatalog = LangfuseLinks & {
  model_adapter: string;
  language_model: ModelConfig;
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
