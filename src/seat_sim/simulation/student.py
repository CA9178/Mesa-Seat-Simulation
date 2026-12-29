"""P0 学生行为及等待记录。座位分配和仿真时钟由外部模型协调。"""

from dataclasses import dataclass
from enum import StrEnum

from mesa import Agent, Model

from .seat import Identifier, _check_id


class StudentState(StrEnum):
    ARRIVED = "ARRIVED"
    WAITING = "WAITING"
    LEARNING = "LEARNING"
    AWAY = "AWAY"
    EXITED = "EXITED"


class ExitReason(StrEnum):
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"


class WaitOutcome(StrEnum):
    SEATED = "SEATED"
    ABANDONED = "ABANDONED"


def _check_integer(value: int, name: str, minimum: int = 0) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name}必须是大于或等于 {minimum} 的整数")


@dataclass(frozen=True, slots=True)
class WaitRecord:
    """已结束的等待段。仍在进行的等待只查询时长，不写入历史。"""

    episode: int
    start_time: int
    end_time: int
    outcome: WaitOutcome

    def __post_init__(self) -> None:
        _check_integer(self.episode, "等待序号", 1)
        _check_integer(self.start_time, "开始时间")
        _check_integer(self.end_time, "结束时间", self.start_time)
        if not isinstance(self.outcome, WaitOutcome):
            raise ValueError("无效的等待结果")

    @property
    def duration(self) -> int:
        return self.end_time - self.start_time


class StudentAgent(Agent):
    """单次访问的学生。业务编号独立于 Mesa 分配的 unique_id。"""

    def __init__(
        self, model: Model, student_id: Identifier, arrival_time: int, study_duration: int
    ) -> None:
        # Mesa 父类会立即注册智能体，必须先验证所有外部输入。
        _check_id(student_id)
        _check_integer(arrival_time, "到达时间")
        _check_integer(study_duration, "计划学习时长", 1)
        super().__init__(model)
        self.student_id = student_id
        self.state = StudentState.ARRIVED
        self.arrival_time = arrival_time
        self.study_duration = study_duration
        self.remaining_study_time = study_duration
        self.seat_id: int | None = None
        self.wait_start_time: int | None = None
        self.wait_history: tuple[WaitRecord, ...] = ()
        self.away_start_time: int | None = None
        self.return_time: int | None = None
        self.exit_reason: ExitReason | None = None
        self.exit_time: int | None = None
        self._last_study_boundary: int | None = None

    @property
    def is_active(self) -> bool:
        return self.state is not StudentState.EXITED

    @property
    def has_seat(self) -> bool:
        return self.seat_id is not None

    @property
    def studied_time(self) -> int:
        return self.study_duration - self.remaining_study_time

    @property
    def is_study_complete(self) -> bool:
        return self.remaining_study_time == 0

    def _require(self, expected: StudentState) -> None:
        if self.state is not expected:
            raise ValueError(f"当前状态为 {self.state}，操作要求 {expected}")

    def start_waiting(self, current_time: int) -> None:
        self._require(StudentState.ARRIVED)
        _check_integer(current_time, "申请时间")
        if current_time != self.arrival_time or self.has_seat:
            raise ValueError("首次申请必须在到达时开始，且学生尚未持座")
        self.wait_start_time = current_time
        self.state = StudentState.WAITING

    def _check_boundary(self, current_time: int) -> None:
        self._require(StudentState.LEARNING)
        _check_integer(current_time, "当前时间")
        if current_time != self._last_study_boundary:
            raise ValueError("操作时间必须与已结算的学习边界一致")

    def leave_temporarily(self, current_time: int, return_time: int) -> None:
        self._check_boundary(current_time)
        _check_integer(return_time, "计划返回时间", current_time)
        if self.is_study_complete:
            raise ValueError("学习已完成，不能暂离")
        self.away_start_time = current_time
        self.return_time = return_time
        self.state = StudentState.AWAY

    def return_from_away(self, current_time: int) -> None:
        self._require(StudentState.AWAY)
        if not self.has_seat:
            raise ValueError("已失座，返回后必须重新申请")
        _check_integer(current_time, "返回时间", self.return_time)
        self.away_start_time = self.return_time = None
        # 原座返回不产生等待段，直接以返回时刻作为下个学习区间的起点。
        self._last_study_boundary = current_time
        self.state = StudentState.LEARNING

    def lose_hold(self, current_time: int) -> None:
        """撤销座权，保留返回时刻和剩余学习量。"""
        self._require(StudentState.AWAY)
        _check_integer(current_time, "释放时刻", self.away_start_time)
        if not self.has_seat or current_time > self.return_time:
            raise ValueError("没有可释放的暂离座位")
        self.seat_id = None

    def return_to_waiting(self, current_time: int) -> None:
        self._require(StudentState.AWAY)
        _check_integer(current_time, "返回时刻", self.return_time)
        if self.has_seat or current_time != self.return_time:
            raise ValueError("必须在失座后的实际返回时刻重新申请")
        self.away_start_time = self.return_time = None
        self.wait_start_time = current_time
        self.state = StudentState.WAITING

    def current_wait_duration(self, current_time: int) -> int:
        """只读截尾查询，观察窗口结束时不关闭等待段。"""
        self._require(StudentState.WAITING)
        _check_integer(current_time, "查询时间", self.wait_start_time)
        return current_time - self.wait_start_time

    def _finish_wait(self, current_time: int, outcome: WaitOutcome) -> None:
        self._require(StudentState.WAITING)
        record = WaitRecord(
            len(self.wait_history) + 1, self.wait_start_time, current_time, outcome
        )
        self.wait_history += (record,)
        self.wait_start_time = None

    def take_seat(self, seat_id: int, current_time: int) -> None:
        """记录外部已确认的分配，不操作 Room。"""
        _check_integer(seat_id, "座位编号")
        if self.has_seat:
            raise ValueError("学生已持座")
        self._finish_wait(current_time, WaitOutcome.SEATED)
        self.seat_id = seat_id
        self._last_study_boundary = current_time
        self.state = StudentState.LEARNING

    def study_one_minute(self, current_time: int) -> int:
        """在 t 结算 [t-1, t)，完成学习后由 Model 发起退出。"""
        self._require(StudentState.LEARNING)
        _check_integer(current_time, "结算时间")
        if self.is_study_complete or current_time != self._last_study_boundary + 1:
            raise ValueError("只能依次结算尚未完成的学习分钟")
        self.remaining_study_time -= 1
        self._last_study_boundary = current_time
        return self.remaining_study_time

    def _exit(self, current_time: int, reason: ExitReason) -> None:
        # 业务退出与 Mesa 注销分开，Model 归档退出数据后再调用 remove()。
        self.state = StudentState.EXITED
        self.seat_id = None
        self.exit_reason = reason
        self.exit_time = current_time

    def complete_study(self, current_time: int) -> None:
        self._check_boundary(current_time)
        if not self.is_study_complete:
            raise ValueError("尚有剩余学习时间")
        self._exit(current_time, ExitReason.COMPLETED)

    def abandon_waiting(self, current_time: int) -> None:
        """等待期限由外部判断，学生只记录当前段结局和退出时刻。"""
        self._finish_wait(current_time, WaitOutcome.ABANDONED)
        self._exit(current_time, ExitReason.ABANDONED)
