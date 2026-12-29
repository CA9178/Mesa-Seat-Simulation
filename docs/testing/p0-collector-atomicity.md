# DataCollector 分钟发布原子性修复报告

## 实现与兼容性

检查了 Model、Collector 和现有测试中分钟、事件、退出及终止状态的全部读取位置。Model 先构造冻结的 MinuteCommit，包含本边界的事件元组、退出元组、可选区间及终止信息，再用一次内置列表追加发布。准备过程中只生成局部值，追加是唯一发布点。Collector 通过 published_minutes 读取同一批完整提交，再校验批次并推进分钟游标。

T 主窗口快照仍在阶段 1 后、阶段 2 前冻结，保留独立的边界诊断语义。即使后续提交失败，T 快照仍可查看。完成或保护停止的终态快照、停止原因和清场时长从最后一次成功提交读取。失败沿用 Failure 诊断，保留此前成功提交的分钟。原子范围为对外发布记录，业务阶段已经发生的座位或学生变化仍保留供诊断。

capture(model)、finalize(model)、CaptureBatch 与 RunData 的正常调用和返回结构保持兼容。Model 的 intervals、events、exits 保留列表式读接口，返回由已提交记录生成的独立列表。修改返回列表不再改写 Model 的发布记录。原有测试全部保留，重复退出和已读序列缩短的故障改从内部提交日志注入，保留原测试意图。

[Model](../../src/seat_sim/simulation/model.py) · [Collector](../../src/seat_sim/analysis/collector.py) · [专项测试](../../tests/test_collector_atomicity.py) · [既有 Collector 测试](../../tests/test_collector.py)

## 故障注入与测试结果

| 场景 | 实测 |
|---|---|
| 事件冻结后，冻结退出记录时异常 | 校验阶段已成功，发布日志保持此前完整前缀 |
| 事件与退出均已准备，区间构造异常 | 发布日志无失败分钟的事件、退出或区间 |
| MinuteCommit 已完整构造，发布日志追加失败 | 在注入点读取 Collector 仍只见前两次提交，finalize 返回 failed 与相同的历史数据 |
| T 终止提交追加失败 | 主窗口快照仍存在，终态快照和成功清场耗时均未发布 |
| 正常终止，同一分钟两人退出 | 两笔退出均保留，逐步 capture 与一次性 finalize 结果一致，兼容列表读投影与正式结果一致 |

先执行专项 **5 passed in 0.96s**，再执行完整回归 **206 passed in 1.17s**，包括修复前的 201 项。环境为 Windows、Python 3.15.3、Mesa 3.5.5、pytest 9.2.0。[专项日志](p0-collector-atomicity-unit.log) · [完整日志](p0-collector-atomicity.log)

## SHA-256

| 文件 | 核验结果 |
|---|---|
| seat.py | 8090F61C1FE97B3A9E47D82B0BDD6F966A9D3654D2153810C70A128826BFCC56，前后一致 |
| room.py | 8EE100DB0225CEC2EFBE50293511C7F636EFF20AAB9C9D0A1C9C10EB8BDB527A，前后一致 |
| student.py | 4F84FE76D6EC4109714A0AD16263F912364C6531A9BCCD4E4859F26E0C16ED70，前后一致 |
| selection.py | 27ACCCF51994450535135DA531B687FA55BFE0341692CA7460DE6D455AD764E6，前后一致 |
| queue.py | 58B6E860E388E14DF9E70FC9A07688C6C81AC598060C61C843CF67577275967A，前后一致 |
| model.py（修复前） | 0E1BC9C6B4E5DF1B859BB545895B59E7656ECBE9E683D245195C184BA98B18A9 |
| model.py（修复后） | 5300AB44999406E7B3D83DC0FEC1BF0643A7346CBB9BC11CB8B4B559EF9B86F2 |

项目根目录复测：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_collector_atomicity.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
