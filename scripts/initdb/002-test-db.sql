-- 独立测试库；测试仅允许使用以 _test 结尾的数据库。
CREATE DATABASE sales_training_test;
\connect sales_training_test
CREATE EXTENSION IF NOT EXISTS vector;
