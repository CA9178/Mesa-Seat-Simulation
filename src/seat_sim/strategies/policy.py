"""冻结座位管理规则。只判定座权，不持有模型或执行座位操作。"""

from dataclasses import dataclass

LEGACY = "legacy-v1"
ALIGNED = "learning-v1"


@dataclass(frozen=True, slots=True)
class ManagementPolicy:
    strategy_id: str
    holding_limit_minutes: int | None = None
    strategy_version: str = "v1"

    def __post_init__(self):
        if self.strategy_version != "v1":
            raise ValueError("不支持的策略版本")
        limit = self.holding_limit_minutes
        if self.strategy_id == "P0":
            if limit is not None:
                raise ValueError("P0 不设置暂离期限")
        elif self.strategy_id == "P1":
            if type(limit) is not int or limit < 0:
                raise ValueError("P1 holding_limit_minutes 必须是非负整数")
        else:
            raise ValueError("当前仅支持 P0 和 P1")

    def holding_deadline(self, start: int) -> int | None:
        return None if self.holding_limit_minutes is None else start + self.holding_limit_minutes

    def should_release_hold(self, start: int, minute: int) -> bool:
        deadline = self.holding_deadline(start)
        return deadline is not None and minute >= deadline

    def check_away(self, start: int, minute: int, has_seat: bool) -> None:
        if start is None or start > minute or has_seat == self.should_release_hold(start, minute):
            raise RuntimeError("暂离座权与保留期限不一致")


def resolve_policy(strategy_id: str, holding_limit_minutes: int | None = None,
                   strategy_version: str = "v1") -> ManagementPolicy:
    return ManagementPolicy(strategy_id, holding_limit_minutes, strategy_version)
