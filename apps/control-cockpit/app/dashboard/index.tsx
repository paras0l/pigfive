import Link from "next/link";
import { Suspense } from "react";

import { logout } from "../actions";
import { controlGet, ControlApiError } from "../control-api";
import { AgentView } from "./agent";
import { href, jobLabels, offsetParam, param } from "./format";
import { InvocationsView, JobsView, UsersView } from "./operations";
import { OverviewView } from "./overview";
import { RefreshButton } from "./refresh-button";
import type { AgentCatalog, AgentSection, Invocation, InvocationKind, Job, JobKind, Overview, Page, SearchParams, User } from "./types";
import "./dashboard.css";

const views = [
  { key: "overview", label: "总览", title: "运行总览" },
  { key: "users", label: "用户管理", title: "用户管理" },
  { key: "jobs", label: "运行任务", title: "后台任务" },
  { key: "agent", label: "Agent 配置", title: "Agent 配置" },
  { key: "invocations", label: "调用审计", title: "调用审计" },
] as const;

type View = (typeof views)[number]["key"];

export default function Dashboard({ searchParams }: { searchParams: SearchParams }) {
  const selected = views.find((view) => view.key === param(searchParams, "view")) ?? views[0];
  const contentKey = [selected.key, param(searchParams, "kind"), param(searchParams, "section"), offsetParam(searchParams)].join(":");

  return (
    <div className="control-shell">
      <a href="#control-main" className="control-skip">跳至主要内容</a>
      <aside className="control-sidebar">
        <Link className="control-brand" href="/" prefetch={false}>
          <span className="control-brand-mark" aria-hidden="true">P</span>
          <span><strong>PigEnglish</strong><span>开发者控制舱</span></span>
        </Link>
        <nav className="control-nav" aria-label="控制舱功能">
          {views.map((view) => (
            <Link
              key={view.key}
              href={view.key === "overview" ? "/" : href({ view: view.key })}
              prefetch={false}
              aria-current={view.key === selected.key ? "page" : undefined}
            >
              {view.label}
            </Link>
          ))}
        </nav>
        <form className="control-logout" action={logout}><button type="submit">退出控制舱</button></form>
      </aside>
      <main className="control-main" id="control-main" tabIndex={-1}>
        <header className="control-header">
          <h1>{selected.title}</h1>
          <RefreshButton />
        </header>
        <Suspense key={contentKey} fallback={<p className="control-panel control-loading" role="status">正在读取数据…</p>}>
          <DashboardContent view={selected.key} params={searchParams} />
        </Suspense>
      </main>
    </div>
  );
}

async function DashboardContent({ view, params }: { view: View; params: SearchParams }) {
  const result = await readView(view, params).catch((reason: unknown) => ({ view: "error" as const, reason }));
  const notice = param(params, "notice");

  switch (result.view) {
    case "users":
      return <UsersView page={result.page} notice={notice} revoked={param(params, "revoked")} />;
    case "jobs":
      return <JobsView page={result.page} kind={result.kind} />;
    case "agent":
      return <AgentView catalog={result.catalog} section={result.section} notice={notice} />;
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
    case "users": {
      const page = await controlGet<Page<User>>(`/users?offset=${offset}`);
      return { view, page } as const;
    }
    case "jobs": {
      const kind = rawKind && Object.hasOwn(jobLabels, rawKind) ? rawKind as JobKind : undefined;
      const page = await controlGet<Page<Job>>(`/jobs?offset=${offset}${kind ? `&kind=${kind}` : ""}`);
      return { view, page, kind } as const;
    }
    case "agent": {
      const rawSection = param(params, "section");
      const section: AgentSection = rawSection === "prompts" || rawSection === "skills" ? rawSection : "tools";
      const catalog = await controlGet<AgentCatalog>("/agent");
      return { view, catalog, section } as const;
    }
    case "invocations": {
      const kind: InvocationKind = rawKind === "tool" || rawKind === "audit" ? rawKind : "model";
      const page = await controlGet<Page<Invocation>>(`/invocations?offset=${offset}&kind=${kind}`);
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
