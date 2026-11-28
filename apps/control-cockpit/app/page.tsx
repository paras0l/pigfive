import { login } from "./actions";
import { controlToken, hasControlSession } from "./control-auth";
import Dashboard from "./dashboard";

type SearchParams = Record<string, string | string[] | undefined>;

export default async function Home({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  if (await hasControlSession()) return <Dashboard searchParams={params} />;

  const configured = Boolean(controlToken());
  const rejected = configured && params.notice === "invalid-key";

  return (
    <main className="login-screen">
      <section className="login-card" aria-labelledby="login-heading">
        <div className="login-brand"><span aria-hidden="true" className="control-brand-mark">P</span>PigEnglish</div>
        <h1 id="login-heading">开发者控制舱</h1>
        {configured ? (
          <form className="login-form" action={login} aria-labelledby="login-heading">
            <label className="pigfive-floating-field" htmlFor="token">
              <span className="floating-label">控制舱密钥</span>
              <input
                id="token"
                name="token"
                type="password"
                placeholder=" "
                autoComplete="current-password"
                enterKeyHint="go"
                required
                maxLength={128}
                aria-invalid={rejected || undefined}
                aria-describedby={rejected ? "login-feedback" : undefined}
              />
            </label>
            {rejected ? <p id="login-feedback" className="login-error" role="alert">密钥无效，请重新输入。</p> : null}
            <button type="submit">登录控制舱</button>
          </form>
        ) : (
          <p className="login-notice">配置 <code>PIGFIVE_CONTROL_TOKEN</code> 并重启服务后即可登录。</p>
        )}
      </section>
    </main>
  );
}
