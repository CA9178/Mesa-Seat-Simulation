# Statistics 第二阶段 A～F 开发与验收报告

## Persistence 验收后的 A～F 复验与补充

本轮基线为 431 项。复用已有 descriptive.py 和专项测试，按 [设计第 7～9 节](../design/statistics-design.md) 核对。下方旧阶段报告及其数量为历史记录。

|阶段|接口、规则与本次证据|
|---|---|
|A|冻结 MetricKey 指定名称、窗口、单位、版本和等待组及维度。_extract_metric 唯一匹配 main、clearance、run 的目标来源。SamplePoint 保留身份、值、分子、分母、内部样本数。新增 test_metric_conflict_identifies_selected_attempt，核对 MetricContractError 的异常备注包含所选 slot_id、run_id 和指标键。|
|B|prepare_samples(records, metric, *, plan) 复用 resolve_experiment，按实验、用途、场景、策略、配置分组。保留空槽、未采用尝试及诊断。正式选定数等于成功、失败、未完成和执行失败之和。成功再分有效、缺失及无效。缺失字段与 None 分列原因，零有效，非法类型和非有限值排除。同一摘要跨比较组复用需求时抛出冲突。|
|C|summarize_runs(records, metric, *, plan, confidence_level=0.95) 返回冻结 DescriptiveSummary 元组。有效运行各占一份，均值 Σx/n，样本方差 Σ(x−均值)²/(n−1)，标准差为方差平方根。排序取中位数，偶数取中间两数均值。原始分子分母只供追溯。|
|D|双侧区间为均值 ± t(0.975,n−1) × 标准差/√n。空组描述量为空，单样本仅均值和中位数可用，零方差区间退化为点。正方差延迟加载 SciPy，模拟依赖缺失时保留描述量与 SCIPY_UNAVAILABLE。|
|E|新增 test_real_p0_restored_selection_and_windows。真实 P0 经 Runner、Collector、Metrics 和 ExperimentStore 重开后，两个槽位三次尝试仅选两次。单人学三分钟，主窗两分钟，main、clearance、run 完成人数均值依次 0、1、1。显式换选后核对纳入与排除的 run_id 对调，逆序输入等值且原批次未改动。|
|F|项目根目录执行下列命令。逐项对照 p0-persistence.log，原 431 项全部保留，本轮增加上表两项。|

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_descriptive.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```

[专项日志](p0-descriptive-current-unit.log) 62 passed in 1.61s。[完整回归日志](p0-descriptive-current.log) 433 passed in 9.14s。两份日志按 Git 规则忽略。

本轮修改 src/seat_sim/analysis/descriptive.py、tests/test_descriptive.py 和本报告。descriptive.py 开始时已有预约事件支持。本轮仅补充冲突诊断，最终 SHA-256 为 BB127771F8A9C4A3C36044E7A3DB36538AC38C050C639EF81976F86952AA2ED3。其余 23 个源码文件哈希均匹配 Persistence 报告。原工作区已有其他阶段改动，未提交。

## 阶段 F 最终回归

**建议通过第二阶段验收，保留一项诊断改进。** 没有发现影响样本纳入或公式正确性的故障。未修改源码、测试、配置及依赖，未执行正式实验。

### 本轮证据

2026-12-29 在项目根目录执行，时间为本机 UTC+08:00。Python 3.15.3、pytest 9.2.0、SciPy 1.18.1。执行前两份 F 日志均不存在。本轮直接保存两个进程的标准输出，退出码均为 0。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests | Set-Content -Encoding UTF8 docs/testing/p0-descriptive-f.log
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_descriptive.py | Set-Content -Encoding UTF8 docs/testing/p0-descriptive-f-unit.log
```

| 日志 | 启动至最后写入 | pytest 结果 | 日志 SHA-256 |
|---|---|---|---|
| [完整回归](p0-descriptive-f.log) | 17:15:03.861–17:15:06.272 | 308 passed in 1.65s | AC07F5F291DA63714FC1D92B3EED07790B13BA45653950C3A305DEA9488538A9 |
| [专项](p0-descriptive-f-unit.log) | 17:15:06.327–17:15:08.344 | 60 passed in 1.27s | F8E71EB98843CE0E1C68A198C6F9F2317061893125E1F244A2A4AFEBB10DC73F |

