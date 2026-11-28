"""服务端时间源；客户端传入的时间一律不信任。"""
from datetime import datetime, timedelta, timezone


class Clock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class TestClock(Clock):
    """测试用可控时钟：set/advance 后 now() 返回固定时间。"""

    def __init__(self, fixed: datetime | None = None):
        self._fixed = fixed

    def set(self, when: datetime):
        if when.tzinfo is None:
            raise ValueError("TestClock 需要带时区的时间")
        self._fixed = when

    def advance(self, **kwargs):
        base = self._fixed or datetime.now(timezone.utc)
        self._fixed = base + timedelta(**kwargs)

    def now(self) -> datetime:
        return self._fixed or datetime.now(timezone.utc)
