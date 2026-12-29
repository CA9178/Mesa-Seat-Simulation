# 模块八 · Statistics 统计分析设计

第一阶段已验收，回归基线为 248 passed。第二阶段 D1～D6 已确认，阶段 A 接口待人工确认，尚未编码。第二阶段以 §7～§9 为准，§4 留在第三阶段。数值示例仅供测试。

## 1. 实际接口与可识别性

| 已读取文件 | 当前事实 |
|---|---|
| analysis/collector.py | 冻结 RunData 包括 run_id、main_minutes、clearance_limit、capacity、random_seeds、intervals、events、exits、initial_snapshot、main_snapshot、final_snapshot、minute、stop_reason、clearance_minutes、failure |
| analysis/metrics.py | 实际类型名为 **MetricsResult**。含 run_id、definition_version、status、main、clearance、run 指标元组、failure、timing 及主窗已观测的区间、到达和退出计数。只有 SUCCESS 的 eligible_for_strategy_summary 为真 |
| analysis/metrics.py | PhaseMetrics 含 phase、interval_count、metrics、waiting、availability_reason。ClearanceMetrics 另有完成标志、已观察分钟、疏散时间、完成与放弃人数、余额及未完成原因。MetricValue 含 value、numerator、denominator、sample_count、unit 和 availability_reason |
| simulation/model.py | 构造参数包含 scenario_id 与上游传入的 seed。按场景、主种子和用途派生 demand、behavior、queue、selection 四个子种子。Model 解析并验证到达需求，当前业务为 P0 |
| experiments/timing.py | DispatchTimer 支持注入时钟，产出 TimingInput。时钟故障时，即使仿真成功，总调度耗时也可为空 |

run_id 是调用方提供的单次运行标识，格式没有编码场景和策略的契约。RunData 的 random_seeds 保存子种子。两种结果都缺少 scenario_id、strategy_id、主种子、实验组、需求标识和配置标识。因此现有结果可以汇总显式指定的一组指标，可靠分组和自动配对还需要外部元数据。Runner 应在创建运行前登记这些字段，并向同种子下的待比较运行提供同一份冻结需求。

V1.2 §2.2 给出三场景、四策略、每组二十个随机种子的主实验计划。§6.2 要求在同场景复用外生需求，按场景、种子和需求版本及与 P0 的逐对差值比较，并报告实际配对数和缺失情况。§5.3 为 Statistics、Charts 与 Runner 分配了不同职责。

[Collector](../../src/seat_sim/analysis/collector.py) · [Metrics](../../src/seat_sim/analysis/metrics.py) · [Model](../../src/seat_sim/simulation/model.py) · [Timing](../../src/seat_sim/experiments/timing.py) · [V1.2](../需求分析与系统架构设计报告.md)

## 2. 职责、运行记录与接口

使用冻结的运行记录元组和实验计划作为输入，统计函数内部使用按键索引的字典做去重、分组和配对。Statistics 只读取 Runner 提供的元数据及已冻结的 MetricsResult，不读取 Model 内部状态，也不重新计算利用率、等待时间等 Metrics 业务指标。Runner 负责运行元数据、冻结需求集、实验计划及重跑选择。未来 repository 负责持久化。Charts 只消费 Statistics 输出，按需转换为 DataFrame，无权改变纳入规则、重新计算统计量或补齐配对。

| 拟新增类型 | 字段及作用 |
|---|---|
| RunIdentity | run_id、experiment_id、comparison_id、purpose、scenario_id、strategy_id、seed、demand_id、config_id。seed 为调用 Model 前的主种子，config_id 标识完整配置 |
| ExperimentPlan / ExpectedSlot | 全部期望槽位的冻结清单。每槽含 slot_id、配对身份、策略侧、批准的 config_id 及可空的 selected_run_id；计划还保存已批准的配置差异约定 |
| ExperimentRecord | RunIdentity、可空 MetricsResult、执行诊断。Model 在构造阶段即失败时可无指标，由 Runner 记录。两处 run_id 不一致时拒绝 |
| MetricKey | 指标名、scope（main、clearance、run）、可选等待分组键及完整或新增等待维度。另按 definition_version 与 unit 核对 |
| SamplePoint / Exclusion | 冻结的运行样本，或被排除的 run_id/计划槽位、阶段、指标和原因 |
| DescriptiveSummary | 分组、计数、均值、样本方差、样本标准差、中位数、置信区间、方法及可用性 |
| PairedComparison | 两组标识、匹配键、逐对 run_id、原值、绝对差值、差分摘要、配对样本两侧均值、组级相对变化、检验结果和未配对清单 |

