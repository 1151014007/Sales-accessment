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

## 9. 第二轮修复（Codex 验收 R01–R09，提交 fb3b036）

| 项 | 修复 | 验证命令与结果 |
| --- | --- | --- |
| R01 worker 入口 | compose/README/operations 统一为 `python -m app.jobs.worker`（新增 `--drain`）；容器 worker 实测 running | `docker compose ps`（worker Up）；`pwsh scripts/verify_worker_docker.ps1` → `state=failed error_code=chat_unavailable ai_calls=0`、`PROBE OK`（真实容器入口消费探针任务、零外发、探针库已删） |
| R02 交卷时序 | ExamTaking 重写：draftRef 同步镜像 + 在途保存队列；交卷前 flush 全部未保存修改并等待；失败/冲突保留本地输入并阻止交卷 | `npm test` 12 passed（新增慢网顺序/失败保留/失焦保存）；`node review/probe_exam_submit.cjs` → `result: not_reproduced`（exit 0） |
| R03 同事务入队 | `JobService.enqueue(session,…)` 事务内入队；chat/approve/regenerate/generate/commit 全部同事务；新增 `enqueue_detached` 仅供脚本 | 产品回归 `test_chat_job_not_visible_before_commit_and_no_orphan_on_rollback` 等；Codex 原套件 8 passed |
| R04 派发前预算 | `prepare_dispatch` 事务内 advisory lock + 云开关/次数/token 原子核查（覆盖排队任务与 embedding/search/二阶段 LLM）；未配置模型不预留账本 | 回归 `test_call_limit_cannot_be_bypassed_by_prequeued_jobs`、`test_cloud_switch_off_blocks_dispatch`、`test_budget_resets_next_day` 全过 |
| R05 索引链路 | commit 同事务入队 `embed_knowledge`（queued）；新增 `POST /admin/knowledge/reindex`（含 keyword 升级）与 UI 按钮；handler 按快照 ID+版本分批、检查点保留；检索按 `embedding_model` 隔离离线/真实向量 | 回归 `test_new_import_reaches_vector_indexing`、`test_reindex_endpoint_rebuilds_keyword_and_failed`、`test_retriever_does_not_mix_embedding_models` 全过 |
| R06 空库扩展 | conftest 建表前 `CREATE EXTENSION IF NOT EXISTS vector`；CI 先建扩展+先迁移后测试 | 全新库 `sales_training_fresh_init_test`：扩展 0→迁移后 1→`pytest -q` 132 passed→库已删 |
| R07 搜索脱敏 | 新增 `app/chat/sanitize.py` 确定性脱敏（手机/座机/邮箱/身份证/订单号/联系人标注/长数字/长标识）；无安全查询返回 ok=False → `web_status=blocked` 不外发 | 回归参数化 3 例 + `test_search_blocked_when_query_unsafe` + Codex 用例全过 |
| R08 unknown 记账 | 二阶段 LLM/向量/搜索统一按 uncertain 分类 unknown；二阶段成功响应先持久化再解析；中断降级回复但账本保留 unknown | 回归 `test_advice_timeout_remains_an_unknown_paid_call`、`test_embedding_interrupt_keeps_unknown_and_reply_continues`、`test_search_timeout_keeps_unknown_ledger` 全过 |
| R09 smoke 账本 | 外发前 reserve 落盘（sent+dispatched 条目）+ 锁文件互斥 + 原子替换写；中断保留 unknown；新增 `--only-search` 只补搜索 | 回归 `test_smoke_records_dispatch_before_process_interruption`、`test_smoke_only_search_does_not_consume_text_budget` 全过；真实账本未新增（文本1/向量1/搜索0） |

复跑汇总（修复后）：`pytest -q` 132 passed；Codex review 套件 8 passed；`ruff` 全绿；`alembic check` 无漂移；
`npm test` 12 passed；`npm run build` 成功；隔离库 E2E `pwsh scripts/run-e2e-host.ps1` 9 passed（业务库零改动）；
浏览器交卷探针 not_reproduced；Docker worker 探针 PROBE OK；`verify_release` 全 OK。
E2E 已迁移到独立 `sales_training_e2e_test` 库（重建+迁移+种子），不再触碰业务库演示数据。

## 10. 第三轮修复（Codex 复验 A/B，提交 052bba1，基线 34d9642）

