"""只读采集 P0 模型已发布的记录。"""

from dataclasses import dataclass
from ..simulation.model import (
    Event, ExitRecord, Failure, MinuteCommit, MinuteRecord, Snapshot, StudyRoomModel,
)
from ..simulation.seat import Identifier


@dataclass(frozen=True, slots=True)
class CaptureBatch:
    intervals: tuple[MinuteRecord, ...]
    events: tuple[Event, ...]
    exits: tuple[ExitRecord, ...]
    main_snapshot: Snapshot | None
    final_snapshot: Snapshot | None


@dataclass(frozen=True, slots=True)
class RunData:
    run_id: str
    main_minutes: int
    clearance_limit: int
    capacity: int
    random_seeds: tuple[tuple[str, int], ...]
    intervals: tuple[MinuteRecord, ...]
    events: tuple[Event, ...]
    exits: tuple[ExitRecord, ...]
    initial_snapshot: Snapshot | None
    main_snapshot: Snapshot | None
    final_snapshot: Snapshot | None
    minute: int
    stop_reason: str | None
    clearance_minutes: int | None
    failure: Failure | None


class SimulationDataCollector:
    """每个实例绑定一次运行，按 Model 发布顺序保存新增记录。"""

    def __init__(self, run_id: str) -> None:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("运行编号必须为非空字符串")
        self._run_id = run_id
        self._model: StudyRoomModel | None = None
        self._commits: list[MinuteCommit] = []
        self._intervals: list[MinuteRecord] = []
        self._events: list[Event] = []
        self._exits: list[ExitRecord] = []
        self._exited_ids: set[Identifier] = set()
        self._initial: Snapshot | None = None
        self._main: Snapshot | None = None
        self._final: Snapshot | None = None

    def _check_model(self, model: StudyRoomModel) -> None:
        if self._model is not None and self._model is not model:
            raise ValueError("采集器已绑定其他模型实例")

    def capture_initial(self, model: StudyRoomModel) -> Snapshot:
        """在 initialize 前登记可选初始边界，重复读取返回同一快照。"""
        self._check_model(model)
        if self._initial is not None:
            return self._initial
        if model.initialized or model.minute != 0:
            raise ValueError("初始快照必须在模型初始化前登记")
        self._initial = Snapshot(0, tuple(model.room.seats.values()), (), model.queue.snapshot())
        self._model = model
        return self._initial

    def capture(self, model: StudyRoomModel) -> CaptureBatch:
        """读取同一提交批次，验证成功后推进分钟游标。"""
        self._check_model(model)
        cursor = len(self._commits)
        commits = model.published_minutes(max(0, cursor - 1))
        if cursor:
            if not commits or commits[0] != self._commits[-1]:
                raise ValueError("模型已采集的发布记录被改动")
            commits = commits[1:]
        if any(commit.minute != minute for minute, commit in enumerate(commits, cursor)):
            raise ValueError("提交分钟不连续")
        intervals = tuple(commit.interval for commit in commits if commit.interval is not None)
        events = tuple(event for commit in commits for event in commit.events)
        exits = tuple(record for commit in commits for record in commit.exits)
        new_ids: set[Identifier] = set()
        for record in exits:
            sid = record.student.student_id
            if sid in self._exited_ids or sid in new_ids:
                raise ValueError(f"学生 {sid!r} 的退出记录重复发布")
            new_ids.add(sid)
        for start, record in enumerate(intervals, len(self._intervals)):
            phase = "main" if start < model.T else "clearance"
            if (record.start, record.end, record.phase, record.snapshot.minute) != (
                start, start + 1, phase, start
            ):
                raise ValueError("分钟区间不连续或阶段与区间不匹配")
        if self._main is not None and model.main_snapshot != self._main:
            raise ValueError("主窗口边界快照被改动")
        if self._final is not None and model.final_snapshot != self._final:
            raise ValueError("终态边界快照被改动")
        main = model.main_snapshot if self._main is None else None
        final = model.final_snapshot if self._final is None else None

        # 三类记录来自同一组不可变的已发布提交。
        self._commits.extend(commits)
        self._intervals.extend(intervals)
        self._events.extend(events)
        self._exits.extend(exits)
        self._exited_ids.update(new_ids)
        if main is not None:
            self._main = main
        if final is not None:
            self._final = final
        self._model = model
        return CaptureBatch(intervals, events, exits, main, final)

    def finalize(self, model: StudyRoomModel) -> RunData:
        """收尾并返回不可变数据集。失败终止时保留已发布的诊断前缀。"""
        self._check_model(model)
        if model.running or model.stop_reason is None:
            raise ValueError("模型终止后才可生成最终采集结果")
        self.capture(model)
        if tuple(self._commits) != model.published_minutes():
            raise ValueError("模型发布记录与已采集内容不一致")
        if model.failure is None and (
            self._main is None or self._final is None or len(self._intervals) != model.minute
        ):
            raise ValueError("已终止模型缺少区间或边界记录")
        return RunData(
            self._run_id, model.T, model.L, model.room.capacity, tuple(model.random_seeds.items()),
            tuple(self._intervals), tuple(self._events), tuple(self._exits), self._initial,
            self._main, self._final, model.minute, model.stop_reason,
            model.clearance_minutes, model.failure,
        )
