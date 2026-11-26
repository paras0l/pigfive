# PigEnglish 开发者控制舱

控制舱由独立的 Next.js 应用提供，默认在本机监听 `127.0.0.1:3106`。它通过 PigEnglish FastAPI 的 `/control` 调用后台接口，使用 PigEnglish 自己的 PostgreSQL 数据库。

## 本地启动

1. 用 `openssl rand -hex 32` 生成密钥，将结果写入仓库根目录 `.env` 的 `PIGFIVE_CONTROL_TOKEN`。密钥可用字符为字母、数字、下划线和连字符，长度为 32 至 128 位。
2. 执行 `pnpm install` 安装控制舱依赖。若数据库尚未运行，执行 `docker compose up -d postgres`。在已有 Python 环境中执行 `uv run pigfive-db` 应用迁移。
3. 启动或重启 `uv run pigfive-api`，使其加载控制舱路由和密钥。运行后台任务时同时启动 `uv run pigfive-worker`。
4. 执行 `pnpm dev:control`，打开 [本机控制舱](http://127.0.0.1:3106) 并输入密钥。可选的 `PIGFIVE_CONTROL_API_URL` 默认值为 `http://127.0.0.1:8105/control`。

可以用 `pnpm build:control` 构建控制舱，再用 `pnpm start:control` 运行。若通过反向代理提供访问，使用 HTTPS 并将 `PIGFIVE_ENV` 设为 `production`，以启用安全会话 Cookie。轮换密钥时重启 API 和控制舱，旧会话随密钥轮换失效。

## 控制舱功能

- **总览**显示账户数、活跃会话、近 24 小时模型用量和各类后台任务状态。
- **用户管理**显示账户类型和会话数，可使指定用户的现有会话失效。操作写入审计记录。
- **运行任务**按材料生成、水平评估、Obsidian 和 Outbox 查看工作状态与尝试次数。
- **Agent**列出运行配置、Tools、Prompts 和 Skills，支持修改已接入策略的 Tool 的启用状态。Prompt 和 Skill 目录可查看。
- **调用审计**提供模型用量、Tool 调用、运行审计和控制舱操作记录。
