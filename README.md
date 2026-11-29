# 电商导购培训平台（ecommerce-sales-training-platform）

[![CI](https://github.com/1151014007/Sales-accessment/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/1151014007/Sales-accessment/actions/workflows/ci.yml)

轻量级电商导购培训 Web 应用：围绕公司已审核的聊天案例（RAG 资料）完成**自由学习、最终考核、私有销售问答**。独立 FastAPI + React + PostgreSQL/pgvector 工程，Linear 风格界面，单并发轻量 SQL 任务 worker，无 Redis/Celery/LangGraph。

> 本仓库中的样例数据（`data/sample/服饰导购培训样例.csv`）为**训练样例政策**，仅用于演示与验收，不代表任何公司真实制度。

## 核心业务规则（服务端强制，前端不可绕过）

- 学习、刷题、错题复习、AI 问答**自由使用，无需申请**；每题作答后立即显示正误、正确答案与解析；答错也计完成；重复刷题不重复累计；刷新可恢复。
- **仅最终考核需要申请**：注册满 **168 小时** 且刷完绑定题库版本的全部题目（首考）；未通过后从管理员 `failed` 裁决时间起 **24 小时**后可再申请补考。申请被拒不触发 24h。
- 每卷 **20 题 = 16 道原始单选客观题 + 4 道 AI 变式主观题**（80/20）。客观 60 分由系统判（Decimal 保留 2 位）；主观 4 题各 0–10 分由**管理员人工评分**；最终通过与否由**管理员显式裁决**并写原因，总分不自动发布通过结论。
- 学员首次学习绑定一个已发布题库版本；新版题库发布不使老学员资格倒退。试卷题面/答案/来源/评分要点为**快照**，发卷后资料变更不影响。
- 销售问答**优先内部 RAG**（1024 维 pgvector 语义检索，未配置时明确降级关键词）：`internal_case` / `related_case` / `no_case` 三种模式；无依据时固定说明**“当前知识库中未检索到可直接适用的案例”**；无有效引用绝不输出 internal_case；联网搜索仅作辅助建议（每轮最多 1 次搜索 HTTP 请求、最多展示 3 条来源），不冒充公司结论；聊天回复不自动进入知识库，仅可标记“待补案例”。

## 界面预览（运行中的样例流程）

| 学习与解析 | 错题本 |
| --- | --- |
| ![学习逐题反馈](docs/screenshots/03-learning-feedback.png) | ![错题本](docs/screenshots/04-wrong-questions.png) |

| 资格与申请 | 正式作答 |
| --- | --- |
| ![考核资格](docs/screenshots/05-exam-eligibility.png) | ![正式作答](docs/screenshots/07-exam-taking.png) |

| 管理员阅卷 | RAG 问答引用 |
| --- | --- |
| ![人工评分与裁决](docs/screenshots/08-admin-grading.png) | ![内部案例引用](docs/screenshots/10-assistant-internal-case.png) |

更多：[资料导入](docs/screenshots/01-admin-knowledge.png)、[题库管理](docs/screenshots/02-admin-banks.png)、[组卷核对](docs/screenshots/06-admin-paper-draft.png)、[未通过结果与补考等待](docs/screenshots/09-exam-result-retake.png)、[无案例声明与未启用联网时的降级提示](docs/screenshots/11-assistant-no-case.png)、[待补案例](docs/screenshots/12-admin-gaps.png)、[1280 宽度](docs/screenshots/13-responsive-1280.png)、[375 宽度](docs/screenshots/14-responsive-375.png)。

## 快速开始

前置：Docker Desktop、[uv](https://github.com/astral-sh/uv)、Node 24（仓库按 `.node-version` 校验）。

```bash
# 1) 生成私有配置（首建生成随机数据库口令/会话密钥/管理员密码；已有文件保持原字节）
cd backend
uv sync
uv run python -m scripts.configure_local          # 创建 ../.env 并按白名单复制模型连接字段
uv run python -m scripts.configure_local --check  # 只读检查字段齐备状态（不打印值）

# 2) 启动数据库并初始化（pgvector 扩展 + 独立 *_test 库由 initdb 自动创建）
cd ..
docker compose up -d db

# 3) 迁移 + 管理员初始化（幂等；重复执行不换密码）
cd backend
uv run python -m scripts.bootstrap

# 4A) Docker 一体化运行（api + worker + web）
cd .. && docker compose up -d --build
#   Web  http://127.0.0.1:18086   API  http://127.0.0.1:18006

# 4B) 或本地开发模式
cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 18006   # API
cd backend && uv run python -m app.jobs.worker                             # AI 任务 worker（--drain 处理完队列即退出）
cd frontend && npm install && npm run dev                                  # Web (18086)
```

演示数据（可选，幂等；创建训练样例资料 + 24 题题库 + 注册满 9 天的演示学员）：

```bash
cd backend && uv run python -m scripts.seed_demo
# 演示学员密码写入 .local/accounts.json（Git 忽略）；管理员密码在 .env 的 BOOTSTRAP_ADMIN_PASSWORD
```

## 配置（根目录 .env，模板见 .env.example）

| 分组 | 字段 | 说明 |
| --- | --- | --- |
| 本地生成 | `POSTGRES_PASSWORD` `DATABASE_URL` `TEST_DATABASE_URL` `SESSION_SECRET` `BOOTSTRAP_ADMIN_PASSWORD` | `configure_local.py` 首次随机生成，独立于其他项目 |
| 聊天模型 | `DASHSCOPE_API_KEY` `DASHSCOPE_BASE_URL` `ANSWER_MODEL` | 沿用用户已验证的阿里 Token Plan 端点与 `qwen3.7-plus` |
| 文本向量 | `TEXT_EMBEDDING_*` | 硅基流动 `BAAI/bge-m3`，1024 维（Settings 强校验） |
| 联网搜索 | `WEB_SEARCH_ENABLED` `WEB_SEARCH_PROVIDER=aliyun` `WEB_SEARCH_MODEL=qwen3.8-flash` | Responses 内置搜索，复用同一 `DASHSCOPE_API_KEY` 和端点；不需要另申请搜索 Key。Tavily 仅为可选替换 |
| 云预算 | `CLOUD_ENABLED=false` `CLOUD_BULK_ENABLED=false` `CLOUD_DAILY_CALL_LIMIT=0` 等 | 默认全关；未知付费结果不自动重发，调用逐条落 `ai_calls` 账本 |
| 业务默认 | `FIRST_EXAM_WAIT_HOURS=168` `RETAKE_WAIT_HOURS=24` `EXAM_ORIGINAL_COUNT=16` `EXAM_GENERATED_COUNT=4` 等 | 服务端固定检查，不接受客户端时间/数量 |

端口约定：API 18006、Web 18086、PostgreSQL 15437（均绑定 127.0.0.1）；Compose 项目名 `ecommerce-sales-training`；Cookie 名固定 `training_session` / `training_csrf`。

## 验证

```bash
cd backend
uv run pytest -q                    # 全部后端测试（真实 PostgreSQL *_test 库 + 随机 schema；禁外部付费 HTTP）
uv run ruff check app tests scripts
uv run alembic upgrade head && uv run alembic check

cd frontend
npm test                            # vitest（jsdom）
npm run build                       # tsc -b && vite build

# 浏览器端到端（独立 sales_training_e2e_test 库：重建+迁移+种子，业务库零改动；离线替身驱动 AI 任务）
pwsh scripts/run-e2e-host.ps1

# 真实云小样（显式执行、账本 .local/cloud-ledger.json、上限 文本4/向量2/搜索1）
cd backend && uv run python -m scripts.smoke_cloud          # 1 向量 + 1 文本
cd backend && uv run python -m scripts.smoke_cloud --search # 默认阿里云原生联网，复用现有 Key
cd backend && uv run python -m scripts.smoke_cloud --only-search  # 只验证搜索，不重复文本/向量；仍受累计小样限额约束

# Docker 真实 worker 消费链路离线集成检查（独立探针库、Key 置空、零外发）
pwsh scripts/verify_worker_docker.ps1

# 备份 / 恢复演练（恢复到独立 sales_training_restore_test，不覆盖业务库）
cd backend && uv run python -m scripts.backup backup
cd backend && uv run python -m scripts.backup restore

# 发布前密钥扫描（Git 候选 + 前端产物 + 模板）
cd backend && uv run python -m scripts.verify_release
```

详细结果见 [docs/verification.md](docs/verification.md)，运维说明见 [docs/operations.md](docs/operations.md)。

## 架构

```
backend/app/
  core/       配置（Token Plan/1024维/Cookie名校验）、DB(schema=training)、Clock、安全
  auth/       注册(仅learner)/登录/登出/me；HttpOnly会话Cookie + CSRF
  knowledge/  CSV/JSON 导入(预览→确认、file_hash幂等、10MiB)、pgvector检索(Retriever/Evidence)
  questions/  题库草稿/校验/发布冻结；学员自由浏览
  learning/   绑定enrollment、逐题判分反馈、完成计数、错题本
  exams/      资格(168h/刷完/24h补考/已通过不重开)、申请、20题组卷快照、CAS草稿、
              客观判分(Decimal)、人工评分(0-10/评语/版本)、显式裁决(审计/不可改判)
  chat/       私有多轮会话、三模式RAG问答、引用校验、注入防护、待补案例标记
  jobs/       AIJob/AICall账本、租约+fence、幂等入队、未知needs_check不重发、
              reprocess复用已存响应、admin reconcile人工结算、单并发SQL worker
  providers/  AliyunChat(Token Plan)、SiliconFlowEmbedder(1024维校验)、
              AliyunSearch(Responses原生搜索)、TavilySearch(可选)
frontend/src/
  pages/      Learning、Exams、ExamTaking、Assistant、AdminKnowledge(资料/题库/待补案例)、
              AdminExams(审批/组卷核对/评分/裁决)、AdminJobs(账本/重处理/结算)
```

数据来源：AI-DMP（数据中台）导出的已审核 RAG CSV（八列 `question,answer,category,intent,tags,source,confidence,content_type`），通过文件导入，不直连其他产品数据库。

## 已知边界

- 阿里云原生联网搜索已完成单次真实小样：`qwen3.8-flash` 返回已完成的 `web_search_call` 和真实来源；本次 2,764 tokens，服务商记录工具请求 1 次。原生接口未返回网页原文片段时留空，模型整理的摘要单独标记为待核实线索。小样不能代表所有场景的准确性或公司口径。
- `WEB_SEARCH_ENABLED=true` 只配置搜索能力；默认 `CLOUD_ENABLED=false` 和日预算 0 仍会阻止应用中的付费 AI 任务。需要实际使用时，在本地 `.env` 开启云总开关并设置明确的日次数/token 预算后重建 API/worker；批量开关可继续关闭。
- 浏览器 E2E 中 AI 任务由离线确定性替身驱动（产品代码路径真实，仅模型 HTTP 层离线）；真实模型小样由 `smoke_cloud.py` 显式执行并落盘账本。
- 演示学员 `registered_at` 回溯 9 天属种子夹具（仅演示库）；168h/24h 边界在独立 `_test` 库由 pytest 严格验证，产品接口不接受客户端时间。
- 首版不监考、不封锁题库浏览（按需求“题库自由看”）；不设自动通过分数线。
