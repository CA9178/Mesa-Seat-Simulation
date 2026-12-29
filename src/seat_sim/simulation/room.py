"""P0 自习室的座位集合与持座关系。"""

from collections.abc import Mapping
from types import MappingProxyType

from .seat import Identifier, Seat, SeatState


class Room:
    """行、列和座位编号都从 0 开始，按行排列。"""

    def __init__(self, rows: int, columns: int) -> None:
        if any(type(n) is not int or n <= 0 for n in (rows, columns)):
            raise ValueError("行数和列数必须是正整数")
        self._rows = rows
        self._columns = columns
        self._seats = {
            i: Seat(i, *divmod(i, columns)) for i in range(self.capacity)
        }
        self._seat_by_student: dict[Identifier, int] = {}

    @property
    def rows(self) -> int:
        return self._rows

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def capacity(self) -> int:
        return self.rows * self.columns

    @property
    def seats(self) -> Mapping[int, Seat]:
        """只读实时视图，单个 Seat 仍是不可变快照。"""
        return MappingProxyType(self._seats)

    def get_seat(self, seat_id: int) -> Seat:
        # Python 字典会把 False、0.0 与整数 0 当作相同的键。
        if type(seat_id) is not int:
            raise ValueError("座位编号必须是整数")
        return self._seats[seat_id]

    def available_seats(self) -> tuple[Seat, ...]:
        return tuple(s for s in self._seats.values() if s.is_available)

    def assign(self, seat_id: int, student_id: Identifier) -> Seat:
        # Seat 先验证并产生候选快照，跨座位校验成功后才提交。
        seat = self.get_seat(seat_id).occupy(student_id)
        if student_id in self._seat_by_student:
            raise ValueError("学生已持有座位")
        self._seats[seat_id] = seat
        self._seat_by_student[student_id] = seat_id
        return seat

    def hold(self, seat_id: int, student_id: Identifier) -> Seat:
        # 暂离保留原有持座关系，不能重新申请其他座位。
        seat = self.get_seat(seat_id).hold(student_id)
        self._seats[seat_id] = seat
        return seat

    def resume(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).resume(student_id)
        self._seats[seat_id] = seat
        return seat

    def release(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).release(student_id)
        del self._seat_by_student[student_id]
        self._seats[seat_id] = seat
        return seat

    def expire_hold(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).expire_hold(student_id)
        del self._seat_by_student[student_id]
        self._seats[seat_id] = seat
        return seat

    def reserve(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).reserve(student_id)
        if student_id in self._seat_by_student:
            raise ValueError("学生已有座权")
        self._seats[seat_id] = seat
        self._seat_by_student[student_id] = seat_id
        return seat

    def check_in(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).check_in(student_id)
        self._seats[seat_id] = seat
        return seat

    def cancel_reservation(self, seat_id: int, student_id: Identifier) -> Seat:
        seat = self.get_seat(seat_id).cancel_reservation(student_id)
        del self._seat_by_student[student_id]
        self._seats[seat_id] = seat
        return seat

    def state_counts(self, *, include_reserved: bool = False) -> dict[SeatState, int]:
        counts = dict.fromkeys(SeatState, 0)
        for seat in self._seats.values():
            counts[seat.state] += 1
        if not include_reserved and not counts[SeatState.RESERVED]:
            del counts[SeatState.RESERVED]
        return counts

    def check_consistency(self) -> None:
        """从座位记录独立重建归属，检查布局、容量和反向索引。"""
        if len(self._seats) != self.capacity:
            raise RuntimeError("座位总数与容量不符")
        owners = {}
        for i in range(self.capacity):
            seat = self._seats.get(i)
            if seat is None or seat.seat_id != i or (seat.row, seat.column) != divmod(i, self.columns):
                raise RuntimeError(f"座位 {i} 的编号或坐标不一致")
            if seat.is_available != (seat.student_id is None):
                raise RuntimeError(f"座位 {i} 的状态与归属不一致")
            if seat.student_id is not None:
                if seat.student_id in owners:
                    raise RuntimeError("同一学生持有多个座位")
                owners[seat.student_id] = i
        if owners != self._seat_by_student:
            raise RuntimeError("学生持座索引与座位记录不一致")
