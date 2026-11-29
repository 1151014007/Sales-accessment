# 阿里云原生联网搜索接入

用户已确定复用现有 Token Plan Key，并授权选择支持联网的模型及小样验证。

1. 增加 `aliyun` 搜索适配器，复用 `DASHSCOPE_API_KEY` 与既有 Token Plan 端点；搜索单独配置 `WEB_SEARCH_MODEL=qwen3.8-flash`，普通问答/出题模型保留。Tavily 作为可选适配器保留。
2. 先以离线 HTTP 协议测试确认 Responses 请求、真实工具来源、异常、不重试及用量；再实现工厂、配置校验和调用账本接线。
3. 仅采纳已完成 web_search 工具的结构化来源，最多展示三条；没有工具证据时不得称已联网。不把模型编写的链接或摘要冒充网页原文。
4. 原 RAG 优先、出站脱敏、无案例声明、人工确认边界和派发预算保持。配置变更纳入任务哈希，原生搜索模型的 token 与工具用量也记账。
5. 更新中文环境模板/操作说明；私有配置复用同一 Key，不改其他项目。默认云/批量关闭，真实小样使用持久账本的 `--only-search`，不重复文本/向量。
6. 复跑后端、旧独立回归、前端检查和发布扫描；必要时更新容器。核对业务数据与其他私有配置未变，记录真实联调结果，本地提交，不推远端。

官方依据：

- https://help.aliyun.com/zh/model-studio/token-plan-personal-overview
- https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-responses
- https://help.aliyun.com/zh/model-studio/web-search

限制：内部预算限制外发 HTTP 次数，不是供应商账单硬封顶。Responses 可能在一次请求中执行多次内置工具，记录服务商实际返回用量，不宣称 `max_tool_calls` 生效（官方未列出该参数）。