每次物理尝试使用唯一 run_id。同一 ExpectedSlot 可以有多次尝试，Runner 必须显式指定正式采用的 run_id，只有一次尝试时也适用。已有尝试却未选定、选择多个、同一 run_id 被多个槽位选用，或选择的 run_id 不属于该槽位时，均报告冲突，不自动择优或替换。所有尝试和失败诊断保留原记录。零次尝试且未选定的槽位记为未运行，计划必须保留基准和候选均未运行的槽位。

需求标识支持复核到达时间、稳定学生编号、计划学习时长、耐心及潜在行为数据或其版本。Runner 验证配置差异，计划保存各侧获批 config_id 及允许变更的策略配置字段。Statistics 对照计划验证实际 config_id 和对应策略侧，缺少授权或遇到计划外变化则拒绝。共同条件、预期槽位、全部尝试、正式选择、配对双方 run_id、指标口径及排除原因共同构成追溯链。

| 拟议接口 | 契约 |
|---|---|
| summarize_runs(records, metric, *, plan, confidence_level=0.95) | 按实验、用途、场景、策略、配置分组，返回冻结的摘要及排除清单 |
| compare_paired(records, metric, *, baseline, candidate, plan, confidence_level=0.95) | 对指定基准和候选构建配对，返回差分样本、摘要、探索性双侧配对 t 检验和未匹配原因 |
| Charts 输入 | 箱线图消费有效单次值，配对图消费逐对样本，区间图使用摘要中的估计值、区间方法和 n |

所有计算用纯函数，返回确定顺序。正式汇总与比较均接收 Runner 的计划，按计划识别单侧与双侧缺失。运行记录有无指标和槽位有无执行分别报告。

## 3. 描述统计与置信区间

每一场符合纳入条件的完整仿真运行构成一个独立统计样本，各次运行等权。同一场内的学生、等待段或分钟不能充当独立运行。每场指标分母只作为追溯信息，首期不合并分子分母作加权估计。

| 统计量 | 计算与边界 |
|---|---|
| 样本计数 | 分别记录计划槽位数、执行或选定数、成功数、有效指标数 n、失败、未完成、缺失和无效数 |
| 算术均值 | Σxᵢ/n，n≥1；n=0 为 None |
| 样本方差 | Σ(xᵢ−均值)²/(n−1)，n≥2；单位为原单位平方 |
| 样本标准差 | 样本方差开方，n≥2 |
| 中位数 | 排序后取中项，偶数时取两个中项的均值；n≥1 |
| 均值置信区间 | 默认 95% 双侧 Student t，均值 ± t₍₁₋α/₂, n−1₎·s/√n，置信水平 1−α，n≥2。记录方法、n、自由度。n≥2 且零方差时保留均值两端相等的退化区间并标注，检验另行处理 |

均值区间依赖运行独立及相应分布条件，标准差报告重复运行间离散程度。少样本或严重偏斜时保留描述统计并限制推断。比例内部保持 0–1，展示转换为百分比。百分比差异用百分点。若均值区间超出比例边界，标注方法并保留原计算结果。

## 4. 同种子配对与推断

1. 先验证计划授权的共同条件、用途和各侧 config_id，再以 experiment_id、comparison_id、scenario_id、seed、demand_id 联合匹配。strategy_id 只用于确定基准侧和候选侧，不进入配对键。相同 seed 不能证明需求一致，需求不同或缺失均报告不可配对。
2. 同一对需要兼容的指标、单位、口径版本和窗口。只有两侧均满足正式纳入条件且指标有限才形成有效对。重复槽位、任一侧缺失、两侧均未运行及指标不可用分别报告。
3. 逐对计算 dᵢ=候选−基准。绝对差值是主要结果，保留正负号，比例指标的差值乘 100 以百分点展示。按实际完整配对数计算差值均值、样本方差、标准差、中位数及默认 95% 双侧 t 区间。逐对原值和差值均留存。
4. 同时返回相对变化 (配对候选均值−配对基准均值)/配对基准均值，可按百分比展示。两侧均值均只用相同的完整配对样本。没有有效对或基准均值为 0 时相对变化为 None，已有绝对差仍保留。该比率不使用逐对相对变化的均值，也不使用两组各自的全量均值。

