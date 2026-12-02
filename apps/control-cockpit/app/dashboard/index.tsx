import Link from "next/link";
import { Suspense } from "react";
import { CaretRightIcon } from "@phosphor-icons/react/dist/ssr/CaretRight";
import { ChartBarIcon } from "@phosphor-icons/react/dist/ssr/ChartBar";
import { FingerprintIcon } from "@phosphor-icons/react/dist/ssr/Fingerprint";
import { ListMagnifyingGlassIcon } from "@phosphor-icons/react/dist/ssr/ListMagnifyingGlass";
import { PlugIcon } from "@phosphor-icons/react/dist/ssr/Plug";
import { QueueIcon } from "@phosphor-icons/react/dist/ssr/Queue";
import { ShieldCheckIcon } from "@phosphor-icons/react/dist/ssr/ShieldCheck";
import { SignOutIcon } from "@phosphor-icons/react/dist/ssr/SignOut";
import { SlidersHorizontalIcon } from "@phosphor-icons/react/dist/ssr/SlidersHorizontal";
import { SquaresFourIcon } from "@phosphor-icons/react/dist/ssr/SquaresFour";
import { UsersIcon } from "@phosphor-icons/react/dist/ssr/Users";

import { logout } from "../actions";
import { controlGet, ControlApiError } from "../control-api";
import { AgentView } from "./agent";
import { href, isJobKind, isLearnerId, offsetParam, param, userFilters } from "./format";
import { JobDetailView, JobsView } from "./jobs";
import { AssessmentPilotView } from "./learner-assessment/panel";
import type { AssessmentPilot } from "./learner-assessment/types";
import { McpView } from "./mcp";
import { InvocationsView, UsersView } from "./operations";
import { OverviewView } from "./overview";
import { RefreshButton } from "./refresh-button";
import { StatisticsView } from "./statistics";
import { UserUsageUnavailable, UserUsageView } from "./user-usage";
import type { AgentCatalog, AgentSection, InvocationKind, InvocationPage, Job, JobDetail, McpServer, Overview, Page, SearchParams, Statistics, User, UserUsage } from "./types";
import "./dashboard.css";
import "./analytics.css";

const views = [
  { key: "overview", label: "总览", title: "运行总览", group: "数据分析", icon: SquaresFourIcon },
  { key: "statistics", label: "业务统计", title: "业务统计", group: "数据分析", icon: ChartBarIcon },
  { key: "assessment", label: "学习者评估", title: "学习者评估", group: "数据分析", icon: FingerprintIcon },
  { key: "users", label: "用户管理", title: "用户管理", group: "运营管理", icon: UsersIcon },
  { key: "jobs", label: "运行任务", title: "后台任务", group: "运营管理", icon: QueueIcon },
  { key: "agent", label: "Agent 配置", title: "Agent 配置", group: "开发工具", icon: SlidersHorizontalIcon },
  { key: "mcp", label: "MCP 管理", title: "MCP 管理", group: "开发工具", icon: PlugIcon },
  { key: "invocations", label: "调用审计", title: "调用审计", group: "开发工具", icon: ListMagnifyingGlassIcon },
] as const;
const groups = Array.from(new Set(views.map((view) => view.group)));

type View = (typeof views)[number]["key"];

