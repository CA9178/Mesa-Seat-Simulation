# P0 学生智能体开发报告

第二阶段任务二 · 模块三 ｜ 依据 [V1.2](../需求分析与系统架构设计报告.md) 第 2.3、3.1、3.2、5.3 节和本轮确认的退出规则。

新增 [student.py](../../src/seat_sim/simulation/student.py)、[test_student.py](../../tests/test_student.py)、本报告、四轮分项日志及完整回归日志。Seat 和 Room 源文件的 SHA-256 与开发前一致。

## 接口与状态转换

学生构造参数为 model、student_id、arrival_time、study_duration。实际到达分钟为非负整数，计划学习分钟为正整数，均由调用方传入。构造前校验业务数据，防止失败时注册残留。is_active、has_seat、studied_time 和 is_study_complete 为只读计算属性。

| 接口 | 状态变化 | 结果 |
|---|---|---|
| start_waiting(current_time) | ARRIVED → WAITING | 首段从到达时刻开始 |
| current_wait_duration(current_time) | WAITING 保持 | 返回当前已等分钟数，截尾查询不改变历史 |
| take_seat(seat_id, current_time) | WAITING → LEARNING | 结束等待段，保存座号与学习边界，支持零等待 |
| study_one_minute(current_time) | LEARNING 保持 | 每次结算上一个完整分钟，返回剩余学习量。归零后等待外部协调完成 |
| leave_temporarily(current_time, return_time) | LEARNING → AWAY | 必须在已结算边界发起，保留座号和剩余学习量 |
| return_from_away(current_time) | AWAY → LEARNING | 不早于计划时刻，重置学习边界，不新增等待段 |
| complete_study(current_time) | LEARNING → EXITED | 仅在归零的结算边界完成，退出原因为 COMPLETED |
| abandon_waiting(current_time) | WAITING → EXITED | 结束等待段，退出原因为 ABANDONED。超时判定交给后续模型 |

WaitRecord 为冻结数据对象，记录从 1 开始的序号、起止分钟、结局和计算属性 duration。wait_history 为元组。多段追加测试使用预置历史，P0 不开放失座重排。非法业务调用抛出 ValueError，测试对照调用前后的学生字段和模型注册集合。

## Mesa 3.5.5 兼容性

在 Python 3.15.3 和真实 mesa.Model 上验证自动注册、业务编号与 unique_id 独立、构造失败不残留注册、退出及外部 remove() 注销。业务退出时 is_active 为假，但此时仍在 model.agents 中。后续 Model 需在完成学习时使用原座号协调 Room.release，再提交学生退出、归档并调用 remove()。放弃时无座位需释放。测试手动协调 Room 与学生，未实现调度。学生接口不直接修改 Room。

## 测试证据

| 阶段 | 累计通过 | 日志 |
|---|---:|---|
| 枚举及等待段 | 6 | [01](p0-student-01.log) |
| 初始化及状态约束 | 16 | [02](p0-student-02.log) |
| 等待记录、计时、暂离返回 | 24 | [03](p0-student-03.log) |
| 退出、注销及协作 | 29 | [04](p0-student-04.log) |
| Seat 25、Room 31、StudentAgent 29 | 85 | [完整 pytest 输出](p0-student.log) |

第二轮初次运行缺少 StudentAgent 测试导入，修复后复测通过。分项日志记录各轮通过结果，不能累加作为独立用例总数。测试输入与正式实验参数无关。

在项目根目录复测全部业务模块：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