首期采用双侧配对 t 检验，零假设为平均差为 0，t=均差/(差分标准差/√n)，自由度 n−1。差分均值区间采用 §3 的公式。该检验需要各配对的差分互相独立，小样本时要求差分近似正态。n<2 或差分方差为 0 时保留可计算的描述统计，检验统计量和 p 值为 None，分别记录样本不足或零差分方差。

P0 首期只实现普通配对 t 检验，结果标记为探索性，p 值未作多重检验校正。Wilcoxon 留待后续评审。进入确认性实验前再评审主指标、比较族和 Holm 校正，首期不据探索性检验自动宣告策略优劣。

## 5. 异常、缺失与依赖

| 输入 | 处理 |
|---|---|
| FAILED、INCOMPLETE | 只有 SUCCESS 可进入完整运行的正式策略汇总或配对。FAILED、INCOMPLETE 单独保留诊断和原因，已验证主窗可供另标诊断视图查看 |
| SUCCESS 但某指标为 None | 仅排除该指标的样本。计时失败不影响其他有效业务指标 |
| 数值 0 | 合法样本。即到即坐的零等待与无样本明确区分 |
| NaN、无穷或单位、阶段与口径冲突 | 非有限样本标为无效；冲突报错或独立分组，经确认的单位转换除外 |
| Runner 失败或元数据缺失 | 留下失败尝试或缺字段证据，正式配对排除。禁止从 run_id 和子种子反推身份 |
| 无数据、单样本或零差分方差 | 返回已知计数与可计算描述值。无数据及单样本的区间为 None，零差分方差按 §3 保留退化区间，配对检验均按 §4 的边界处理 |

每一个排除项均输出原因和相关槽位或 run_id。诊断保留原运行状态、阶段、指标键和可用的执行错误信息；一次运行可能存在多个排除原因，但各汇总计数以相应槽位、尝试或指标样本的唯一键计算。

基础描述统计使用 Python 标准库 statistics。**SciPy 是推断统计的可选依赖**，仅在计算 t 分位数及配对检验时加载。缺少 SciPy 时，均值、方差、标准差、中位数、样本计数及配对差值仍可计算；需要 SciPy 的区间和检验返回不可用及原因。前轮已在本机确认 SciPy **1.18.1** 的 t.ppf 和 ttest_rel 可调用，当前无需变更依赖配置。[现有依赖清单](../framework/after.txt)

## 6. pytest 验收计划

