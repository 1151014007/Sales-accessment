# 运维说明（operations）

## 拓扑与端口

| 组件 | 位置 | 端口 | 说明 |
| --- | --- | --- | --- |
| PostgreSQL 17 + pgvector | 容器 `ecommerce-sales-training-db-1` | 127.0.0.1:15437 | 独立卷 `ecommerce-sales-training_training-db`；initdb 自动建 `sales_training_test` 并在两库启用 `vector` 扩展 |
| API (FastAPI/uvicorn) | 容器 `ecommerce-sales-training-api-1` 或宿主进程 | 127.0.0.1:18006 | 启动时自动 `alembic upgrade head` + `scripts.bootstrap`（容器 CMD） |
| worker | 容器 `ecommerce-sales-training-worker-1` 或宿主进程 | — | `python -m app.jobs.worker`（`--drain` 处理完队列退出），单并发轮询 SQL 任务队列 |
| Web (nginx/Vite) | 容器 `ecommerce-sales-training-web-1` 或 `npm run dev` | 127.0.0.1:18086 | nginx 反代 `/api`、`/health` 到 api:8000 |

Compose 项目名 `ecommerce-sales-training`；所有端口只绑定 127.0.0.1；与其他项目容器/卷/数据库完全隔离。

## 日常操作

```bash
docker compose up -d            # 启动全栈（db→api(迁移+bootstrap)→worker→web）
docker compose restart api worker web   # 重启应用层（保留 db；restart 全栈会因 db 健康检查失序触发重试日志）
docker compose logs -f api worker
docker compose down             # 停止（保留数据卷）
docker compose down -v          # 停止并删除数据卷（危险：清空数据库）
```

worker 为单并发轮询循环：启动时若数据库尚未就绪会记录连接错误并自动重试，属预期行为；
`python -m app.jobs.worker --drain` 可用于容器化离线集成检查（处理完队列即退出）。
真实 worker 消费链路的零外发验证：`pwsh scripts/verify_worker_docker.ps1`（独立探针库，模型 Key 置空）。

宿主开发模式见 README「快速开始」4B。

## 配置管理

- 唯一私有配置：仓库根 `.env`（Git 忽略）。由 `backend/scripts/configure_local.py` 首次生成：
  随机生成 `POSTGRES_PASSWORD/DATABASE_URL/TEST_DATABASE_URL/SESSION_SECRET/BOOTSTRAP_ADMIN_PASSWORD`；
  按交接文档白名单从素材中心 `.env` **只读**复制 `DASHSCOPE_*`、`ANSWER_MODEL`、`TEXT_EMBEDDING_*`（仅填空字段，不覆盖、不打印值）。
- 重复运行保持原字节；`--check` 为只读检查模式，仅输出字段是否齐备。
- 管理员密码只在 `.env` 的 `BOOTSTRAP_ADMIN_PASSWORD`；演示学员密码在 `.local/accounts.json`（均不入库、不进 Git、不打印到日志）。

## 云调用与预算

- 默认 `CLOUD_ENABLED=false`、`CLOUD_BULK_ENABLED=false`、日调用/日 token 限额 0：所有 AI 入队被明确拒绝（409），前端如实提示，不伪装成功。
- 开启后：每次外部调用先在 `ai_calls` 落 `dispatched` 记录（含稳定 request_key），成功响应先持久化再解析；超时/断连 → `unknown`，任务转 `needs_check`，**绝不自动重发**。
- 已保存响应的失败任务可由管理员 `POST /admin/jobs/{id}/reprocess` 本地重处理（不新增付费调用）。
- 未知调用由管理员在「AI 任务与调用」页人工结算（`not_charged` / `charged_no_result` + ≥12 字依据），写入 `audit_events`，不可改判。
- 真实小样：`uv run python -m scripts.smoke_cloud [--search]`，上限文本 4 / 向量 2 / 搜索 1，账本 `.local/cloud-ledger.json` 跨运行累计，超限拒绝执行。

### 阿里云原生联网搜索

根目录 `.env` 的中文模板已经列出：

```dotenv
WEB_SEARCH_ENABLED=true
WEB_SEARCH_PROVIDER=aliyun
WEB_SEARCH_MODEL=qwen3.8-flash
```

搜索直接复用 `DASHSCOPE_API_KEY`，请求既有 `DASHSCOPE_BASE_URL` 下的 `/responses`；普通问答与出题仍用 `ANSWER_MODEL=qwen3.7-plus`。无需填写 `TAVILY_API_KEY`。若自行切换到 `WEB_SEARCH_PROVIDER=tavily`，才需要 Tavily 的 Key/地址。

`CLOUD_ENABLED=false` 与日次数/token 预算 0 是保留的默认值：配置就绪不等于已允许后台付费任务。实际试用需要显式设置云总开关及日预算，再 `docker compose up -d --force-recreate api worker`；不必开启批量处理。模型/搜索配置变化会使先前排队任务失效，需明确发起新任务。

只验证搜索使用 `uv run python -m scripts.smoke_cloud --only-search`。该命令是用户显式授权的小样入口，可在默认后台云关闭时运行，派发前写持久账本；不重复文本/向量调用，也不重置已消费额度。2026-11-29 搜索小样已使用 1/1，重复运行会被预算拒绝，不应删除账本绕过。

每聊天轮最多发起一次搜索 HTTP 请求；一次 Responses 请求内可能含多次服务商工具调用，不能把 HTTP 次数当成工具计费硬封顶。记录完整 token/工具用量；超时与未知结果不自动重发。只有已完成搜索工具的结构化来源才可展示为引用，最多三条；模型摘要不冒充网页原文。无案例声明、出站脱敏和主管确认边界仍然适用。

官方协议：[Token Plan 内置工具](https://help.aliyun.com/zh/model-studio/token-plan-personal-overview)、[Responses API](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-responses)。

## 数据导入与备份

- 资料导入：管理页上传 AI-DMP 导出 CSV（八列表头，UTF-8/BOM/引号/多行均可）或 JSON（≤10MiB）；预览确认幂等（file_hash）；原始文件存 `.local/imports/`。
- 备份：`uv run python -m scripts.backup backup` → `.local/backups/training-<时间戳>.dump`（pg_dump -Fc）。
- 恢复演练：`uv run python -m scripts.backup restore` → 恢复到全新 `sales_training_restore_test` 库并逐表核对计数；**绝不写回业务库**。

## 测试环境

- 后端测试强制 `TEST_DATABASE_URL` 以 `_test` 结尾（否则立即拒绝），每个测试用例使用独立随机 schema，结束后级联删除。
- 测试基座禁止外部付费 HTTP（仅回环地址放行）；时间边界用 `TestClock` 控制，不给真实账号开后门。
- `scripts/seed_test.py` 可把演示种子灌入 `_test` 库做独立演练。

## 故障排查

| 症状 | 处理 |
| --- | --- |
| api 启动报 “Prepare the independent database…” | `.env` 缺失/不完整：运行 `configure_local.py` 后重启 |
| 组卷/问答一直 queued | worker 未运行（`docker compose ps -a` 查看 worker；宿主模式运行 `python -m app.jobs.worker`；离线集成检查 `pwsh scripts/verify_worker_docker.ps1`） |
| 生成任务 failed(config_changed) | 模型配置变更导致配置哈希不一致：属预期防护，需管理员显式重新发起 |
| needs_check 任务 | 有未知付费结果：核对供应商账单后在管理页人工结算；系统不会自动重发 |
| 检索显示“关键词降级” | 向量 Key 未配置或云关闭：属预期降级，界面如实标注检索模式 |