export default function Dashboard({ searchParams }: { searchParams: SearchParams }) {
  const selected = views.find((view) => view.key === param(searchParams, "view")) ?? views[0];
  const contentKey = JSON.stringify([selected.key, param(searchParams, "kind"), param(searchParams, "section"),
    param(searchParams, "learner_id"), param(searchParams, "job_kind"), param(searchParams, "job_id"),
    offsetParam(searchParams), selected.key === "users" && userFilters(searchParams), param(searchParams, "days")]);

  return (
    <div className="control-shell">
      <a href="#control-main" className="control-skip">跳至主要内容</a>
      <aside className="control-sidebar">
        <Link className="control-brand" href="/" prefetch={false}>
          <span className="control-brand-mark" aria-hidden="true">P</span>
          <span><strong>PigEnglish</strong><span>开发者控制舱</span></span>
        </Link>
        <nav className="control-nav" aria-label="控制舱功能">
          {groups.map((group) => (
            <div className="control-nav-group" key={group}>
              <p>{group}</p>
              {views.filter((view) => view.group === group).map((view) => (
                <Link key={view.key} href={view.key === "overview" ? "/" : href({ view: view.key })}
                  prefetch={false} aria-current={view.key === selected.key ? "page" : undefined}>
                  <view.icon size={19} aria-hidden="true" />{view.label}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <form className="control-logout" action={logout}>
          <button type="submit"><SignOutIcon size={18} aria-hidden="true" />退出控制舱</button>
        </form>
      </aside>
      <div className="control-workspace">
        <header className="control-toolbar">
          <div className="control-crumb"><FingerprintIcon size={19} aria-hidden="true" />
            <Link href="/" prefetch={false}>开发者控制舱</Link>
            <CaretRightIcon size={12} aria-hidden="true" /><span>{selected.group}</span>
          </div>
          <span className="control-session"><ShieldCheckIcon size={17} aria-hidden="true" />已验证会话</span>
        </header>
        <main className="control-main" id="control-main" tabIndex={-1}>
          <div className="control-header"><h1>{selected.title}</h1><RefreshButton searchParams={searchParams} /></div>
          <Suspense key={contentKey} fallback={<p className="control-panel control-loading" role="status">正在读取数据…</p>}>
            <DashboardContent view={selected.key} params={searchParams} />
          </Suspense>
        </main>
      </div>
    </div>
  );
}

async function DashboardContent({ view, params }: { view: View; params: SearchParams }) {
  const result = await readView(view, params).catch((reason: unknown) => ({ view: "error" as const, reason }));
  const notice = param(params, "notice");

  switch (result.view) {
    case "statistics":
      return <StatisticsView data={result.data} />;
    case "assessment":
      return <AssessmentPilotView data={result.data} notice={notice} />;
    case "users":
      return <UsersView page={result.page} filters={result.filters} notice={notice} revoked={param(params, "revoked")} />;
    case "user-usage":
      return <UserUsageView usage={result.usage} offset={result.offset} filters={result.filters} notice={notice} />;
    case "user-usage-unavailable":
      return <UserUsageUnavailable offset={result.offset} filters={result.filters} message={result.message} />;
    case "jobs":
      return <JobsView page={result.page} kind={result.kind} />;
    case "job-detail":
      return <JobDetailView job={result.job} offset={result.offset} kind={result.kind} />;
    case "agent":
      return <AgentView catalog={result.catalog} section={result.section} notice={notice}
        reason={param(params, "reason")} elapsed={param(params, "elapsed")} />;
    case "mcp":
      return <McpView servers={result.servers} notice={notice} reason={param(params, "reason")} elapsed={param(params, "elapsed")} />;
    case "invocations":
      return <InvocationsView page={result.page} kind={result.kind} />;
    case "overview":
      return <OverviewView data={result.data} />;
    case "error":
      return <DashboardError reason={result.reason} />;
  }
}

async function readView(view: View, params: SearchParams) {
  const offset = offsetParam(params);
  const rawKind = param(params, "kind");

  switch (view) {
    case "statistics": {
      const data = await controlGet<Statistics>("/statistics");
      return { view, data } as const;
    }
    case "assessment": {
      const rawDays = param(params, "days");
      const days = rawDays === "7" || rawDays === "90" ? rawDays : "30";
      const data = await controlGet<AssessmentPilot>(`/assessment-pilot?days=${days}`);
      return { view, data } as const;
    }
    case "users": {
      const learnerId = param(params, "learner_id");
      const filters = userFilters(params);
      if (learnerId !== undefined) {
        if (!isLearnerId(learnerId)) {
          return { view: "user-usage-unavailable", offset, filters, message: "请输入有效的账户 ID。" } as const;
        }
        try {
          const usage = await controlGet<UserUsage>(`/users/${encodeURIComponent(learnerId)}/usage`);
          return { view: "user-usage", offset, filters, usage } as const;
        } catch (reason) {
          if (!(reason instanceof ControlApiError) || reason.status !== 404) throw reason;
          return { view: "user-usage-unavailable", offset, filters, message: "未找到该账户，请核对账户 ID。" } as const;
        }
      }
      const query = new URLSearchParams({ ...filters, offset: String(offset) });
      const page = await controlGet<Page<User>>(`/users?${query}`);
      return { view, page, filters } as const;
    }
    case "jobs": {
      const kind = isJobKind(rawKind) ? rawKind : undefined;
      const jobKind = param(params, "job_kind");
      const jobId = param(params, "job_id");
      if (jobId !== undefined || jobKind !== undefined) {
        let job: JobDetail | null = null;
        if (isJobKind(jobKind) && jobId && /^[A-Za-z0-9_-]{1,128}$/.test(jobId)) {
          try {
            job = await controlGet<JobDetail>(`/jobs/${jobKind}/${encodeURIComponent(jobId)}`);
          } catch (reason) {
            if (!(reason instanceof ControlApiError) || reason.status !== 404) throw reason;
          }
        }
        return { view: "job-detail", job, offset, kind } as const;
      }
      const page = await controlGet<Page<Job>>(`/jobs?offset=${offset}${kind ? `&kind=${kind}` : ""}`);
      return { view, page, kind } as const;
    }
    case "agent": {
      const rawSection = param(params, "section");
      const section: AgentSection = rawSection === "models" || rawSection === "prompts" || rawSection === "skills"
        ? rawSection : "tools";
      const catalog = await controlGet<AgentCatalog>("/agent");
      return { view, catalog, section } as const;
    }
    case "mcp": {
      const servers = await controlGet<McpServer[]>("/mcp");
      return { view, servers } as const;
    }
    case "invocations": {
      const kind: InvocationKind = rawKind === "tool" || rawKind === "audit" ? rawKind : "model";
      const page = await controlGet<InvocationPage>(`/invocations?offset=${offset}&kind=${kind}`);
      return { view, page, kind } as const;
    }
    case "overview": {
      const data = await controlGet<Overview>("/overview");
      return { view, data } as const;
    }
  }
}

function DashboardError({ reason }: { reason: unknown }) {
  const rejected = reason instanceof ControlApiError && reason.status === 401;
  const unavailable = reason instanceof ControlApiError && reason.code === "control_api_unreachable";
  let message = "读取数据时发生错误，请刷新后重试。";

  if (rejected) message = "控制 API 拒绝了访问请求。请核对 API 与控制舱的密钥配置。";
  if (unavailable) message = "无法连接控制 API。请检查 PigEnglish API 服务，再刷新数据。";

  return (
    <section className="control-panel control-error-panel" role="alert">
      <h2>控制舱数据暂不可用</h2>
      <p>{message}</p>
    </section>
  );
}
