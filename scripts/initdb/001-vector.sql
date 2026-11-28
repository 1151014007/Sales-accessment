-- 业务库启用 pgvector（仅在首次初始化空数据目录时由容器执行）
CREATE EXTENSION IF NOT EXISTS vector;
