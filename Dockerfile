# syntax=docker/dockerfile:1
ARG NODE_IMAGE=node:24.14.0-bookworm-slim
ARG PYTHON_IMAGE=python:3.13-slim-bookworm

FROM ${NODE_IMAGE} AS node-runtime

FROM node-runtime AS frontend-dependencies
ENV PNPM_HOME=/pnpm \
    NEXT_TELEMETRY_DISABLED=1
ENV PATH="${PNPM_HOME}:${PATH}"
WORKDIR /workspace
RUN corepack enable && corepack prepare pnpm@11.9.0 --activate
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json ./apps/web/package.json
COPY apps/control-cockpit/package.json ./apps/control-cockpit/package.json
RUN --mount=type=cache,id=pigfive-pnpm,target=/pnpm/store,sharing=locked \
    pnpm install --frozen-lockfile --store-dir /pnpm/store --fetch-timeout=600000 --fetch-retries=5

FROM frontend-dependencies AS markmap-dependencies
RUN --mount=type=cache,id=pigfive-pnpm,target=/pnpm/store,sharing=locked \
    pnpm --filter pigfive deploy --prod --legacy /markmap --store-dir /pnpm/store

FROM ${PYTHON_IMAGE} AS python-build
ENV UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300
WORKDIR /app
RUN pip install --no-cache-dir --timeout=120 uv==0.11.3
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,id=pigfive-uv,target=/root/.cache/uv,sharing=locked \
    uv sync --frozen --no-dev --no-install-project
COPY backend ./backend
RUN --mount=type=cache,id=pigfive-uv,target=/root/.cache/uv,sharing=locked \
    uv sync --frozen --no-dev --no-editable

FROM ${PYTHON_IMAGE} AS backend
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}" \
    PIGFIVE_MARKMAP_MCP_ENTRYPOINT=/opt/markmap/node_modules/@jinzcdev/markmap-mcp-server/build/index.js
WORKDIR /app
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=markmap-dependencies /markmap/node_modules /opt/markmap/node_modules
COPY --from=python-build /app/.venv ./.venv
RUN node --version && test -f "$PIGFIVE_MARKMAP_MCP_ENTRYPOINT"
USER 10001:10001
EXPOSE 8105
CMD ["uvicorn", "pigfive.entrypoints.api.main:app", "--host", "0.0.0.0", "--port", "8105"]

FROM frontend-dependencies AS web-build
ENV PIGFIVE_STANDALONE_BUILD=1
COPY tsconfig.base.json ./
COPY integrations/obsidian/manifest.json ./integrations/obsidian/manifest.json
COPY shared ./shared
COPY apps/web ./apps/web
RUN pnpm --filter @pigfive/web build

FROM node-runtime AS web
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
WORKDIR /app/apps/web
COPY --from=web-build --chown=node:node /workspace/apps/web/.next/standalone /app
COPY --from=web-build --chown=node:node /workspace/apps/web/.next/static ./.next/static
COPY --from=web-build --chown=node:node /workspace/apps/web/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]

FROM frontend-dependencies AS control-build
ENV PIGFIVE_STANDALONE_BUILD=1
COPY tsconfig.base.json ./
COPY shared ./shared
COPY apps/control-cockpit ./apps/control-cockpit
RUN pnpm --filter @pigfive/control-cockpit build

FROM node-runtime AS control
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
WORKDIR /app/apps/control-cockpit
COPY --from=control-build --chown=node:node /workspace/apps/control-cockpit/.next/standalone /app
COPY --from=control-build --chown=node:node /workspace/apps/control-cockpit/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
