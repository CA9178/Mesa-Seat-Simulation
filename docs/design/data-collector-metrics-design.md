# 模块七 · DataCollector 与基础指标设计

状态为已按评审意见修订，待正式编码批准。范围为单次 P0 仿真的记录采集、验证、指标与本地存储。沿用 Python 3.15.3、Mesa 3.5.5 和现有依赖。文中数值均为手算测试夹具。

## 1. 实际架构与数据来源

按顺序核对 AGENTS.md、V1.2、Seat、Room、StudentAgent、Selection、FIFO、Model，再核对六个模块的 pytest 文件与开发记录。Seat 模块目前以验收说明和测试日志留档，其余模块另有开发报告。已验收的 188 项为后续回归基线。[开发规范](../../AGENTS.md) · [V1.2](../需求分析与系统架构设计报告.md) · [测试](../../tests/) · [开发记录](../testing/)

| 已验收模块 | 当前实现及采集用途 |
|---|---|
| Seat | 不可变记录，含座号、零基行列、状态和学生编号。P0 三态是 FREE、OCCUPIED、HELD，预约锁定数为 0 |
| Room | 提供当前只读实时视图、空座快照和容量。历史统计从 Model 的冻结记录取值 |
| StudentAgent | 提供到达、等待起点、学习余量、暂离及返回时刻和状态。关闭的 WaitRecord 有段号、起止时刻和 SEATED 或 ABANDONED 结局 |
| Selection | SelectionResult 有原队序的初选、最终方案、竞争事件数和失败人次。逐座分组可复核两个计数 |
| FIFO | QueueEntry 元组保存队序、学生编号、入队分钟与截止分钟。队长取元组长度 |
| Model | intervals、events、exits 是已发布列表；main_snapshot、final_snapshot 为冻结边界；minute、T、L、stop_reason、failure、clearance_minutes 和 random_seeds 用于运行归属和诊断 |

[Seat](../../src/seat_sim/simulation/seat.py) · [Room](../../src/seat_sim/simulation/room.py) · [StudentAgent](../../src/seat_sim/simulation/student.py) · [Selection](../../src/seat_sim/strategies/selection.py) · [FIFO](../../src/seat_sim/simulation/queue.py) · [Model](../../src/seat_sim/simulation/model.py)

### 采集时点及窗口归属

| 时点 | Model 记录 | Collector 处理 |
|---|---|---|
| 分钟 0 初始状态（可选） | 当前模型未单独发布初始边界快照 | 组合层如需留档，可在 initialize 前读取分钟 0 的初始状态，标记为 initial。该快照不代表一分钟座位时间 |
| 阶段 1 | 完成与释放事件、完成退出的 ExitRecord | 保存实际事件分钟、阶段和座号。退出人数只从 ExitRecord 计算 |
| 阶段 2、3 | held、returned 事件 | 保存学生、座号和实际时刻。从学生区间或边界快照取得当时的暂离起点、计划返回时刻 |
| 阶段 4、5 | P0 无预约事件 | 预约锁定数量为 0 |
| 阶段 6 | abandoned、arrived 事件及放弃退出记录 | 保留超时结局与退出原因 |
| 阶段 7 | seated 事件及 SelectionResult | 保留初选目标、胜者、补选结果和两类竞争计数 |
| 阶段 8 | 守恒校验后发布事件、退出和区间 | 边界 t 的样本对应 [t,t+1)，使用分配后的队长与座位状态。终止边界可以只有事件 |
| T 阶段 1 之后 | main_snapshot，在阶段 2 前冻结 | T 恰好完成学习的退出归 main；T 超时、获座和返回等后续事件归 clearance。T 而尚在等待者进入主窗截尾 |
| 正常或保护终止 | final_snapshot 与终止原因 | 保留实际存量。L=0 仍可能有 T 的清场事件，区间数可为 0 |

连接样本与瞬时事件时使用阶段与分钟。T 阶段 1 的退出作为独立边界事件参与主窗口汇总，不能新建一分钟区间。失败时只消费已经发布的前缀和存在的冻结快照，部分提交的现场状态不能补进成功记录。依据 V1.2 §2.3、§3.2 和当前 Model 发布顺序。

## 2. DataCollector 设计与 Model 接口

采用组合式 Collector。外部调用 initialize、advance_one_minute，成功返回后读取阶段 8 已发布结果。运行结束一次性读取也应得到同一份数据。Model 在阶段 1、6 构造包含不可变学生快照的 ExitRecord，再调用 Agent.remove()，在该分钟成功提交后公开记录。此接口沿用原有发布时机，暂不增加同步落盘钩子。

