"""冻结座位管理规则。只判定座权，不持有模型或执行座位操作。"""

from dataclasses import dataclass, field

from ..simulation.reservation import ReservationRules

LEGACY = "legacy-v1"
ALIGNED = "learning-v1"


@dataclass(frozen=True, slots=True)
class ManagementPolicy:
    strategy_id: str
    holding_limit_minutes: int | None = None
    strategy_version: str = "v1"

    reservation: ReservationRules | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if self.strategy_version != "v1":
            raise ValueError("不支持的策略版本")
        limit = self.holding_limit_minutes
        if self.strategy_id in ("P2", "P3"):
            if not isinstance(self.reservation, ReservationRules):
                raise ValueError("预约策略缺少锁座规则")
        elif self.reservation is not None:
            raise ValueError("非预约策略禁止锁座")
        if self.strategy_id in ("P0", "P2"):
            if limit is not None:
                raise ValueError(f"{self.strategy_id} 不设置暂离期限")
        elif self.strategy_id in ("P1", "P3"):
            if type(limit) is not int or limit < 0:
                raise ValueError(f"{self.strategy_id} holding_limit_minutes 必须是非负整数")
        else:
            raise ValueError("未知策略")

    def holding_deadline(self, start: int) -> int | None:
        return None if self.holding_limit_minutes is None else start + self.holding_limit_minutes

    def should_release_hold(self, start: int, minute: int) -> bool:
        deadline = self.holding_deadline(start)
        return deadline is not None and minute >= deadline

    def check_away(self, start: int, minute: int, has_seat: bool) -> None:
        if start is None or start > minute or has_seat == self.should_release_hold(start, minute):
            raise RuntimeError("暂离座权与保留期限不一致")


def resolve_policy(strategy_id: str, holding_limit_minutes: int | None = None,
                   strategy_version: str = "v1", *, reservation: ReservationRules | None = None) -> ManagementPolicy:
    return ManagementPolicy(strategy_id, holding_limit_minutes, strategy_version, reservation=reservation)