逐行核对 PASSED 条目为 308 和 60，与各自尾部汇总一致。完整日志中 60 个唯一 Descriptive 用例编号与专项日志差集为空。专项已包含在完整回归中。后续 A～E 各节日志均为原阶段的历史记录。

### 核查结果

| 阶段 | 证据与结论 |
|---|---|
| A | descriptive.py 第 55～161 行。test_actual_contract_conflicts、test_actual_wait_conflicts 等通过。窗口、单位、版本和等待维度冲突被拒绝，缺失、空值与零值可区分。 |
| B | 第 165～338 行。test_group_counts_and_reasons、test_selected_attempt_only_and_history_preserved、test_reused_demand_across_comparisons_rejected 等通过。五字段分组、显式选择、空组、计数守恒与 D6 符合设计。 |
| C | 第 407～419 行。test_run_statistics_by_hand、test_unequal_denominators_have_equal_run_weights 等通过。运行等权，方差分母 n−1，奇偶中位数、空组、单样本、零方差符合设计。 |
| D | 第 341～404 行。test_real_student_t_interval、test_missing_scipy_preserves_statistics 和 test_degenerate_interval_without_scipy 等通过。实测 t 分位数及模拟导入失败，描述量保留，零方差不依赖 SciPy。未在卸载 SciPy 的独立环境中复测。 |
| E | 原 6 项真实链路测试通过，包括 test_real_two_metrics_from_minute_records 和 test_real_replay_and_random_stream_isolation。手算过程见 E 节。 |

### 附加只读核查与遗留风险

- 使用既有夹具在内存中组合 11 个槽位、11 次尝试。10 个选定运行中成功 7、失败 1、未完成 1、执行失败 1。成功中有效 3、缺失 2、无效 2。另有 1 个未运行槽位和 1 次未采用尝试。全部 9 种 ExclusionReason 均出现，逐条核对槽位和运行身份，未运行项 run_id 为空。指标键和分组保存在所属摘要中。
- 递归遍历 prepare_samples 和 summarize_runs 上述输出的全部字段，覆盖 11 种冻结且带 slots 的数据类。集合均为元组，叶子为标量、字符串枚举或 None。原序、反序和循环移位后的计划及记录输出相等。检查针对正常接口产物，不涵盖绕过类型约束的任意直接构造。
- **追溯限制**：PlanValidationError 提供结构化冲突，D6 消息列出双方比较组、槽位与运行。部分 MetricContractError 仅描述冲突类型。实测 definition_version 不匹配时抛出“指标定义版本冲突”，未附 run_id 或 slot_id。汇总中止，不会混入错误口径。批量定位仍需对照输入，建议后续补充身份和指标键。本轮未修改。合法输出的顺序确定性不保证多项非法输入的错误消息顺序固定。

### SHA-256 与 Git

13 个全文件哈希均与本报告原有基线匹配，包括 A 表的 10 个模块和 test_statistics.py，以及 descriptive.py（D 版 4976C5BC15FCE33703048906EFC0555BEBBFE4F228AA35FDE90E80D4265D6B10）和 test_descriptive.py（E 版 257F4FB2A39BA8D65E99A7B1AEC2A270E7E4116D04755D74594F8BA3B841FFD8）。

开始时仅 docs/design/statistics-design.md 有既有未暂存修改，本轮未编辑。F 仅更新本报告并保存两份本地日志，日志按现有规则忽略。src 和 tests 相对 HEAD 无差异，暂存区无变更。

## 阶段 E 真实模块集成

仅扩展 [test_descriptive.py](../../tests/test_descriptive.py)，不修改业务实现。测试夹具 real_trial 用计划中的场景、种子和显式运行编号创建真实 StudyRoomModel 与 SimulationDataCollector，初始化后 capture，停止后 finalize。逐次对比 Model 与 RunData 的区间记录，调用 compute_metrics，将原结果封装为 ExperimentRecord，经过 resolve_experiment、prepare_samples 和 summarize_runs 验证身份与样本。以下小规模参数仅用于测试。

### 从原始分钟记录手算

