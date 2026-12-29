# P0 Experiment Runner 核心开发与验收报告

[设计及人工决策](../design/experiment-runner-design.md) R1～R3 已落实。建议验收首版串行、内存型 Runner。Python 3.15.3、Mesa 3.5.5、SciPy 1.18.1，未改动依赖。所有数字来自测试夹具及本轮执行，未选定正式实验参数。

## 交付和调用

- [config.py](../../src/seat_sim/config.py) 的 load_config(path) 读取 UTF-8 JSON，validate_config(mapping) 接受等价映射。冻结配置校验布局、窗口、种子、来源、版本、P0、MetricKey、显式需求或连续时段及分布。权重输入为 [取值, 权重] 对的数组，合并重复值、去零、按值排序并约成整数比。相邻同分布时段合并。
- [scenarios.py](../../src/seat_sim/experiments/scenarios.py) 用 Model 提供的需求流按分钟抽人数，再为每名学生独立抽学习时长与耐心。显式 arrivals 不抽样。absence 为 null 时关闭暂离，启用时传 probability 和 duration。Model 负责资格、计时、状态和清场，行为回调只判定并返回绝对返回分钟。
- [runner.py](../../src/seat_sim/experiments/runner.py) 的 build_plan(config) 先登记全部预期槽位。单次可调用 run_one(config.scenarios[0], plan.slots[0])。run_batch(config) 在调度前为本批全部待执行槽位指定 UUID；可用 slot_ids 选子集，未执行槽位保留。run_one 的独立结果不修改原计划。
- 每次独立构造模型、计时器和采集器。capture_initial 在初始化前采集；DispatchTimer 仅包裹 initialize 和 advance_one_minute。终止后 finalize 内部补采全部已发布提交，compute_metrics 接收冻结数据及计时结果。模型失败仅收尾，不重试失败分钟。无有效结果的执行失败保留首个异常和后续诊断，不伪造指标。计划与身份冲突阻止不可信汇总。
- rerun(batch, slot_id) 为已执行槽位追加新尝试，重放已冻结的需求并校验内容摘要。若历史中没有生成成功的需求则重新生成。select_run(batch, slot_id, run_id) 返回新的正式选择快照，原历史不变。通过 resolve_experiment 校验归属。summarize_batch(batch) 按 MetricKey 返回只读映射，每个键调用一次 summarize_runs。汇总异常附加实验与指标上下文后原样抛出。

### 最小调用示例

在项目根目录令 Python 可导入 src，以下示例的配置文件路径由调用方提供。可参考[本轮示例日志](p0-runner-example.log)第二行完整测试配置。显式模式将 demand 整体换为仅含 arrivals 的对象，每项提供 student_id、arrival_time、study_duration 和 patience_minutes。

```python
from seat_sim.config import load_config
from seat_sim.experiments.runner import run_batch, summarize_batch, rerun, select_run

config = load_config(path)
batch = run_batch(config)
reports = summarize_batch(batch)
slot = batch.plan.slots[0]
history = rerun(batch, slot.slot_id)
# 仅当调用方决定切换时才执行下一行
chosen = select_run(history, slot.slot_id, history.records[-1].identity.run_id)
```

### 身份和复现

config_id 为规范化场景 JSON 的 SHA-256，批次种子与物理编号不参与。生成模式 demand_id 覆盖场景、种子、T、生成规则、版本与潜在行为规则，显式模式以规范化输入和规则为准，不随种子变化。布局、策略侧及比较组不进入需求身份。实际 Arrival 序列另存 demand_digest。改变暂离规则会改变潜在行为身份，但不改变相同种子下生成的外生到达序列。四条随机流仍由 Model 隔离。对照顺序变化及重放时排除运行编号和程序耗时。

## 实测

