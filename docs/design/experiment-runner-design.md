# Experiment Runner 实验运行器与配置管理总体设计

状态为待总体评审。依据 [V1.2](../需求分析与系统架构设计报告.md) §2、§5、§6 和 [Statistics](statistics-design.md) §2、§7。当前仅支持 P0，沿用 308 项测试基线。批准后集中实现、内部逐步测试、统一验收。

## 1. 文件和职责

| 拟新增文件 | 职责与主要入口 |
|---|---|
| `src/seat_sim/config.py` | 将 JSON 或映射解析为冻结配置，校验并生成配置身份。入口 `load_config`、`validate_config`。 |
| `src/seat_sim/experiments/scenarios.py` | `generate_demand` 返回现有 Arrival 元组，`make_departure_policy` 构造 P0 暂离回调。 |
| `src/seat_sim/experiments/runner.py` | `build_plan`、`run_one`、`run_batch`、`summarize_batch`，管理身份、正式选择和失败隔离。 |
| `tests/test_config.py`、`tests/test_scenarios.py`、`tests/test_runner.py` | 参数、生成、单次及批量真实链路测试。 |

复用 [timing.py](../../src/seat_sim/experiments/timing.py)、Model、Collector、Metrics、Statistics 和 Descriptive。首版串行、内存交付，提供以后供 train.py 调用的 Python 接口。正式 configs、结果仓库、CSV/JSON 导出、其他策略、配对推断、Charts 和 Streamlit 留待后续，不新增强制依赖。

## 2. 配置和结果

配置使用冻结数据类及元组。批次内按场景配置列表和种子列表展开。以下业务参数须显式给出，分布方案见 §6，没有正式数值默认值。

| 对象 | 主要字段与约束 |
|---|---|
| ExperimentConfig | experiment_id、comparison_id、purpose、scenarios、seeds、metrics。编号及用途非空，主种子为不重复的整数，拒绝布尔值。汇总目标复用 MetricKey，置信水平沿用已批准的 0.95。 |
| ScenarioConfig | scenario_id、strategy_id、rows、columns、T、L、demand、absence、source、assumptions、生成规则版本。只接受 P0。行列及 T 为正整数，L 为非负整数，时间单位为分钟。注明课程模拟来源与假设。 |
| DemandSpec | 显式 Arrival 序列或生成规则二选一。生成规则含到达人数、学习时长和等待耐心分布。显式序列允许为空，学生编号唯一，到达属于 [0,T)，学习时长与耐心为正整数。 |
| AbsenceSpec | 显式关闭或指定发生概率、计量基准与时长分布。P0 暂离全程保座，无释放期限。 |
| RunOutcome | 原 ExperimentRecord、可空 RunData、实际需求元组与内容摘要、可用子种子及阶段诊断。区分生成失败和成功生成空需求。MetricsResult 只由 record.metrics 持有。 |
| BatchResult | 冻结配置、完整 ExperimentPlan、按计划排列的 RunOutcome 历史。汇总单独返回每个 MetricKey 对应的 DescriptiveSummary 元组，统计失败不丢失已完成运行。 |

启动前拒绝未知字段、非法分布、冲突槽位和不兼容策略，错误指向配置字段。计划结构错误阻止启动，单次执行错误按 §5 隔离。多个配置若占用相同 PairKey 和策略侧，须拆分 comparison_id 或实验，不能借 config_id 绕过第一阶段校验。

## 3. 身份和随机性

1. config_id 由单场景完整配置的规范化 JSON 取 SHA-256，包含策略、布局、窗口、需求与行为规则及版本。固定键序、数值表示及 UTF-8，拒绝非有限值。批次种子列表、单次种子、物理编号、计时、汇总目标不进入配置身份，避免拆散同组重复运行。
2. demand_id 在建计划时生成。生成模式使用场景、主种子、T、外生需求及潜在行为规则和版本的规范化摘要，排除策略和 comparison_id。显式模式使用规范化的实际 Arrival 序列及行为规则摘要，避免仅换种子掩盖同一外生输入。实际生成后另记 Arrival 内容摘要。相同需求身份的重跑优先重放已冻结需求，重新生成时核对摘要，冲突中止该次并记录。规则身份不能单独证明跨策略潜在行为完全相同。
3. 复用 PairKey(experiment_id, comparison_id, scenario_id, seed, demand_id)。slot_id 由配对身份和策略侧稳定生成。每次物理尝试分配独立 UUID 作为 run_id，构造 RunIdentity 并贯穿 Collector、MetricsResult 和 ExperimentRecord。不从编号反推身份。
4. [Model](../../src/seat_sim/simulation/model.py) 已按场景和主种子派生 demand、behavior、queue、selection。生成模式将闭包传给 arrivals，闭包仅用 Model 注入的 Random 生成并留存冻结需求，显式或重放模式直接传元组。暂离回调只用注入的行为流。队列和选座完全留给已有模块。记录公开 random_seeds，不读取私有随机状态、不复制派生算法、不使用全局随机数。
5. 本期仅验证同配置、种子和需求下 P0 可复现。预留 strategy_id 和需求重放接口。跨策略比较前须按稳定学生编号对齐潜在行为，不能假设不同策略消耗行为流的次数一致。

