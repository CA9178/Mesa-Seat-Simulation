# P0 自习室管理模块开发报告

第二阶段任务二 · 模块 2 ｜ 依据 [V1.2 设计报告](../需求分析与系统架构设计报告.md) 第 2.3、3、5.3、5.4 节及已确认的零基编号规则。

## 实现

[Room](../../src/seat_sim/simulation/room.py) 管理矩形座位布局和学生持座索引，复用 [Seat](../../src/seat_sim/simulation/seat.py) 的不可变快照及状态转换。行数和列数由调用方传入，没有默认实验规模。编号、行和列从 0 开始，按行排列，满足 `seat_id = row * columns + column`。

| 属性或接口 | 行为 |
|---|---|
| Room(rows, columns) | 行列须为正整数，初始化全部空闲座位 |
| rows、columns、capacity、seats | 只读属性，容量为行列乘积。seats 为实时只读映射 |
| get_seat(seat_id) | 返回当前 Seat。编号类型错误抛 ValueError，整数编号不存在抛 KeyError |
| available_seats() | 返回按编号排列的空闲座位元组，后续变更不影响原快照 |
| assign(seat_id, student_id) | 调用 Seat.occupy 生成候选记录，检查学生未持座后提交 |
| hold、resume、release | 参数顺序同 assign。暂离和返回保留原持座索引，完成释放后移除索引。四种变更均返回新 Seat |
| state_counts() | 返回 FREE、OCCUPIED、HELD 三态计数，包含零值 |
| check_consistency() | 验证容量、编号和坐标、座位归属及反向索引。成功返回 None，内部不一致抛 RuntimeError |

非法状态转换、错误归属或重复持座抛 ValueError，校验失败时保留原记录。P0 中空闲、在座及暂离保留数量之和等于容量。暂离座位仍归原学生，不计为空闲。此处一致性检查只涉及座位与学生编号，未引入 StudentAgent、队列、预约或分钟调度。

## 验证

Python 3.15.3，pytest 9.2.0。编码前原 Seat 25 项通过，编码后 [Room 测试](../../tests/test_room.py) 31 项和 [Seat 回归测试](../../tests/test_seat.py) 25 项全部通过，共 56 项，含参数化用例。见[详细日志](p0-room.log)。

重点验证非方形布局换行、零编号、只读视图与历史快照、三态守恒、满座、原人返回、释放后重新分配、拒绝重复持座及错误操作不改变索引。另通过故意损坏内部集合验证缺座、错位、重复归属和残留索引可被发现。测试尺寸仅用于构造用例。

在项目根目录复测：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_room.py tests/test_seat.py
```

开发前后 seat.py 的 SHA-256 均为 `8090F61C1FE97B3A9E47D82B0BDD6F966A9D3654D2153810C70A128826BFCC56`。