每次运行按 run_id 与 student_key 归档，每个学生只归档一次。同一分钟允许多名学生退出，分钟和阶段只用于分类。Collector 必须消费退出列表的全部新增元素，最终核对已发布记录数和已归档记录数相等。重复采集同一条记录保持幂等，源列表中出现同一学生的第二条退出记录应报错。失败分钟尚未发布的退出、事件与区间不得进入正式数据集。先前发布的前缀可用于故障诊断。

| 拟议接口 | 输入与结果 |
|---|---|
| SimulationDataCollector(context) | 绑定一个 run_id，接收场景、配置、种子、需求来源和运行环境 |
| capture(model) | 按各发布列表的索引取增量，捕获首次出现的 T 和终态快照，输出新增记录。初始快照由组合层在 initialize 前可选登记 |
| finalize(model, timing) | 消费最后增量，检查完整性并生成 RunData。失败运行标记诊断，保护终止标记未完成 |
| compute_metrics(run_data) | 返回 main、clearance、run 各作用域的指标、分子、分母、样本数、单位及有效性 |
| save_run(run_data, metrics, root)、load_run(path) | 从已生成的 RunData 和指标导出 CSV/JSON，返回独立导出结果；读回后验证和复算。导出状态包含 pending、succeeded 或 failed 以及可空的异常信息 |

逐区间采集容量、四类座位数、学生各状态人数、FIFO 队长、选座参与人数和两类竞争数，以及同阶段区间起点的各类事件数。逐座保留布局、状态和持有人，逐学生保留状态、座号、计划学时与余量、到达、等待和暂离时间。队列保存队位、起点和截止时间。终止与 T 快照单独存放。

采集器按源列表索引消费，整批校验成功后推进游标。重复调用不能重复生成记录；列表缩短、换模型或同键不同内容应报错。校验区间连续、主窗完整时恰有 T 行、清场完整记录数等于终止时刻减 T、座位守恒、队列身份、归属和退出唯一性。关闭等待段以学生编号和段号合并，并以 seated 或 abandoned 事件复核结束阶段。开放段以快照中的等待起点和已关闭段数加 1 定位。主窗截尾、终态截尾及最终关闭可属于同一等待段，各自保存，按视图取值。

V1.2 §5.3 列有 Mesa DataCollector 与 Pandas。建议本模块以 Model 的冻结记录为唯一采集来源，沿用 Pandas 作为可选表格接口。若验收明确要求 Mesa DataCollector，可用已通过校验的区间聚合作为适配输入。逐步抓取活动 Agent 无法恢复 T 阶段间快照和已注销对象。

## 3. Metrics 计算契约

令 T 为主窗区间数、C 为容量，F、O、H、R、Q 分别为空闲、学习在座、暂离保留、预约锁定和队长。下表默认为 main。主窗口严格取 [0,T) 的 T 个一分钟区间，其中 [0,1) 计一次。分钟 0 的可选初始快照及两个结束边界均不贡献座位时间。比例保留 0–1，展示时乘 100。清场同类指标单独计算，分母只取实际清场区间数。

无事件的有效窗口计数为 0。无有效样本的均值、零分母的比率在 Python 中返回 None，JSON 写为 null。保留有效样本数、分子和分母。例如没有首次成功入座者时，样本数、等待总分钟和分母均为 0，均值为 None；有一人即到即坐时，样本数和分母均为 1，均值为 0。