单座 T=4、L=2，学生在 0 到达，分别学习 1、2、3 分钟。分钟 1 尚未完成者暂离，分钟 2 返回。每行按时间顺序核对四个主窗区间的座位状态。

| 运行 | [0,1) | [1,2) | [2,3) | [3,4) | 利用率 | 占用率 |
|---|---|---|---|---|---:|---:|
| r1 | 在座 | 空闲 | 空闲 | 空闲 | 1/4 | 1/4 |
| r2 | 在座 | 保留 | 在座 | 空闲 | 2/4 | 3/4 |
| r3 | 在座 | 保留 | 在座 | 在座 | 3/4 | 4/4 |

三次运行等权，利用率只计在座，占用率另计保留。平方离差和分别为 1/8 和 7/24，除以 2 得样本方差。df=2，双侧 95% 临界值 4.30265273，半宽为临界值乘以标准差再除以 √3。逐项断言通过，未截断比例区间。

| 指标 | 均值 | 方差 | 标准差 | 中位数 | 95% 区间 |
|---|---:|---:|---:|---:|---|
| 利用率 | 0.5 | 1/16 | 0.25 | 0.5 | [−0.121034428, 1.121034428] |
| 占用率 | 2/3 | 7/48 | 0.381881308 | 0.75 | [−0.281979092, 1.615312425] |

### 新增测试与隔离结果

| 测试（省略 test_real_） | 实际结果 |
|---|---|
| identity_and_frozen_chain | 运行编号、五字段键、冻结快照、指标及正式样本一致。 |
| outcomes_and_explicit_retry | 3 槽位 4 次尝试，正式成功、失败、未完成各 1 次。第八阶段注入故障，失败历史可追溯。改选历史失败后有效数为 0。 |
| two_metrics_from_minute_records | 原始状态、逐次分子分母、四项描述量及区间均符合上表。 |
| waiting_equal_weights_zero_and_missing | 等待均值 0/1 与 1/2 等权得到 0.25。零到达运行的等待均值缺失，但利用率 0 有效。 |
| nonfinite_fault_is_metric_local | 正常仿真未产生 NaN。在真实结果副本的利用率字段注入 NaN，仅排除该指标，占用率仍为 0.25。 |
| replay_and_random_stream_isolation | 统计前后需求、行为、选座三个持久随机流状态一致。队列按分钟派生临时流，通过四个初始种子和完整重放记录核对。两次物理运行仅归一化 run_id 后比较 RunData 和 MetricsResult。 |

### 实测与完整性

按 A 的根目录命令执行。[专项日志](p0-descriptive-e-unit.log) 60 passed in 1.44s。[完整日志](p0-descriptive-e.log) 308 passed in 1.62s，原基线 302 项全部通过。日志受现有 Git 忽略规则管理。

开发前后 11 个业务与分析源码文件及 test_statistics.py 全文件 SHA-256 均一致。descriptive.py 保持 D 表中的 4976C5BC15FCE33703048906EFC0555BEBBFE4F228AA35FDE90E80D4265D6B10。与 HEAD 对比，原 35 个测试及辅助函数定义的 AST SHA-256 均为 ee22827cbe86304f52a4ebdebaab02b7d80c172a4b83eabcd5cf615e4935e569。test_descriptive.py 扩展后全文件 SHA-256 为 257F4FB2A39BA8D65E99A7B1AEC2A270E7E4116D04755D74594F8BA3B841FFD8。

本轮未发现需要修复的业务问题。未执行正式实验，未进入 F。

## 阶段 D 双侧 Student t 均值置信区间

`summarize_runs(records, metric, *, plan, confidence_level=0.95)` 保留原调用方式。即使计划为空也拒绝非数值、布尔值及不在 (0,1) 内的置信水平。冻结摘要以 confidence_interval 保存上下界元组或 None，并提供 confidence_level、interval_method、degrees_of_freedom、standard_error、critical_value、interval_degenerate 和 interval_reason。

