# 模块七第二阶段 · Metrics 开发报告

基础指标计算与可注入的调度计时已完成，等待阶段验收。实现依据为 [Metrics 最终设计](../design/metrics-design.md)、[采集设计](../design/data-collector-metrics-design.md) 和 [V1.2](../需求分析与系统架构设计报告.md)。

## 文件与接口

| 文件 | 内容 |
|---|---|
| [metrics.py](../../src/seat_sim/analysis/metrics.py) | 冻结指标类型、运行状态判定、阶段聚合和校验 |
| [timing.py](../../src/seat_sim/experiments/timing.py) 与 experiments 包入口 | 运行层调度计时，支持替换默认单调时钟 |
| [test_metrics.py](../../tests/test_metrics.py) | 单元夹具、真实 Model 与 Collector 集成测试、时钟故障注入 |

`compute_metrics(run_data, timing=None)` 消费 Collector.finalize 返回的冻结 RunData，返回 MetricsResult。指标和等待分组是排序固定的元组，可按 name 查找。每项比例和均值包含分子、分母与样本数。分母为零时值为 None；有即时入座样本的 0 分钟等待保持数值 0。首次等待、再次等待、跨界分钟及截尾按独立视图输出。同一段在等待总量守恒校验中只用一次。

主窗口使用恰好 T 个 [0,T) 区间。T 的学习完成事件沿用 main，T 起的等待关闭沿用 clearance。初始快照和终态快照不计区间。清场独立记录实际观察分钟、完成及放弃人数、终态活动与队列人数、是否完成及原因。未完成清场的疏散总时间为 None。

SUCCESS 具备完整策略汇总资格。INCOMPLETE 和 FAILED 保留真实的有效部分和诊断。主窗中途失败或 T 提交失败时 main 为 None；已成功提交 T 后的清场异常不使主窗口失效。输入结构矛盾时抛出 ValueError。

运行层以 DispatchTimer.measure 包裹 Model.initialize 和每次 advance_one_minute，结束后将 result() 传入 compute_metrics 的 timing 参数。默认时钟为 time.perf_counter_ns，可注入测试时钟。指标计算不参与计时。时钟发生错误时报告独立诊断，调度耗时为 None，原仿真异常仍由运行层接收。首期记录总调度秒数，阶段精确值缺失时留空。疏散时间来自仿真分钟。

## 实际结果

Windows，Python 3.15.3，Mesa 3.5.5，pytest 9.2.0。开发前复跑原有 206 项通过。最终新增 18 项通过，完整回归 **224 passed in 1.22s**。

| 阶段 | 结果 | 日志 |
|---|---:|---|
| 冻结结构与状态判定 | 6 passed in 0.84s | [阶段一](p0-metrics-01.log) |
| 指标聚合与手算集成 | 10 passed in 1.05s | [阶段二](p0-metrics-02.log) |
| 等待段边界、计时与故障 | 18 passed in 0.91s | [阶段三](p0-metrics-03.log) |
| 完整回归 | 224 passed in 1.22s | [完整日志](p0-metrics.log) |

真实 StudyRoomModel 和 Collector 的手算对照通过。主窗口利用率 7/8、占用率 8/8、首次入座平均等待 2/3 分钟、学生放弃率 1/5、等待段放弃率 1/4。清场入座计入独立阶段，疏散用时 1 分钟。测试也覆盖多座竞争、T 时零区间清场放弃、保护停止、失败分钟隔离、重复计算、空样本和运行计时异常。再次排队用合成冻结夹具验证，P0 的行为范围保持原样。

## 源码完整性与交付边界

Seat、Room、StudentAgent、Selection、Queue、Model 及 Collector 的开发前后 SHA-256 均一致。没有改动原有测试或正式实验参数。本轮交付单次运行基础指标和计时辅助接口；文件导出及后续实验留待下一阶段。

项目根目录复测：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_metrics.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