| 指标及依据 | 计算 |
|---|---|
| 实际座位利用率 §3 | ΣO / (C×T) |
| 座位占用率 §3 | Σ(O+H+R) / (C×T)。P0 的 R=0，H 计入占用 |
| 暂离与预约闲置占比 §3 | ΣH / (C×T) 与 ΣR / (C×T)。逐座各态时长从逐座区间累加 |
| 平均及最大等待人数 §3 | ΣQ/T、max(Q)，含零队长区间 |
| 拥堵比例 §3 | Q>0 的区间数 / T |
| 平均等待时间、首次成功入座等待 §3.1 | 同一个主指标。按人平均首次入座 b<T 的 b−a，包括 0 分钟。保存总分钟与人数；清场首次入座另列 |
| 放弃人数与等待时间 §3.1 | b<T 且 ABANDONED，按人去重计数、按关闭段计算平均 b−a，分别报告首次与再次；T 起的放弃归清场 |
| 放弃比例（补充口径） | 建议主窗放弃人数 / 主窗实际到达人数；全程放弃另报，使用相同到达分母。分母待确认，零到达为空 |
| 主窗截尾与再次等待 §3.1 | T 快照中开放段取 T−a。再次等待为 episode>1，分成功、放弃、截尾的段均值，并报去重人数。P0 当前不会产生再次等待 |
| 清场等待 §3.1 | 对清场结束段报告完整 b−a 与清场新增 b−max(a,T)。仍开放段按终止分钟截尾，保持 T 原截尾值 |
| 竞争事件与失败人次 §2.4 | 按阶段分别累加 SelectionResult 两项。按初选目标分组验算，大小 k≥2 时计 1 次和 k−1 人次。补选不增加两项计数 |
| 疏散总时间 §3.2 | cleared 时取终止分钟−T，T 时已清空为 0。清场未完成时返回 None，记录未完成状态、原因及实际已推进清场分钟 |
| 未完成学生数 §3.1、§3.2 | T 和终止各报活动学生数，细分 WAITING、LEARNING、AWAY。失败且无可靠终态时终止未完成值为空 |
| 完成与退出 §2.1、§3.2 | 按 ExitRecord.phase 和 reason 汇总，T 阶段 1 的完成归 main。正常与保护终止均验算全程到达数等于退出数加终态活动人数 |
| 仿真程序调度耗时 §3 | 首期用外部单调时钟累计 initialize 与 advance_one_minute 调用的现实秒数，记录计时范围。仅在可以可靠区分时另报主窗口和清场的整体程序耗时。当前跨 T 的调用同时含两个窗口的操作，缺少可靠切点时分项为 None。该耗时与以仿真分钟计算的业务疏散时间分别记录 |

校验 F+O+H+R=C、利用率≤占用率，以及所有等待段与 [0,T) 交集分钟数之和等于 ΣQ。成功等待样本必须有 SEATED 结局，放弃段单列。首次指标只取 episode=1；再次等待的分层汇总只取 episode>1，同一段有多个截尾视图时按指标口径选取一次。失败运行只作诊断。保护停止的清场区间结果显式标明未完成。

## 4. CSV 与 JSON 存储契约

目录为 results/experiments/<run_id>/。每次尝试有独立 run_id，同配置重跑仍可区分。配对键为 experiment_id、scenario_id、seed、demand_id，按策略和配置筛选后配对。CSV 使用 UTF-8，schema 显式解析类型，空值与 0 区分。

下表所有 CSV 带 run_id，主键省略共同前缀。minute、start、end、seat_id、position、episode 及计数字段为整数。phase 为 main 或 clearance。边界快照 scope 为 initial、main 或 final，等待截尾 scope 为 main 或 final。student_key 为带类型的字符串，明确区分整数 1 与字符串 “1”，同时保存原始编号类型和值。问号表示可空。

| 文件 | 字段与类型 | 唯一标识 |
|---|---|---|
| config.json | 场景、策略、实验用途、seed、T/L、布局、参数来源、需求与行为标识、Arrival 序列或可校验引用 | run_id |
| metadata.json | run_id、experiment_id、demand_id、配置及需求摘要、代码版本或哈希、Python/Mesa 版本、四个子种子、schema_version、指标口径版本、UTC 起止时间 ISO 8601、总调度耗时秒及可空分项、终止分钟与仿真状态、清场完成状态及原因、仿真失败结构、文件行数及摘要清单 | run_id |
| 导出状态记录 | run_id、导出尝试编号、目标路径、导出状态、失败步骤、异常类型及消息、尝试 UTC 时间。由调用方保存，目标可写时可另存 export_status.json | run_id、导出尝试编号 |
| timeseries.csv | phase、start、end、capacity、free、occupied、held、reserved、queue_length、learning、away、active、selection_count、conflict_events、conflict_failures、同阶段起点的 arrived、seated、held_events、returned、released、completed、abandoned | phase、start |
| seat_intervals.csv | phase、start、seat_id、row、column、state、student_key? | phase、start、seat_id |
| students.csv | student_key、编号类型及值、arrival_minute、planned_study、exit_minute?、exit_phase?、exit_reason?、released_seat_id? | student_key |
| student_intervals.csv | phase、start、student_key、state、seat_id?、remaining_study、wait_start?、away_start?、return_minute? | phase、start、student_key |
| queue_intervals.csv | phase、start、position、student_key、enqueue_minute、deadline | phase、start、position，同区间 student_key 唯一 |
| events.csv | phase、minute、event_seq、kind、student_key、seat_id?、reason?。event_seq 按发布顺序赋值 | event_seq |
| selections.csv | phase、minute、round_no、queue_rank、student_key、initial_seat_id、final_seat_id、is_reselection 布尔值。P0 有选座时仅第一轮 | phase、minute、round_no、student_key |
| waits.csv | student_key、episode、start、end、outcome、end_phase、duration。仅关闭段 | student_key、episode |
| wait_censors.csv | scope、student_key、episode、start、cutoff、elapsed、deadline、queue_position | scope、student_key、episode |
| boundary.json | initial/main/final 各自的 minute、座位、学生、有序队列。缺失快照为 null | run_id、scope |
| seats.csv | phase、seat_id、各状态累计分钟 | phase、seat_id |
| metrics.json | main、clearance、run 下的指标名、值、单位、分子、分母、样本数与有效性 | run_id、统计范围、指标名 |

