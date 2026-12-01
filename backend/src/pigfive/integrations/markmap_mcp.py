"""Call the local Markmap server over MCP stdio and read its offline preview."""

import asyncio
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError

MARKMAP_SERVER_ID = "markmap"
MARKMAP_MCP_TOOL = "markdown_to_mindmap"
MARKMAP_POLICY_KEY = f"mcp.{MARKMAP_SERVER_ID}.{MARKMAP_MCP_TOOL}"
_RENDER_SLOTS = asyncio.Semaphore(2)
_MAX_PREVIEW_CHARS = 1_000_000
_PREVIEW_POLICY = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; base-uri 'none'; form-action 'none'\">"
)
_PREVIEW_LAYOUT = """
<style media="screen">
html, body { block-size: 100%; overflow: hidden; }
body {
  display: grid;
  grid-template: "canvas canvas" minmax(0, 1fr) "export navigation" auto / minmax(0, 1fr) auto;
  gap: 0.375rem;
  box-sizing: border-box;
  padding: 0.5rem;
  background: white;
  font-family: system-ui, sans-serif;
}
#mindmap { grid-area: canvas; inline-size: 100%; block-size: 100%; min-inline-size: 0; }
.mm-export-toolbar {
  grid-area: export;
  position: static;
  transform: none;
  flex-wrap: wrap;
  gap: 0.375rem;
  padding: 0;
  background: transparent;
  box-shadow: none;
}
.mm-export-toolbar .mm-export-btn {
  padding: 0.35rem 0.5rem;
  border: 1px solid #cbd5e1;
  border-radius: 0.375rem;
  background: #f6f8fa;
  color: #23384d;
  font: 500 0.75rem/1.4 system-ui, sans-serif;
}
.mm-export-toolbar .mm-export-btn:hover { background: #e5edf5; }
.mm-toolbar {
  grid-area: navigation;
  position: static !important;
  align-self: end;
  justify-self: end;
}
@media (max-width: 36rem) {
  body { grid-template: "canvas" minmax(0, 1fr) "export" auto "navigation" auto / minmax(0, 1fr); }
  .mm-export-toolbar { justify-content: center; }
  .mm-toolbar { justify-self: center; }
}
</style>
<script>
(() => {
  // Fullscreen and pane resizing both change the space available to the graph.
  let fitTimer;
  new ResizeObserver(() => {
    clearTimeout(fitTimer);
    fitTimer = setTimeout(() => window.mm?.fit(), 100);
  }).observe(document.getElementById('mindmap'));
})();
</script>
"""


class MarkmapUnavailable(RuntimeError):
    pass


def markmap_installation_issue(entrypoint: Path) -> str | None:
    if not entrypoint.is_file():
        return "markmap_mcp_not_installed"
    if which("node") is None:
        return "markmap_mcp_node_missing"
    return None


async def render_markmap(markdown: str, *, entrypoint: Path) -> str:
    if issue := markmap_installation_issue(entrypoint):
        raise MarkmapUnavailable(issue)

    try:
        async with asyncio.timeout(8), _RENDER_SLOTS:
            with TemporaryDirectory(prefix="pigfive-markmap-") as directory:
                parameters = StdioServerParameters(
                    command="node",
                    args=[
                        str(entrypoint.resolve()),
                        "--output",
                        directory,
                        "--open",
                        "never",
                        "--return-mode",
                        "path",
                        "--offline",
                    ],
                    cwd=directory,
                )
                async with (
                    stdio_client(parameters) as (reader, writer),
                    ClientSession(reader, writer) as session,
                ):
                    await session.initialize()
                    result = await session.call_tool(
                        MARKMAP_MCP_TOOL,
                        {"markdown": markdown, "filename": "markmap-sentence", "format": "html"},
                    )
                if result.isError:
                    raise MarkmapUnavailable("markmap_mcp_tool_failed")
                # The tool writes this fixed filename into the private directory supplied above.
                with (Path(directory) / "markmap-sentence.html").open(encoding="utf-8") as preview:
                    html = preview.read(_MAX_PREVIEW_CHARS + 1)
    except (TimeoutError, OSError, UnicodeError, McpError, ExceptionGroup) as exc:
        raise MarkmapUnavailable("markmap_mcp_transport_failed") from exc

    if (
        len(html) > _MAX_PREVIEW_CHARS
        or not html.startswith("<!DOCTYPE html>")
        or "<head>" not in html
        or 'id="mindmap"' not in html
        or "</body>" not in html
    ):
        raise MarkmapUnavailable("markmap_mcp_preview_invalid")
    return (
        html.replace("<html>", '<html lang="zh-CN">', 1)
        .replace("<head>", f"<head>{_PREVIEW_POLICY}", 1)
        .replace("<title>Markmap</title>", "<title>句子知识笔记思维导图</title>", 1)
        .replace("</body>", f"{_PREVIEW_LAYOUT}</body>", 1)
    )
