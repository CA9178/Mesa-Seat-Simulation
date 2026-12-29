# Statistics 第二阶段 A 开发报告

依据 [设计 §8](../design/statistics-design.md)。本轮新增 [descriptive.py](../../src/seat_sim/analysis/descriptive.py) 和 [test_descriptive.py](../../tests/test_descriptive.py)，不修改第一阶段文件。设计文档在本轮开始前已有未提交修改，本轮未编辑。

## 接口和边界

- MetricKey 和 SamplePoint 均为冻结、带 slots 的数据类。字段只包含标量或已冻结的身份与指标键，没有集合字段。SamplePoint 保留运行身份和原指标证据，要求样本值有限。
- MetricKey 限定 V1.2 指标、窗口、单位及等待维度。MetricContractError 报告非法组合、实际口径冲突和重复匹配。
- _extract_metric 只读指定来源。缺记录返回 None；记录存在时保留原 MetricValue，区分空值原因与有效零值。清场分钟及调度秒数以 MetricValue 适配，分子、分母和内部样本数为空。等待组同时核对窗口、结局、次数及来源。
- 测试使用真实 MetricsResult 及嵌套类型构造字段夹具，不代表实验结果。尚未进行阶段 E 的端到端集成。没有实现运行筛选、分组汇总或推断统计。

## 专项覆盖

| 设计项 | 测试函数（省略 test_ 前缀） |
|---|---|
| A01 | frozen_sample_and_key |
| A02 | utilization_and_occupancy_preserve_evidence |
| A03 | three_windows_do_not_mix |
| A04 | abandonment_units |
| A05 | wait_outcomes_and_episodes |
| A06 | clearance_wait_dimensions |
| A07 | scalar_units_and_missing_reasons |
| A08 | absent_source_null_and_zero |
| A09 | invalid_keys（8 组参数） |
| A10 | actual_contract_conflicts、actual_wait_conflicts |
| A11 | repeat_extraction_preserves_nested_input |

## 项目根目录实测

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_descriptive.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```

[专项日志](p0-descriptive-unit.log) 19 passed in 0.97s。[完整回归日志](p0-descriptive.log) 267 passed in 1.28s，包含既有 248 项及新增 19 项。日志按照现有 Git 规则保留在本地。

## SHA-256

以下 10 个原有模块和第一阶段测试文件的开发前后读数逐项一致。

| 文件 | SHA-256 |
|---|---|
| collector.py | BBF2E6E2DE1FD6E58AA1046B33AB6B8B77729307DBF6368BFC5F6C1D0C64C35F |
| metrics.py | 13B4A3FA39A6D0CC8948C6A2A788630840E6D293E46240DAD80C12CC5814944B |
| statistics.py | 4D060B06A435BF866DB4B8E2DCDFBF222C9123DF34628A3F3B15D9251BE1BA55 |
| timing.py | FBA8E7AA795625D4B348EE9EE5FF71F9672EF0D81C2BA8174254DAF2D4DDB850 |
| model.py | 5300AB44999406E7B3D83DC0FEC1BF0643A7346CBB9BC11CB8B4B559EF9B86F2 |
| queue.py | 58B6E860E388E14DF9E70FC9A07688C6C81AC598060C61C843CF67577275967A |
| room.py | 8EE100DB0225CEC2EFBE50293511C7F636EFF20AAB9C9D0A1C9C10EB8BDB527A |
| seat.py | 8090F61C1FE97B3A9E47D82B0BDD6F966A9D3654D2153810C70A128826BFCC56 |
| student.py | 4F84FE76D6EC4109714A0AD16263F912364C6531A9BCCD4E4859F26E0C16ED70 |
| selection.py | 27ACCCF51994450535135DA531B687FA55BFE0341692CA7460DE6D455AD764E6 |
| test_statistics.py | 0797A91353AE212030C819A7316F2F8163FE55C2698211A9AAFCCFFE8F2CF993 |
