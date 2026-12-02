import { controlRequest, ControlApiError } from "../../control-api";
import { hasControlSession } from "../../control-auth";
import { href } from "../../dashboard/format";

const api = "/assessment-pilot";

function returnToPilot(days: string, notice: string) {
  return new Response(null, {
    status: 303,
    headers: { Location: href({ view: "assessment", days, notice }), "Cache-Control": "no-store" },
  });
}

export async function POST(request: Request) {
  const origin = request.headers.get("origin");
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  const sameOrigin = request.headers.get("sec-fetch-site") === "same-origin"
    || (origin && URL.canParse(origin) && new URL(origin).host === host);
  if (!sameOrigin) {
    return new Response(null, { status: 403 });
  }
  if (!(await hasControlSession())) {
    return new Response(null, { status: 303, headers: { Location: "/" } });
  }

  const form = await request.formData().catch(() => null);
  if (!form) return new Response(null, { status: 400 });
  const days = String(form.get("days") ?? "30");
  let path = api;
  let method = "PUT";
  let body: object;
  switch (form.get("operation")) {
    case "settings":
      body = {
        enabled: form.get("enabled") === "true", expected_version: Number(form.get("expected_version")),
      };
      break;
    case "observation": {
      path = `${api}/observations`;
      method = "POST";
      const numerator = form.get("numerator");
      const denominator = form.get("denominator");
      body = {
        request_id: form.get("request_id"), metric: form.get("metric"), kind: form.get("kind"),
        period_from: form.get("period_from"), period_through: form.get("period_through"),
        numerator: numerator ? Number(numerator) : null, denominator: denominator ? Number(denominator) : null,
        note: form.get("note"),
      };
      break;
    }
    case "item": {
      const item = String(form.get("item_id") ?? "");
      if (!/^[a-z0-9_:-]{1,128}$/.test(item)) return returnToPilot(days, "invalid");
      path = `${api}/items/${encodeURIComponent(item)}`;
      body = { enabled: form.get("enabled") === "true", reason: form.get("reason") };
      break;
    }
    default:
      return returnToPilot(days, "invalid");
  }

  try {
    await controlRequest(path, { method, body: JSON.stringify(body) });
  } catch (error) {
    return returnToPilot(days, error instanceof ControlApiError && error.status === 409 ? "conflict" : "invalid");
  }
  return returnToPilot(days, "saved");
}
