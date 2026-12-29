# 模块七第一阶段 · DataCollector 开发报告

交付基础采集，等待阶段验收。依据已评审的模块七设计及 V1.2 的分钟区间和窗口归属。[设计](../design/data-collector-metrics-design.md) · [V1.2](../需求分析与系统架构设计报告.md)

## 文件及范围

新增分析包入口、Collector 源码、独立测试、本报告及两份实际 pytest 日志。日志匹配项目已有的忽略规则，本地可直接查看。六个已验收模块的源码开发前后 SHA-256 一致，包括 model.py。依赖和项目配置保持现状。Metrics、CSV/JSON 导出与计时接口留待后续阶段。[源码](../../src/seat_sim/analysis/collector.py) · [测试](../../tests/test_collector.py)

## Model 对接

组合层为单次运行创建 SimulationDataCollector(run_id)。如需分钟 0 的初始状态，在 Model.initialize 前调用 capture_initial(model)。随后调用 Model.initialize 和 advance_one_minute，并在每次成功返回后调用 capture(model)，得到新发布的区间、事件、退出记录及首次出现的 T 或终态快照。也可在运行结束直接调用 finalize(model) 一次性读取。初始化快照是独立边界，[0,1) 仍只采集一个分钟区间。

capture 使用三个列表游标，先核对新退出编号、区间的连续性和阶段，再整批提交。每个学生只归档一次，同一分钟可收集多个退出。finalize 核对已采集前缀与 Model 的完整发布列表，返回冻结 RunData，包含运行编号、T/L、容量、随机子种子、三个记录元组、边界快照、停止原因及失败详情。成功终止时还核对区间总数与边界存在性。

采集结果复用 Model 的冻结值对象，分别持有独立容器；它既不会引用 Model 的可变列表，也不会保存活动 Agent 或 Room 视图。用 capture 逐条读取与 finalize 一次读取在同一配置下结果一致。无需新增 Model 回调。分钟失败前未发布的内部暂存不会进入结果。若 Model 已因故障终止，调用方可以在捕获异常后调用 finalize，得到标有 failed 的诊断前缀，供后续处理识别。

退出和瞬时事件的阶段直接沿用 Model 提供的 phase。T 同刻的完成可归 main，超时放弃归 clearance。保护停止保留未完成学生与队列，clearance_minutes 沿用 None。采集器负责保存原始事实，指标计算和导出独立进行。

## 实际验证

Windows，Python 3.15.3、Mesa 3.5.5、pytest 9.2.0。开发前原 188 项通过，新增 collector 13 项通过，完整回归 **201 passed in 1.23s**。[采集器测试日志](p0-collector-unit.log) · [完整 pytest 日志](p0-collector.log)

用真实 StudyRoomModel 验证分钟 0、阶段边界、T 与终态快照、空到达及保护停止；验证同分钟 3 名学生退出全部采集，混合类型编号独立，以及重复退出整批拒绝。故障注入让 Model 在暂存真实完成记录后失败，Collector 仅返回已发布的前缀。快照测试还验证后续业务状态和源列表变动不会改变已取得的数据集。

在项目根目录复测：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
