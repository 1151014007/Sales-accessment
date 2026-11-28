# 验证记录（2026-11-28，北京时间，Windows 本机）

所有命令均在产品根 `E:/Desktop/dw/github-ready/ecommerce-sales-training-platform` 下执行；
`uv` = `C:/Users/123/.local/bin/uv.exe`，Node = 私有 `node-v24.22.3-win-x64`（npm 缓存 `.local/npm-cache`）。

## 1. 后端（真实 PostgreSQL `sales_training_test` + 每测试随机 schema；禁外部付费 HTTP）

| 命令 | 结果 |
| --- | --- |
| `cd backend && uv run pytest -q` | **111 passed**（约 130s；含 T01-T07 全部行为测试） |
| `uv run ruff check app tests scripts` | All checks passed |
| `uv run alembic upgrade head` | exit 0（0001-0006 全部应用） |
| `uv run alembic check` | No new upgrade operations detected |

测试库守护：`assert_test_database` 强制 `*_test` 后缀；SQLite/业务库直接拒绝（test_auth_config.py）。
时间边界（168h/24h）全部经 `TestClock` 在独立 `_test` 库验证，未改任何真实账号时间。

## 2. 前端

| 命令 | 结果 |
| --- | --- |
| `cd frontend && npm test` | **10 passed**（5 文件：Login/Learning/ExamTaking/Assistant/AdminKnowledge） |
| `npm run build` | `tsc -b && vite build` 成功（dist JS 320.86 kB / gzip 96.17 kB） |

## 3. 浏览器端到端（Playwright，本机 Edge 通道，1440×960）

| 命令 | 结果 |
| --- | --- |
| `pwsh scripts/run-e2e-host.ps1` | **9 passed (54.9s)**；E2E 退出码 0 |

流程覆盖：管理员导入可追溯/题库发布 → 学员逐题反馈（选B错、显示A+解析）/错题本/刷完24题 → 资格（216h/24题）与申请 → 批准+离线 worker 组卷（16+4）→ 核对发卷 → 正式作答（作答前无答案字段）交卷客观 60.00 → 人工评分 4 题（8 分×4）→ 显式裁决 failed → 学员结果页与 24h 补考等待提示 → RAG 问答（internal_case 引用/多轮指代/no_case 固定话术/联网未配置）→ 待补案例标记与管理端列表 → 1280/375 响应式。

说明：E2E 中 AI 任务由 `backend/scripts/e2e_worker.py`（离线确定性替身 Provider）驱动，
产品代码路径（HTTP→DB 任务→worker→校验→状态机）真实；真实模型小样见第 6 节。

截图 14 张（1440×960，含 1280/375 各一张）位于 `docs/screenshots/`，已逐张人工核验：
无 Key、无真实客户身份；业务数字来自真实导入/作答数据。

## 4. Docker（独立 compose 项目 ecommerce-sales-training，独立卷）

| 命令 | 结果 |
| --- | --- |
| `docker compose build` | api/worker/web 三镜像构建成功（exit 0；基础镜像 python:3.12-slim-bookworm、node:24-bookworm-slim、nginx:1.28-alpine，pgvector/pgvector:pg17 复用本地镜像） |
| `docker compose up -d` | db/api healthy、web running；`GET :18006/health/ready` = `{"status":"ready"}`；`GET :18086/` = 200 |
| `docker compose restart` | api 重新 healthy；登录 200；`/learning/progress` completed_count=24（数据持久化） |
| 容器/卷 | `ecommerce-sales-training-db-1/api-1/worker-1/web-1`、卷 `ecommerce-sales-training_training-db`；与其他项目零共用 |

## 5. 备份与恢复演练

| 命令 | 结果 |
| --- | --- |
| `uv run python -m scripts.backup backup` | `.local/backups/training-20261128-213204.dump`（103,552 字节） |
| `uv run python -m scripts.backup restore` | 恢复到全新 `sales_training_restore_test`；users 2/2、knowledge_items 30/30、bank_versions 1/1、question_revisions 24/24、exam_applications 1/1、chat_messages 6/6 全部 [OK]；业务库未修改 |

## 6. 真实云小样（显式执行、账本落盘、限额内）

| 命令 | 结果 |
| --- | --- |
| `uv run python -m scripts.smoke_cloud` | embedding **sent 1 / succeeded 1**（BAAI/bge-m3，1024 维，有限数值）；text **sent 1 / succeeded 1**（qwen3.7-plus，usage total_tokens=42）；search skipped（无 Key） |
| 账本 | `.local/cloud-ledger.json`：text 1/1/0/0，embedding 1/1/0/0，search 0；跨运行累计，超限拒绝执行 |
| 上限对照 | 文本 ≤4、向量 ≤2、搜索 ≤1：实际 1/1/0，未执行 500 题批量 |

搜索 Key 缺失：Tavily 适配器与离线协议测试（MockTransport：认证头/请求体/结果映射/超时分类）已完成；
真实联网联调标记**待补**，界面与 capabilities 如实提示“联网搜索未配置”。

## 7. 密钥与发布校验

| 命令 | 结果 |
| --- | --- |
| `uv run python -m scripts.verify_release` | [OK] Git 候选（含 .env 未跟踪、.local 未跟踪）、[OK] 前端产物、[OK] .env.example 秘密字段为空、[OK] 运行配置、[OK] 数据库连通 |

## 8. 未跑/受限项

- GitHub Actions CI 未在本机执行（仓库含 `.github/workflows/ci.yml`，供远端运行）。
- 真实 Tavily 搜索调用未执行（缺 Key）。
- 生产 HTTPS/COOKIE_SECURE 场景未验证（本地开发配置）。