项目根目录复测命令：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_config.py tests/test_scenarios.py tests/test_runner.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```

| 执行 | 结果 |
|---|---|
| [配置](p0-runner-config.log) / [需求与暂离](p0-runner-scenarios.log) | 22 / 5 passed |
| [单次](p0-runner-single.log) / [批量](p0-runner-batch.log) / [汇总](p0-runner-summary.log) / [集成](p0-runner-integration.log) | Runner 分步累计 5 / 9 / 11 / 14 passed |
| [最终专项](p0-runner-unit.log) | 43 passed in 1.29s，配置 22、场景 5、运行器 16 |
| [完整回归](p0-runner.log) | 351 passed in 1.83s，原有 308 项全部通过 |

需求首轮测试误读 ExitRecord.student_id，改为已验收的 ExitRecord.student.student_id 后复测通过。日志保存复测结果。混合批次集成测试含模型失败、生成失败、未完成、成功各 1 次。成功重跑后 5 次尝试仍只有 4 个正式选择，明确切换后才纳入新样本，旧失败诊断可追溯。其他测试覆盖时钟异常、失败分钟未发布、双重诊断、重放、空需求、部分执行、JSON 到统计摘要及批次反序。

### 真实小规模运行

用 tests/test_runner.py 的 fixture_config() 调用 run_batch 和 summarize_batch。[示例输出](p0-runner-example.log)含配置、物理编号及摘要。单座、主窗 4 分钟、清场上限 2 分钟，分钟 0 到达 1 人，学习时长从 1、2、3 分钟等权抽取，耐心 2 分钟，关闭暂离。三次均 SUCCESS。

| 主种子 | 学习分钟 | 利用率 |
|---:|---:|---:|
| 1 | 2 | 2/4 |
| 2 | 3 | 3/4 |
| 3 | 2 | 2/4 |

均值 7/12 ≈ 0.583333，样本方差 1/48，标准差 0.144338，中位数 0.5，95% 双侧 t 区间 [0.224779, 0.941888]。种子 1、3 恰好抽到相同内容，生成身份不同而实际内容摘要相同。此例仅验证链路。

## 完整性与限制

以下原有模块开发前后 SHA-256 逐项一致。测试及源码均采用新增文件，另更新设计决策与新增本报告。日志由现有 Git 忽略规则保留在本地。

| 文件 | SHA-256 |
|---|---|
| collector.py | BBF2E6E2DE1FD6E58AA1046B33AB6B8B77729307DBF6368BFC5F6C1D0C64C35F |
| descriptive.py | 4976C5BC15FCE33703048906EFC0555BEBBFE4F228AA35FDE90E80D4265D6B10 |
| metrics.py | 13B4A3FA39A6D0CC8948C6A2A788630840E6D293E46240DAD80C12CC5814944B |
| statistics.py | 4D060B06A435BF866DB4B8E2DCDFBF222C9123DF34628A3F3B15D9251BE1BA55 |
| timing.py | FBA8E7AA795625D4B348EE9EE5FF71F9672EF0D81C2BA8174254DAF2D4DDB850 |
| model.py | 5300AB44999406E7B3D83DC0FEC1BF0643A7346CBB9BC11CB8B4B559EF9B86F2 |
| queue.py | 58B6E860E388E14DF9E70FC9A07688C6C81AC598060C61C843CF67577275967A |
| room.py | 8EE100DB0225CEC2EFBE50293511C7F636EFF20AAB9C9D0A1C9C10EB8BDB527A |
| seat.py | 8090F61C1FE97B3A9E47D82B0BDD6F966A9D3654D2153810C70A128826BFCC56 |
| student.py | 4F84FE76D6EC4109714A0AD16263F912364C6531A9BCCD4E4859F26E0C16ED70 |
| selection.py | 27ACCCF51994450535135DA531B687FA55BFE0341692CA7460DE6D455AD764E6 |

首版仅支持 P0、串行执行及内存历史。大批次保存所有 RunData 会随运行数量增加内存使用，未进行规模性能测试。独立进程间的历史合并和手工指定编号的全局去重需未来持久化层支持。跨策略潜在行为对齐未验证。未实现正式配置、文件仓库、CLI、其他策略、配对推断、Charts 或 Streamlit。