UTC 仅用于追溯，业务指标使用仿真分钟。阶段归属直接读取，不能由 minute≥T 推断所有事件。

1. **生成仿真记录**。Model 和 Collector 生成 RunData，保存自身的运行及终止状态。
2. **计算指标**。Metrics 读取已校验 RunData。计算结束后，内存中的仿真记录和指标已经可用。
3. **导出文件**。导出层通过临时路径写入、核验主键、行数和摘要，再发布清单。失败时返回导出状态、失败步骤及异常详情，保留已完成的仿真状态、记录和指标，可从相同内存结果重试导出。若目标路径无法写入，则由调用方在内存或可用日志中保留错误，不能以目标目录中的状态文件作为唯一凭据。复算只读完整发布且通过验证的数据。

## 5. 手算验收与测试计划

### 场景 A · 指标与真实 Model 集成

两座、T=4。A、B、C 在 0 到达，测试固定队序为 A、B、C，A 和 B 选同一座，B 补选。A 需学 2 分钟，在 1 暂离、2 返回、3 完成；B 学 4 分钟，在 T 完成；C 在 2 超时。D 在 1 到达、3 入座，学 2 分钟；E 在 3 到达、T 入座，学 1 分钟。D 和 E 的耐心覆盖实际等待。

| 主窗口区间 | F | O | H | R | Q |
|---|---:|---:|---:|---:|---:|
| [0,1) | 0 | 2 | 0 | 0 | 1 |
| [1,2) | 0 | 1 | 1 | 0 | 2 |
| [2,3) | 0 | 2 | 0 | 0 | 1 |
| [3,4) | 0 | 2 | 0 | 0 | 1 |

- 实际利用率 7/8=87.5%，占用率 8/8=100%，暂离闲置 1/8，预约闲置 0。等待人分钟 5，平均队长 5/4，最大 2，拥堵 4/4。
- 主窗口首次成功 A、B、D 的等待为 0、0、2，均值 2/3，样本数 3。C 放弃 1 人、等待 2 分钟，按建议分母放弃比例 1/5。竞争 1 次、失败 1 人次。
- T 当前未完成 D、E 共 2 人，E 截尾 1 分钟。各等待段对主窗的贡献为 0、0、2、2、1，合计 5。主窗口完成 2 人，含 T 的 B。
- E 的清场成功等待总长 1、清场新增 0，主窗口均值保持 2/3。清场仅 [4,5)，O=2、Q=0，5 时刻清空，耗时 1 分钟，终止未完成 0。

独立 Metrics 测试先用明细夹具验证手算值；集成测试再用真实 Model、可控同批队序和初选、确定性暂离回调执行相同事件序列。最后写盘读回并复算。