| 项 | 修复 | 验证命令与结果 |
| --- | --- | --- |
| A（R02 未闭合）保存期间再编辑丢最新输入 | ExamTaking 修订序号状态机：`rev/dirty/confirmed` 三组 ref；保存成功仅清除“已确认的那一版”；在途期间新输入保留并链式补存；交卷循环排空直至最新修订全部确认或明确失败；失败/409 保留本地输入并阻止交卷 | `npm test` **15 passed**（新增：同题连续编辑补存、客观快改选最终值、交卷排空到最新）；`node review/round2/probe_draft_overwrite.cjs` → `save_calls=2, latest_input_lost=false`，**exit 0**；原交卷探针 `not_reproduced` exit 0 |
| B（R05 未闭合）索引与内容版本错配 | 新增列 `embedding_version`（迁移 0007，回填 done 行）；向量写回/失败标记改为条件 UPDATE（`version=快照版本 AND status=queued`），版本已变计入 `skipped_stale` 不覆盖；`embed_items` 同步写 `embedding_version`；Retriever 仅信任 `embedding_version == version` 的索引，否则关键词降级 | 产品回归 3 项（旧响应不覆盖 v2、旧向量不命中新内容、reindex 后恢复 vector 命中）；Codex round2 套件 `review/round2/test_index_version.py` **2 passed** |

第三轮复跑汇总：`pytest -q` **135 passed**；`ruff` 全绿；`alembic upgrade head`+`check`（0007）无漂移；
Codex round1 套件 **8 passed**、round2 套件 **2 passed**；`npm test` 15 passed；`npm run build` 成功；
Docker 三镜像重建后 worker running / api healthy / web running；两浏览器探针均 exit 0；
隔离库 E2E **9 passed**（截图重新生成）；`verify_release` 全 OK；真实云账本保持 文本1/向量1/搜索0，本轮零新增付费调用。

## 11. 第四轮修复（保存失败限次与停止，提交 edcfcc3，基线 bcb0b05）

问题：持续 503/网络失败或持续 version_conflict 时，保存链在 finally 中无条件递归补存，形成无界自动重试。

修复（仅 `frontend/src/pages/ExamTaking.tsx` 与其测试）：
- `doSave` 返回明确结果 `ok / ok_more / conflict / stop`；仅“成功且存在更新修订”或“有限冲突重试（≤2 次）”才链式补存。
- 普通失败（503/网络）与冲突超限立即 `stop`：保留最新输入、显示“已停止自动重试”与**显式“重试保存”按钮**；交卷排空跳过已停止题目并立即阻止交卷。
- 页面卸载/切换试卷（`disposedRef` + inflight 清理）后不再派发旧保存链。
- 保留已通过行为：在途编辑补存最新版、客观快改选最终值、慢网交卷顺序、paper_locked 终态。

验证（命令 → 结果）：
- `npm test` → **18 passed**（新增 4 项：持续 503 停止+显式重试成功+交卷恢复、连续 409 限次停止、卸载后零派发；原 15 项全保留）
- `npm run build` → 成功（324.15 kB）
- `node review/round3/probe_save_retry_loop.cjs` → server_error `1→1`、version_conflict `3→3`、`automatic_loop_without_user_action=false`、`latest_input_retained=true`，**exit 0**
- `node review/round2/probe_draft_overwrite.cjs` → `latest_input_lost=false`，exit 0（行为保留）
- `node review/probe_exam_submit.cjs` → `not_reproduced`，exit 0（行为保留）
- 后端无改动复跑：`pytest -q` **135 passed**；`ruff` 全绿
- Docker web 镜像重建后，三轮探针均在容器页面（127.0.0.1:18086）复测通过
- 真实云账本保持 文本1/向量1/搜索0；零新增付费调用；未推送


## 12. Codex最终本地功能验收（2026-11-29）

验收基线为修复 edcfcc3 / 文档 feb22e5。剩余保存重试问题已消除，前几轮已修行为保持；本地业务功能验收通过。

| 检查 | 独立复跑结果 |
| --- | --- |
| 产品后端 | 135 passed（串行复跑 78.46s） |
| 前两轮外部复现回归 | 10 passed（原8项＋索引版本2项） |
| 前端测试/构建 | 18 passed；TypeScript/Vite构建成功（JS 324.15kB） |
| 三轮浏览器探针 | 均exit 0；503请求1→1，持续冲突3→3，输入保留；连续编辑补存2次；交卷等待保存完成 |
| 完整端到端 | 9 passed（32.0s），真实PostgreSQL/pgvector与本机Edge，模型Provider离线替身 |
| 运行检查 | Ruff、Alembic check（0007）、verify_release通过；Docker db/API healthy，web/worker running |
| 数据与费用 | 临时_test库已删除；6张业务表内容摘要及.env、现有账号文件、云账本前后相同；零新增付费调用 |

完整端到端使用本仓库的journey.spec.ts，独立运行副本仅重定向测试配置、临时库、测试凭据和截图目录，生成14张截图而未覆盖仓库预览图。验收发现“待管理员审批”同时匹配提示条和状态标签，已将该条测试定位改为exact匹配；产品行为未改。

初次并行后端运行出现1次Windows回环数据库连接超时；该用例单独复跑及后续135项串行全套均通过。此处如实保留环境现象，没有修改或放宽业务断言。

