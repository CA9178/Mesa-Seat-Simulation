# 模块八第一阶段 · Statistics 数据契约开发报告

实现范围为实验身份、预期槽位、运行尝试和重跑选择校验。依据已通过评审的设计。[Statistics 设计](../design/statistics-design.md)

## 源码变更

- 新增冻结类型、结构化冲突和 resolve_experiment(plan, records)。[statistics.py](../../src/seat_sim/analysis/statistics.py)
- 新增独立契约测试及小规模真实 Model → Collector → Metrics 接口测试。[test_statistics.py](../../tests/test_statistics.py)

PairKey 固定由 experiment_id、comparison_id、scenario_id、seed、demand_id 构成。strategy_id 用于识别策略侧，purpose 和 config_id 单独核验。RunIdentity 区分主种子和已有下游种子。ExperimentRecord 通过 slot_id 关联物理尝试，核对运行身份、获批配置编号和 MetricsResult.run_id。构造阶段失败可用 ExecutionDiagnostic 保留，无需伪造指标。

配置校验以 Runner 批准的各槽位 config_id 和比较范围 ConfigurationApproval 为输入。同一配对组比较不同配置时，需要该比较范围的非空批准字段。运行实际 config_id 必须与槽位完全一致。Runner 提供配置差异授权，本阶段未接收配置正文，也无法自行核验摘要对应的逐字段配置差异。

resolve_experiment 返回计划顺序的冻结槽位结果。各槽位保留按 run_id 排序的完整尝试历史，selected 是 Runner 明确指定的物理运行。失败和未完成记录仍可追溯。已选失败尝试保持原选择，后续统计阶段再处理指标纳入。双侧均未运行的槽位保留在结果中。槽位已有尝试时，即使只有一次也需要显式选定。

冲突通过 PlanValidationError.conflicts 报告，带类型、说明及相关槽位或运行编号。多重选择以重复声明同一槽位或同一配对键的相同策略侧识别。另检查重复 run_id、跨槽位选择复用、选到别的槽位、缺失选择、未知运行及身份和配置不符。校验失败时原输入历史仍由调用方持有，可修订计划后重试。

## 实际测试

Windows、Python 3.15.3、Mesa 3.5.5、pytest 9.2.0。专项测试先于全量回归运行。真实模型测试使用小型测试夹具。

| 检查 | 结果 | 日志 |
|---|---:|---|
| 数据契约及关联规则 | 20 passed in 0.94s | [首轮专项](p0-statistics-01.log) |
| 补充用途与批准冲突后复测 | 22 passed in 0.88s | [最终专项](p0-statistics-unit.log) |
| 既有 224 项加新增 22 项 | 246 passed in 1.22s | [完整回归](p0-statistics.log) |

## 源码 SHA-256

以下开发前后均一致。

| 文件 | SHA-256 |
|---|---|
| seat.py | 8090F61C1FE97B3A9E47D82B0BDD6F966A9D3654D2153810C70A128826BFCC56 |
| room.py | 8EE100DB0225CEC2EFBE50293511C7F636EFF20AAB9C9D0A1C9C10EB8BDB527A |
| student.py | 4F84FE76D6EC4109714A0AD16263F912364C6531A9BCCD4E4859F26E0C16ED70 |
| queue.py | 58B6E860E388E14DF9E70FC9A07688C6C81AC598060C61C843CF67577275967A |
| model.py | 5300AB44999406E7B3D83DC0FEC1BF0643A7346CBB9BC11CB8B4B559EF9B86F2 |
| selection.py | 27ACCCF51994450535135DA531B687FA55BFE0341692CA7460DE6D455AD764E6 |
| collector.py | BBF2E6E2DE1FD6E58AA1046B33AB6B8B77729307DBF6368BFC5F6C1D0C64C35F |
| metrics.py | 13B4A3FA39A6D0CC8948C6A2A788630840E6D293E46240DAD80C12CC5814944B |
| timing.py | FBA8E7AA795625D4B348EE9EE5FF71F9672EF0D81C2BA8174254DAF2D4DDB850 |

复测命令：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_statistics.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```

## 验收修复记录：直接构造结果的不可变性

原先直接传入列表时，冻结字段仍引用外部列表。两个新增测试在修复前均复现了问题。现在两个类在 `__post_init__` 中分别将唯一的集合字段 `SlotResolution.attempts` 和 `ExperimentResolution.slots` 转为元组，并校验元素类型。`slot` 和 `selected` 也校验冻结对象类型，后者允许为空。保留原构造参数及顺序，未改动解析、配对、冲突或重跑规则。

- `test_slot_resolution_freezes_direct_attempts_list` 验证清空来源列表后历史与选择保持不变，拒绝字段重赋值、元素写入及错误字段类型。
- `test_experiment_resolution_freezes_direct_slots_list` 验证清空来源列表后槽位保持不变，拒绝字段重赋值、槽位及嵌套历史写入和非法元素。

[专项复测](p0-statistics-freeze-unit.log) 24 passed in 0.98s，[完整回归](p0-statistics-freeze.log) 248 passed in 1.43s。上表 9 个文件的 SHA-256 均与基线一致。
