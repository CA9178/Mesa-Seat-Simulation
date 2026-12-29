"""由运行层测量模型调度耗时。"""

from collections.abc import Callable
from time import perf_counter_ns

from ..analysis.metrics import TimingInput


class DispatchTimer:
    """运行层用 measure 包裹 initialize 和每次 advance_one_minute。"""

    def __init__(self, clock_ns: Callable[[], int] = perf_counter_ns) -> None:
        self._clock_ns = clock_ns
        self._total_ns = 0
        self._last: int | None = None
        self._error: str | None = None
        self._calls = 0

    def _read(self) -> int | None:
        if self._error is not None:
            return None
        try:
            reading = self._clock_ns()
            if type(reading) is not int:
                raise ValueError("时钟必须返回整数纳秒")
            if self._last is not None and reading < self._last:
                raise ValueError("单调时钟读数倒退")
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            return None
        self._last = reading
        return reading

    def measure[T](self, dispatch: Callable[[], T]) -> T:
        start = self._read()
        self._calls += 1
        try:
            return dispatch()
        finally:
            # 时钟错误独立记录，仿真异常继续由调用方处理。
            end = self._read()
            if start is not None and end is not None:
                self._total_ns += end - start

    def result(self) -> TimingInput:
        total = self._total_ns if self._calls and self._error is None else None
        return TimingInput(total_ns=total, error=self._error)