真实Tavily联网联调仍待搜索Key；本轮不调用真实模型，不将离线集成结果写成真实云业务链路已验收。原小样累计仍为文本1、向量1、搜索0。GitHub远端CI在提供仓库并推送后验证。

## 13. 阿里云原生联网搜索（2026-11-29，替代上一节搜索缺项）

用户确定继续使用现有阿里云 Key。搜索模型单独配置 `qwen3.8-flash`，同一 Token Plan 端点的 Responses 内置 `web_search`，无需新增 Tavily Key；普通问答/出题仍为 `qwen3.7-plus`。Tavily 适配器保留为可选替换。

测试先于实现：新增协议/真实来源/不重试/Key 复用/配置哈希用例先失败，接线后通过；新增 smoke 用例先暴露原实现硬编码 Tavily，再验证派发前落账本和累计预算。真实响应显示工具只提供 URL 时，将模型摘要另作待核实线索，禁止把它写成网页原文；相应解析与提示词用例也经过失败→通过。

| 检查 | 本轮实际结果 |
| --- | --- |
| 全套后端 | **151 passed / 87.56s**（原135项＋新增16项；真实独立测试库与随机 schema，禁止付费外网） |
| 原独立回归 | **10 passed / 8.32s**；原用例未改动 |
| 前端 | **18 passed**；TypeScript/Vite 构建成功，JS 324.15kB |
| 静态/迁移 | Ruff 通过；Alembic check 无漂移（仍0007） |
| 离线真实 worker 路径 | 原生搜索来源成功/缺失两种分支，固定无案例声明、引用及 token/工具用量写入 `ai_calls` |
| 真实搜索小样 | 只运行 `smoke_cloud --only-search`；返回 completed `web_search_call` 与结构化来源；输入2368＋输出396＝**2764 tokens**，`tool_usage.web_search.num_requests=1` |
| 本地运行 | API/worker 镜像已重建，均读取 `aliyun / qwen3.8-flash / configured=true`；db/API healthy、web/worker running，Web HTTP200 |
| 发布/数据保护 | `verify_release` 全部通过；六张业务表内容摘要、已有账号文件、素材中心配置以及搜索三字段之外的环境字段均保持一致 |

真实累计小样账本现在为**文本1 / 向量1 / 搜索1**，没有重跑文本/向量。原始搜索响应在被 Git 忽略的 `.local/search-response-<entry_id>.json`，先保存再解析；成功、失败及未知均占用累计额度，无自动重试。一次 Responses HTTP 请求可能包含多个供应商内部工具调用，本次实际返回1次；不把内部预算当供应商计费硬封顶。

`CLOUD_ENABLED=false`、`CLOUD_BULK_ENABLED=false`、日次数/token 预算0继续保留，不让配置变更自动产生后台消费。本轮未重跑浏览器E2E/三轮交卷探针（上一节为最近一次证据，前端产品代码未改），也未对每一种真实业务提示词付费联调。

独立回归首次从外部文件路径直接运行 pytest 时，因未指定项目配置/模块入口发生 `tests` 导入失败；改用 `uv run python -m pytest -c pyproject.toml <外部用例>` 后10项全通过，未修改用例或放宽断言。

## 14. GitHub 发布前复核（2026-11-29）

目标仓库：[`1151014007/Sales-accessment`](https://github.com/1151014007/Sales-accessment)，发布分支 `main`。

- 后端重新全量复跑：**151 passed / 96.43s**；Ruff、Alembic check 和 `verify_release` 均通过。
- 前端锁文件安装后 **18 passed / 8.09s**，TypeScript/Vite 构建成功。Windows 全局 npm 缓存曾因权限失败，改用被 Git 忽略的项目 `.local/npm-cache` 后成功；依赖版本未变。
- 隔离端到端：**9 passed / 33.5s**，生成14张图。检查发现响应式截图等待了静态标题、未等待资料加载；补充 `24/24` 实际进度断言并重新运行，更新1280/375两张公开预览。没有修改产品业务逻辑。
- 临时测试库已删除；6张业务表内容摘要、已有账号文件、私有配置和真实云账本前后相同。产品 Docker 服务已恢复，Web HTTP200，零新增付费调用。
- 首次发布前扫描全部16个既有提交、259个唯一文件对象：未发现真实密钥、常见服务商凭据格式或被提交的 `.env/.local` 路径。私有配置、云响应与账本、账号密码、原始业务数据和本地工具不进入仓库；公开内容为源码、空密钥模板、训练样例、文档和预览图。
- README 预览区已前置，核对全部本地文档/图片引用，并链接 GitHub CI 动态状态。远端工作流结果以仓库 Actions 为准，不能将本地通过当成远端通过。