## 4. 单次、批量与汇总

| 调用 | 处理与边界 |
|---|---|
| build_plan(config) | 先生成全部 ExpectedSlot，初始 selected_run_id 为空，包括尚未执行的槽位。通过 resolve_experiment(plan, 空记录) 检查计划。P0 不自动授予配置差异。 |
| run_one(scenario, slot, *, run_id, clock_ns) | 先核对槽位及配置，建立身份、独立 Model、SimulationDataCollector(run_id) 和 DispatchTimer。初始化前可采初始快照。用 measure 包裹 initialize，再在 running 时逐次包裹 advance_one_minute。采集在计时外进行，终止后 finalize 补齐成功提交，调用 compute_metrics(data, timing=timer.result())。返回 RunOutcome。 |
| run_batch(config, …) | 串行处理计划内槽位。首跑在执行前指定本次正式 run_id，包括失败结果。重跑保留所有旧记录，须显式指定采用的尝试，禁止按结果择优。未执行槽位保持空选择。用新的冻结计划表达选择，交由 resolve_experiment 校验。 |
| summarize_batch(batch, metrics) | 每个目标调用 summarize_runs(全部记录, key, plan=最终计划)，由其内部完成 prepare_samples 和第一阶段解析。复用五字段分组、D6、排除、等权描述量和可选 Student t 区间。捕获汇总错误时附指标键和实验范围，不改选、不丢弃原记录。 |

分钟 0、T 快照、清场上限与停止条件完全由 Model 管理。计时只覆盖调度，默认沿用 DispatchTimer 的 perf_counter_ns。时钟异常保留 timing.error，不伪造阶段耗时，不改变业务状态。

## 5. 失败隔离

- 每次尝试独立捕获普通执行异常，记录 run_id、slot_id 和 ExecutionDiagnostic(stage, exception_type, message)，不吞掉用户中断。失败后不再推进或重试该分钟，继续其他独立槽位。
- 模型已失败终止时，仍尝试 finalize 和 compute_metrics，保留已发布前缀、原失败分钟及阶段。保护上限沿用 INCOMPLETE。仅 SUCCESS 可进入正式样本。
- 需求生成、构造、采集或计算异常导致没有有效 MetricsResult 时，返回带诊断的 ExperimentRecord(metrics=None)，保留可用 RunData 与首个异常。后续收尾错误另记，不伪造 FAILED 指标或成功归档。身份、计划、D6 冲突阻止不可信汇总。

## 6. 请在总体评审中决定的业务问题

| 问题 | 推荐首版方案及理由 |
|---|---|
| 到达、学习和耐心如何生成？ | 支持显式需求和离散加权生成。按连续覆盖 [0,T) 的时间段配置每分钟到达人数分布，学习时长、耐心分别独立抽样。权重有限非负、总和为正，人数允许 0。按到达分钟及批内次序编号。便于表达高低峰和手算复核，暂不假定泊松等分布。 |
| 暂离概率按什么基准？ | 建议每个实际学习分钟结算后，对仍在学习且由 Model 调用的学生做一次独立判定。命中后抽取正整数时长，返回当前分钟加时长。允许多次暂离，暂离和清场不新增判定。 |
| 重跑如何采用？ | 建议首跑执行前即指定正式编号，重跑默认只追加历史，必须由调用方明确切换正式编号。避免失败后自动择优。 |

正式座位规模、时间窗口、分布权重、暂离参数及实验种子列表留待场景评审。以上决定可合并一次审批，无需逐个小功能确认。

## 7. 内部测试与统一验收

1. 验证配置边界、规范化身份、跨种子同组、版本变化和重复槽位。固定显式需求与单一取值分布核对到达边界、学生编号、学习与耐心。
2. 小规模真实 P0 验证同种子重放、行为与需求隔离、分钟 0、T、L=0、清场完成及上限、计时错误。比较业务数据时排除物理编号与耗时。
3. 批次混入正常、失败、未完成、未执行与重跑槽位。核对历史完整、失败后续跑、选择唯一、排除原因和计数守恒，手算至少一个等权汇总并对照直接调用 Descriptive 的结果。
4. 最终统一执行专项与完整 pytest，原 308 项保持通过，核对已验收源码 SHA-256，保存真实日志与开发报告。仅使用测试夹具，不运行正式实验。
