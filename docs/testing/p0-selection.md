# P0 模块四 · 随机选座开发报告

依据 [V1.2 第 2.4 节](../需求分析与系统架构设计报告.md) 和本轮确认的升序规则完成[单轮选座](../../src/seat_sim/strategies/selection.py)与[测试](../../tests/test_selection.py)。新增策略包入口、实现、测试、本报告及下列日志。Seat、Room、StudentAgent 的开发前后 SHA-256 均一致。

## 实测结果

Windows，Python 3.15.3，pytest 9.2.0。完整回归 **117 passed in 0.94s**，其中 Seat 25、Room 31、StudentAgent 29、Selection 32。各阶段数字为当时累计通过数。

| 步骤 | 通过 | 输出 |
|---|---:|---|
| 不可变记录 | 1 | [01](p0-selection-01.log) |
| 输入校验 | 16 | [02](p0-selection-02.log) |
| 共享快照初选 | 17 | [03](p0-selection-03.log) |
| 原队序决胜 | 18 | [04](p0-selection-04.log) |
| 两类竞争计数 | 21 | [05](p0-selection-05.log) |
| 串行补选 | 25 | [06](p0-selection-06.log) |
| 随机流、输入保护、分配唯一性与外部提交 | 32 | [07](p0-selection-07.log) |
| 全部业务模块回归 | 117 | [完整输出](p0-selection.log) |

## 关键验算

可控 mock 测试使用队序 Z、B、C、D、E、F，输入座号顺序为 5、3、4、1、0、2。六次初选均看到同一升序快照，依次选择 4、1、1、4、1、5。Z、B、F 先获首选，C、D、E 依原队序补选。各次补选候选为 (0, 2, 3)、(0, 3)、(0)，最终按队序分得 4、1、2、3、0、5。座位 1 和 4 合计 **2 次竞争事件、3 人次失败**。补选未增加计数。

真实 random.Random 测试反转输入座位顺序，固定种子的完整结果和随机流终态一致。交错执行两条选座流与分别执行一致，需求流和全局随机状态未变。非法输入和空轮不消耗随机数。独立协作测试验证提交前 Room、学生和原快照均未变化，外部提交后归属一致。以上均为测试夹具，未开展正式实验。

## 使用边界与复测

`select_seats(eligible_student_ids, available_seats, rng)` 接收按原队序筛好的编号、空座快照和专用随机流，返回不可变 SelectionResult，含初选、最终方案和两类计数。人数超过空座数时抛出 ValueError。上游负责资格筛选、每分钟仅调用一次、随机流分离和提交方案。未实现 FIFO、调度器及其他策略。

项目根目录执行：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