沿用 C 的等权均值和样本标准差。n≥2、方差为正时延迟导入 scipy.stats.t，使用 ppf((1+置信水平)/2, n−1) 乘以 std/√n 得到半宽，均值分别减、加半宽得到端点，不截断。n=0、1 分别标记 NO_SAMPLES、INSUFFICIENT_SAMPLES。零方差直接返回 (均值, 均值)。SciPy 导入失败标记 SCIPY_UNAVAILABLE，保留描述统计。非正或非有限临界值、非有限或反转端点标记 NUMERICAL_ERROR。

### D 实测

按 A 的两条命令从项目根目录执行。[专项日志](p0-descriptive-d-unit.log) 54 passed in 1.41s，含 A～C 原有 35 项与新增 19 项。[完整回归日志](p0-descriptive-d.log) 302 passed in 1.59s，原基线 283 项全部通过。两份日志按现有 Git 规则留在本地。

- 本机 SciPy 1.18.1，默认 95% 双侧区间手算对照通过。[1,3] 的 df=1，半宽约 12.706205。[1,2,3] 的 df=2，临界值约 4.302653，区间约 (−0.484138, 4.484138)。另核对 90% 区间、乱序、重复及冻结输出。
- 模拟 scipy.stats 无法导入，验证正方差降级及全零、恒为 5 的退化区间。另覆盖无样本、单样本、非法水平和异常临界值。未修改依赖，未执行正式实验。

### D 完整性核对

10 个原有源码文件和 test_statistics.py 的开发前后 SHA-256 与 A 表一致。两个扩展文件开发前与 C 表一致。A、B 定义区按 C 表方法复算仍为 6fe8b2f4dd58dcfab2c94a7a9ce3959c3a765463497aaf3301d00e25ed2fd4f9。

阶段 C 的 DescriptiveSummary、_summarize_group 和 summarize_runs 为传递置信水平及生成区间做了扩展。与 HEAD 对比，剔除新增 confidence_level 关键字后，_summarize_group 函数体的 AST SHA-256 均为 313d1d9249f2fa943047f7cb291865d0c19b8b222bf21dc026bbd9153a19abb2。A～C 既有测试定义的 AST SHA-256 均为 417d3159ec90e628ebd018d3cc23095b173d88b5554674ae2bd7d8f8bdd51784。

| 文件 | 阶段 D 完成后全文件 SHA-256 |
|---|---|
| descriptive.py | 4976C5BC15FCE33703048906EFC0555BEBBFE4F228AA35FDE90E80D4265D6B10 |
| test_descriptive.py | 43DD96502E978850AA72E1AB4B26C45857847E56B766F031CAA42FF68F0B895A |

## 阶段 C 描述统计

按设计 §3、§7、§9 在 descriptive.py 中增加 `summarize_runs(records, metric, *, plan)`。调用一次 prepare_samples，按原顺序返回冻结 DescriptiveSummary 元组。摘要继承 SampleGroup，保留分组、指标、样本、计数和排除记录，n 取 counts.valid_count。未实现置信区间。

仅使用每次有效运行的 value，按运行等权。标准库 statistics.mean 和 median 计算均值和中位数，statistics.variance 用 n−1 作分母，math.sqrt 对样本方差开方。空组四项均为 None，单样本仅返回均值及中位数。零方差的标准差为 0。

| 测试 | 核对结果 |
|---|---|
| test_run_statistics_by_hand（6 项） | [1,2,3] 均值及中位数 2，方差和标准差 1。[1,2,3,4] 中位数 2.5、方差 5/3。另覆盖单值 7、单值 0、全零及乱序非对称样本 [9,1,2]。 |
| test_empty_summary_preserves_exclusions | 空组保留缺失及未运行记录，计数与 B 一致。 |
| test_unequal_denominators_have_equal_run_weights | 1/2 与 90/100 等权，均值与中位数 0.7，方差 0.08。 |
| test_summary_determinism_isolation_and_frozen_input | 乱序和重复计算等值，输入不变，输出冻结。策略及利用率、占用率分别汇总。 |

项目根目录沿用下方 A 阶段命令。[专项日志](p0-descriptive-c-unit.log) 35 passed in 0.94s，含新增 9 项。[完整回归日志](p0-descriptive-c.log) 283 passed in 1.33s，原基线 274 项全部通过。日志按既有规则保留在本地。

### C 完整性核查

