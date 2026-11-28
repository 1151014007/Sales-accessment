"""在独立 *_test 库灌入与演示一致的种子数据（时间边界验证专用，不碰业务库）。"""
import asyncio

from app.core.config import get_settings
from app.core.db import assert_test_database


async def main():
    cfg = get_settings()
    url = cfg.test_database_url
    assert_test_database(url)  # 不以 _test 结尾立即拒绝
    from scripts.seed_demo import seed

    await seed(database_url=url)
    print("seed_test 完成：目标库以 _test 结尾，业务库未被触碰。")


if __name__ == "__main__":
    asyncio.run(main())