| 测试 | 人工预期 |
|---|---|
| 空需求，C=1、T=2 | F 恒为 1；利用率、占用率、拥堵及竞争为 0；等待均值、放弃比例为 null；清场为 0 |
| 两座分别被 3 和 2 人首选 | 竞争事件 2、失败人次 3，补选后不变 |
| 一座，T=1、L=0，在座 A、等待 B 恰在 T 超时 | 主窗 B 截尾 1，主窗放弃 0；清场无区间但有 B 放弃事件；终态 A 未完成，清场完成时间为空 |
| T=2、L=1，A 持续学习，B 自 0 等待至保护停止 | B 主窗截尾 2、终态截尾 3，无关闭段；终止未完成 2，已推进 1，清场完成时间为空 |
| 纯明细的再次等待 | 同一学生首次成功等待 0 分钟、再次成功等待 3 分钟，两个均值分别为 0、3，再次等待去重人数为 1 |
| 同分钟暂离与返回 | held 和 returned 两条事件均保留，暂离座位累计时长为 0 |
| 增量、重复读取与整批读取 | 规范化结果一致，快照不重复，注销后仍可得到退出等待记录 |
| 同一分钟多人退出与提交失败 | 同分钟退出的不同学生全部且各一次归档。注入故障后，未发布记录保留在正式数据集之外 |
| 可选初始快照 | 同一运行加存初始快照后，区间仍为 T 行、座位分钟分母仍为 C×T、利用率与占用率均一致 |
| 无样本与零分钟等待 | 无成功入座时返回 None，保留 0 分子、0 分母及 0 样本；有即时入座样本时均值 0、分母和样本数大于 0 |
| 失败边界 | 第 8 阶段故障不产生该分钟成功记录；T 后故障仍可保留真实 T 快照；不发布成功指标 |
| 数据损坏 | 缺分钟、键冲突、错误阶段、失配座位归属、等待守恒或冲突计数不符时拒绝并定位 |
| 持久化 | 同种子两次运行分目录，0/1/“1”往返类型正确，null、空表及边界可复算；写入中断未发布的结果不进入分析 |
| 导出故障后重试 | 模拟目标不可写或写入中断，返回 failed 与异常信息，原仿真终止状态、原始记录和指标保持一致；修复写入条件后复用内存结果导出 |

用可控计时器验证耗时单位及采样边界。编码阶段在各阶段完成后运行对应测试，最后复跑 188 项基线和新增测试。

## 6. 本轮评审决策与接口边界

| 已确认事项 | 接口边界 |
|---|---|
| 组合式退出归档 | Model 注销前生成快照，提交后公开。Collector 每名学生归档一次，读取同分钟全部已发布退出。暂无同步落盘钩子 |
| 调度耗时 | 首期记录总调度秒数，只有可靠划分时提供两个窗口的程序耗时。疏散总时间按仿真分钟计算 |
| 初始快照与样本 | 分钟 0 初始快照可选，主窗严格计 T 个区间；无样本均值为 None，保留分子、分母和有效样本数 |
| 未完成清场 | 疏散总时间为 None，保留已推进时长、终态存量和原因 |
| 独立导出 | RunData 生成、Metrics 计算和文件导出分别完成。导出失败保留已计算结果，保存独立导出状态及异常 |
| 指标口径 | V1.2 的主窗口范围、利用与占用、等待分组、拥堵、两类竞争及疏散时间保留原定义 |

### 仍待落实的接口细节

| 事项 | 建议决定 |
|---|---|
| Mesa DataCollector | 以现有冻结记录完成组合采集，是否另需 Mesa 表格适配取决于课程验收要求 |
| 放弃比例 | 确认主窗和全程分别报告，两者分母均为主窗实际到达人数。未完成存量并报 |
| 输入追溯及精确计时 | 现有公共接口不能恢复完整需求、来源和行为实现标识，外部运行上下文需显式提供。建议首期报告总调度耗时，阶段精确耗时留空，避免把跨 T 的一次调用全算给一侧 |
| 暂离逐事件细节 | Event 只含分钟、阶段、种类、学生、座号。计划返回时刻可在学生快照中取得；同刻往返只能从事件得到实际时刻。若须逐事件归档计划时刻或额外原因，另审接口 |

## 7. 文件与分阶段开发计划

本轮交付仅为本设计文档。评审后拟新增 src/seat_sim/analysis 下的包入口、collector.py 和 metrics.py，src/seat_sim/storage 下的包入口及 repository.py，以及 tests/test_collector.py、tests/test_metrics.py、tests/test_repository.py、开发报告和测试日志。前六个模块、依赖、配置和原测试沿用现状。

1. 定义数据模式，验证发布前缀、去重、阶段归属、退出与截尾采集。
2. 实现基础指标，依次以手算夹具和真实 Model 集成断言验证。
3. 实现 CSV/JSON 写入、回读、完整性校验和复算，使用临时目录测试写入异常。
4. 验证 T 与 T+L、失败和保护停止场景，运行全部回归测试及保存实际开发证据。

### 本轮文件修改

仅修订 docs/design/data-collector-metrics-design.md。源码、已验收六个模块、测试、配置和依赖无变更。当前等待正式编码批准。
