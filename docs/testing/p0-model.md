# P0 模块六 · Model Scheduler 开发报告

实现依据为 V1.2 §2.3、§2.4、§3.1、§3.2 以及模块六评审后确认的约束。[V1.2](../需求分析与系统架构设计报告.md)

本轮新增模型、独立测试、分阶段日志、完整日志和本报告。Seat、Room、StudentAgent、Selection、FIFO 五个源码文件开发前后的 SHA-256 一致。模型输出为内存中的原始记录，供后续数据采集模块使用。[模型源码](../../src/seat_sim/simulation/model.py) · [测试源码](../../tests/test_model.py)

## 模块接口

| 接口 | 输入与行为 |
|---|---|
| `StudyRoomModel(scenario_id=…, seed=…, rows=…, columns=…, T=…, L=…, arrivals=…, departure_policy=…)` | 关键字参数。T 是正整数，L 是非负整数。需求可传 Arrival 序列，也可传接收专用 Random 的生成函数。构造时冻结需求并校验，实际到达时才注册学生 |
| `Arrival(student_id, arrival_time, study_duration, patience_minutes)` | 单次访问需求。学生编号全程唯一，到达在 [0,T)，学习时长和耐心为正整数分钟 |
| `departure_policy(t, student_snapshot, rng)` | 可选外部行为函数，返回计划返回分钟或 None。回调结果在暂离提交前验证。显式传入 None 或省略时无暂离请求 |
| `initialize()` | 在 Mesa 时间 0 处理业务边界 0。重复调用拒绝 |
| `advance_one_minute()` | 通过 Mesa 3.5.5 捕获的 step 包装器推进一分钟。对外 step 也经过同一运行检查 |
| `check_consistency()` | 在业务提交完成后核对学生注册、持座、队列、超时及双向映射 |
| `main_snapshot`、`final_snapshot` | 冻结的截止边界及正常终止边界快照。队列条目的起点和快照分钟可用于截尾等待计算 |
| `intervals`、`events`、`exits` | 区间状态、瞬时事件和退出记录。区间可能包含不可变的 SelectionResult |
| `failure`、`stop_reason`、`clearance_minutes` | 失败分钟、阶段、异常类型和消息，以及终止原因与已完成的清场时长。保护停止时清场时长为 None |
| `random_seeds` | 只读的四个初始种子映射。需求、行为、选座分别持有 Random 实例，FIFO 用队列子种子独立派生每分钟随机流 |

模型入口为 initialize 和 advance_one_minute。直接以 Mesa 的 run_for、run_until 或外部事件改变时钟超出本模块的运行契约。未安装新依赖或设定正式实验参数。

## 调度与终止

每个边界依次结算学习、处理新暂离、原座返回、预约签到位置、预约失效位置、超时与到达、FIFO 与选座、核验与记录。两个预约位置在 P0 为空操作。阶段 7 每分钟最多计算一轮方案，依队序执行 Room.assign、StudentAgent.take_seat、FIFO 确认出队。单次区间记录写出 start 和 end，边界 t 产生 [t,t+1) 样本，下次边界 t+1 结算该区间。

在 T 结算最后一个主窗口区间后，立即保存不可变快照。恰在 T 学完的退出归入主窗口。恰在 T 才超时或获座的学生在主窗口快照里仍处于等待。清场沿用同一队列及原截止期限，继续服务在场学生。T+L 结算已经历区间，处理该边界返回与超时，终止前不会发起下一轮分配。L=0 时只处理 T 边界，无清场区间。保护停止保留原座和未完成学生状态。

退出先更新业务状态并生成归档快照，再调用 Mesa remove。事件、退出和区间结果以分钟为单位发布。提交异常时登记故障、终止运行并抛出原异常，失败分钟的待发布结果丢弃。已经执行的 Room 或学生状态修改保留现场，供定位故障。T 的边界快照在后续清场处置异常时仍可查看。

## 实测

Windows，Python 3.15.3、Mesa 3.5.5、pytest 9.2.0。编码前原有 158 项通过，最终 **188 项通过**，包含新增 30 项。

| 检查 | 通过数 | 日志 |
|---|---:|---|
| 模型输入、需求生成及种子 | 15 | [01](p0-model-01.log) |
| 时钟、八阶段、竞争、清场和异常 | 25 | [02](p0-model-02.log) |
| 完整运行复现、随机流与终止边界 | 29 | [03](p0-model-03.log) |
| 新增用例与五个模块回归 | 188 | [完整 pytest 输出](p0-model.log) |

完整回归还验证了清场出错时 T 快照的保留。其他重点场景包括学习完成优先于暂离、座位释放时超时者仍放弃、实际分配后确认出队、学习者与暂离者分状态计时、错误持座检出及失败后禁止重复提交。用例中的时间、容量、种子和需求均为测试输入。

在项目根目录复测：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