| 用例 | 预期 |
|---|---|
| 手算描述量及权重 | [1,2,3] 的均值 2、中位数 2、样本方差 1、标准差 1。默认 95% 双侧 t 区间 df=2，半宽 4.30265/√3≈2.484。每场人数不同时仍为三次等权样本 |
| 手算配对及乱序 | 基准 [1,1,1]，候选 [2,4,6]，配对差 [1,3,5]，均值 3、样本方差 4、标准差 2、中位数 3，t=3√3/2、df=2，双侧 p≈0.12169。反转输入顺序结果相同，标记探索性、未校正 |
| 变化量及配对均值 | 0.50 至 0.62 为 +12 个百分点，相对变化 24%。配对基准 [1,3]、候选 [2,3] 的绝对平均差为 0.5，相对变化为 25%。加入未配对候选样本后两项不变。基准均值为零时相对变化 None，绝对差保留 |
| 重跑和历史 | 同一槽位保留失败尝试和后续成功尝试，只计 Runner 指定的 run_id。若指定的是失败尝试，不自动换成成功尝试。已有尝试却未指定、同时指定多次、跨槽位重复采用或选择不属于本槽位的 run_id 都报告冲突，原失败记录仍可追溯 |
| 计划双侧缺失 | 两侧槽位均未运行时，计划仍呈现两个缺失槽位、一条双侧缺失诊断及零个完整配对。单侧缺失单列，分母使用完整对数 |
| 配对身份与配置冲突 | 不同 strategy_id 的两侧在五字段键相同且各自配置获批时可配对。逐一更改 experiment_id、comparison_id、scenario_id、seed、demand_id，均不能配对。相同键下有未获批 config_id 或槽位元数据冲突时拒绝，重复 run_id 单独报错 |
| 状态、异常数据和指标级排除 | FAILED 与 INCOMPLETE 不进正式描述或配对，诊断保留。SUCCESS 的 None 只影响该指标，NaN 与正负 Inf 记录为无效，数值 0 可纳入。检查每项排除原因及计划、执行、有效计数 |
| 样本不足与零方差 | n=0 或 n=1 无样本方差、t 区间及检验；n≥2 的差值全相等时保留均值、样本方差 0、中位数及退化区间，检验不可估计。分别检查恒为零和恒为非零的差分 |
| SciPy 缺失 | 模拟推断依赖不可用，基础描述量和差值保持可用，t 区间与检验为 None 并附诊断；可用依赖环境对照手算值 |
| 口径隔离 | main、clearance、run 分开，人数放弃率与等待段放弃率不混同。保护停止的主窗指标仅用于另标诊断 |
| 集成及不可变性 | 真实 Model → Collector → Metrics 的 P0 结果附运行元数据后可汇总。其他策略的配对先用合成冻结夹具。断言输入不变、输出冻结、重复计算等值 |

## 7. 第二阶段正式决策与优先级

核心功能优先。公式、样本资格、配对身份及数据正确性必须严格保证。低风险边界、额外诊断和非必要优化可后续处理，不反复进行大规模只读探针。获准开发后，各阶段完成主要测试即可推进，F 统一完成回归和必要的源码完整性核查。

| 决策 | 执行规则 |
|---|---|
| D1 独立文件 | 新增 `src/seat_sim/analysis/descriptive.py` 和 `tests/test_descriptive.py`。复用 `resolve_experiment(plan, records)`，保留第一阶段身份、配置授权、槽位、重跑选择与冲突处理，原源码和测试不动。 |
| D2 指标身份 | 沿用 §2 的冻结 MetricKey 设计。本次核对 src 和 tests 尚无该类型，拟在 A 首次定义。指标名、窗口、等待分组与维度、单位及 definition_version 共同识别目标。 |
| D3 互斥分类 | 正式选定数等于 SUCCESS、FAILED、INCOMPLETE、无 MetricsResult 的执行失败四项之和。仅 SUCCESS 再分为有效、缺失和无效。字段缺失或值为 None 计缺失，0 有效，NaN 和正负无穷无效。未执行槽位及未采用尝试单列，保留诊断，不重复计入正式失败数。 |
| D4 隔离口径 | 单位、实际窗口或定义版本冲突时拒绝混合汇总，不自动换算或跨窗回退。 |
| D5 均值区间 | 默认双侧 95% Student t。n=0 时均值、中位数、样本方差、标准差和区间均为 None。n=1 时仅均值和中位数有值。n≥2 且方差为零时直接返回 [均值, 均值] 并标注退化。正方差时才延迟加载 SciPy，缺失则区间为 None，附 SCIPY_UNAVAILABLE，保留描述量。记录 n、自由度、置信水平和方法，不替换统计方法。 |
| D6 独立性 | 复用第一阶段 run_id 唯一性校验。不同策略合法共享 seed 和 demand_id。同一摘要内跨 comparison_id 检查运行或需求复用，不能仅凭 seed 相等判重。发现独立性歧义时报告冲突并停止该汇总，列出相关槽位与运行，不静默去重。 |

公开入口沿用 §2。仅解析一次，从全部计划槽位按实验、用途、场景、策略、配置五字段分组，保留空组。仅正式选定的有效运行各贡献一个等权样本，不合并原始分子和分母。计划数等于选定数加未运行数，尝试数等于选定数加未采用尝试数。按分组键、槽位和运行编号稳定排序，输出冻结对象和元组。

## 8. 阶段 A 接口提案（待确认）