开发前后 10 个原有模块及 test_statistics.py 的 SHA-256 均与阶段 A 表一致。两个扩展文件开发前与 B 的开发后哈希相符。排除导入及新增 C 段，统一 LF 并去掉段末空白后，A、B 合并定义区与 HEAD 的 SHA-256 逐项一致。

| 文件 | A、B 定义区 SHA-256 | C 完成后全文件 SHA-256 |
|---|---|---|
| descriptive.py | 6fe8b2f4dd58dcfab2c94a7a9ce3959c3a765463497aaf3301d00e25ed2fd4f9 | 7F00309684481DA2E9278A14B6FF855AA177201578362A68AC13B4BA05201355 |
| test_descriptive.py | bf6cb4ac07962639581f132c04b5803b0a1eb176d0fa29943b40a56234d08c54 | C754B28E481B9FC9BACF878F3332F3F3B0C7DD6C411BEC4F55A848895BB0BD8F |

## 阶段 B 分组与样本筛选

在 descriptive.py 和 test_descriptive.py 中追加实现和测试。入口 `prepare_samples(records, metric, *, plan)` 调用一次第一阶段解析器，按实验、用途、场景、策略和配置返回排序的 SampleGroup 元组。每组包含指标键、SummaryCounts、样本和排除元组。未运行槽位保留 ExpectedSlot，未采用尝试保留身份、状态及可用诊断。合法零值纳入，来源缺失和值为空分别留因，均计入缺失数。非有限值和非法数值类型计入无效数。

同一组内仅对有效样本按 demand_id 检查跨 comparison_id 复用。即使 seed 不同，复用同一需求也抛出 DemandReuseError，消息包含双方比较组、槽位和运行编号。不同策略共享需求以及同种子不同需求均允许。重复 run_id 和重跑选择冲突由原 PlanValidationError 报告。

混合夹具中 10 个槽位 = 9 个选定 + 1 个未运行。9 个选定 = 6 个成功 + 1 个失败 + 1 个未完成 + 1 个无指标执行失败。6 个成功 = 1 个有效零值 + 2 个缺失 + 3 个非有限值。重跑夹具中 2 次尝试 = 1 个选定 + 1 个未采用。SummaryCounts 构造时校验这四条关系。

### B 实测

项目根目录运行 `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v`，依次指定 tests/test_descriptive.py 和 tests。新增 7 项，涵盖五字段分组、混合状态、重跑、空组、跨组需求复用、乱序、冻结结果和指标级排除。

- [专项日志](p0-descriptive-b-unit.log) 26 passed in 0.88s，含 A 的 19 项。
- [完整回归日志](p0-descriptive-b.log) 274 passed in 1.22s，含原有 267 项。日志按现有 Git 规则保留在本地。

### B 完整性核查

下方阶段 A 表中的 10 个原有模块及 test_statistics.py 全文件 SHA-256 在本次开发前后逐项一致。两个扩展文件的全文件哈希如下。

| 时点 | 文件 | SHA-256 |
|---|---|---|
| 开发前 | descriptive.py | D31B232DD4E7369B0794BC993163A5B44EE11431C31E17D2A5592E20FC2D49A8 |
| 开发前 | tests/test_descriptive.py | ED05D8886BAC3679A63CCE8367B21465B1C540C7266A8401C45E7CDA6B062150 |
| 开发后 | descriptive.py | 574DF2997745311E92A47CF981C98571818AAE786BC4512E84AAEAE4729D0FDA |
| 开发后 | tests/test_descriptive.py | 2CBCE7BDFFBBCAA7D4DCB63ED0C3D58C5C93D9CDF63DC9C67828375FEE959CAA |

另与 HEAD 对比阶段 A 定义区，排除导入、末尾空白及新增 B 段，统一 LF。两边 SHA-256 相同。

- 从 MetricContractError 到 _extract_metric 结束为 `37cfeea860ebc0abeab77e9f5c91d7a81dbc74807cb1fa9835fa513910756b67`。
- 从 key 辅助函数到 A11 测试结束为 `4fb21d98ec8e103ffecf69d052ad09b8b64a9d8a8477943c976557c3e752b477`。

本次未计算描述统计量和置信区间，未执行正式实验。设计文档的工作区变更早于本轮。

## 阶段 A 原始记录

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