| 接口 | 契约 |
|---|---|
| `MetricKey(name, scope, unit, definition_version, *, wait_group=None, wait_dimension=None)` | 冻结、带 slots。前四项为非空字符串，scope 限 main、clearance、run。普通指标两个等待字段均为空。等待指标同时指定 WaitGroup.name 和 duration 或 additional_duration，后者仅限 clearance。 |
| `SamplePoint(slot_id, identity, metric, value, numerator, denominator, sample_count)` | 冻结、带 slots。复用 RunIdentity 与 MetricKey，通过 identity.run_id 追溯。value 为有限数值，原分子、分母及样本数可空，仅供追溯。B 在筛选通过后构造。 |
| `_extract_metric(result: MetricsResult, key: MetricKey) → MetricValue 或 None` | 内部纯函数。已知来源缺失返回 None。已有指标直接返回冻结对象，保留空值及 availability_reason。A 不筛选状态，不重算业务指标。 |
| `MetricContractError(ValueError)` | 非法键、未知指标、重复匹配、版本、窗口或单位冲突时抛出，与第一阶段 PlanValidationError 分开。 |

### 8.1 字段提取

- 普通指标从 main.metrics、clearance.phase_metrics.metrics 或 run 中按 name 唯一匹配。只允许 Metrics 定义的名称与窗口组合。核对 definition_version、阶段对象的 phase 及指标单位。
- 等待指标从对应阶段 waiting 按 wait_group 唯一定位，核对 WaitGroup.window，读取 duration 或 additional_duration。校验实际 MetricValue.name 和单位。完整时长名称与组名一致，清场新增量带 _clearance_part 后缀。汇总组与来源子组不相加。
- 清场标量从 clearance.evacuation_minutes、clearance.observed_minutes 读取，单位 minutes。程序耗时按 run 下的 total_seconds、main_seconds、clearance_seconds 显式映射到 timing 同名字段，单位 seconds。
- 标量用现有 MetricValue 只读适配，原值照录，分子、分母和内部样本数均为空。缺值时保留可用的 incomplete_reason 或 timing.error。已有阶段指标优先走唯一的普通指标路径，避免重复提取。

### 8.2 阶段 A 专项测试

| 编号 | 验收断言 |
|---|---|
| A01 | MetricKey、SamplePoint 拒绝字段重赋值，保留原运行身份及 run_id。 |
| A02 | 利用率和占用率给定不同值，分别准确读取，保留分子、分母及内部样本数。 |
| A03 | 同名指标在 main、clearance、run 取不同值，严格读取目标窗口。 |
| A04 | 学生与等待段放弃率分别使用 student_ratio、segment_ratio，交换单位报错。 |
| A05 | 首次、再次及 seated、abandoned、censored 各组独立匹配，不累加。 |
| A06 | 清场跨界组完整时长与新增时长分别读取，主窗使用新增维度报错。 |
| A07 | 疏散分钟与调度秒数准确映射，标量无虚构分母。 |
| A08 | 来源缺失、值为 None 且有原因、有效零值可区分，不跨窗口补值。 |
| A09 | 未知名称、非法窗口、等待参数缺一或维度非法时拒绝。 |
| A10 | 单位、版本、实际 phase 或等待 window 冲突及重复匹配均报错。 |
| A11 | 重复提取等值，原 MetricsResult 及嵌套记录保持不变。 |

## 9. 第二阶段实施顺序

| 阶段 | 主要交付与验证 |
|---|---|
| A | 冻结类型、指标键及字段提取，执行 §8.2。 |
| B | 分组、正式筛选、排除记录与计数守恒。覆盖重跑、空组、失败分类、跨比较组需求复用和合法策略共享。 |
| C | 均值、样本方差、样本标准差和中位数。核对 [1,2,3]、不同分母等权、空样本和单样本。 |
| D | 双侧 Student t 区间和 SciPy 可选加载。核对 df=2 半宽约 2.484、退化区间及缺依赖。 |
| E | 真实 P0 → Collector → MetricsResult → 第一阶段解析 → 摘要，验证乱序等值、输入不变及嵌套集合冻结。 |
| F | 完整 pytest 回归、必要的 SHA-256 核对、实际日志与开发报告。 |

本阶段不开发 Runner、Charts、配对比较或配对 t 检验，不执行正式实验。Wilcoxon、确认性实验的主要指标和 Holm 校正留待后续评审。
