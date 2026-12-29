# Experiment Persistence · 实验 JSON 持久化设计

设计已批准。适用本地文件系统、单写者、串行 Runner。恢复单元为一次物理运行。目标是让已提交结果可重读、未执行槽位可续跑、被中断的尝试可追溯。业务时间步内的 Mesa 对象、随机游标和未发布分钟不做检查点。

## 1. 现有接口与缺口

|核查位置|对持久化的影响|
|---|---|
|[Runner](../../src/seat_sim/experiments/runner.py) 的 build_plan、run_batch、run_one|计划先列全槽位。run_batch 会先指定首跑 UUID，再在内存累积全部结果。只在返回后保存会丢失进程中断前的整批进度。建议增加独立持久化入口，逐槽调用 run_one。|
|Runner 的 rerun、select_run、BatchResult|重跑追加尝试，正式选择显式切换。BatchResult 只保留当前选择，单次导入无法反推此前切换。必须随每次选择提交审计事件。|
|[Statistics](../../src/seat_sim/analysis/statistics.py) 的 resolve_experiment|有历史却无选择、选择不存在的运行、跨槽选择均会被拒绝。执行前预留编号放入独立执行登记表，正式计划只引用已有记录。|
|[配置](../../src/seat_sim/config.py) 与 [需求](../../src/seat_sim/experiments/scenarios.py)|复用 validate_config、fingerprint、config_id、demand_id(seed)、demand_digest。配置指纹、需求内容摘要和文件字节校验分别验证。|
|[Collector](../../src/seat_sim/analysis/collector.py)、[Model](../../src/seat_sim/simulation/model.py)、[Metrics](../../src/seat_sim/analysis/metrics.py)|RunData 已含发布区间、事件、退出、边界及失败诊断。保存冻结结果，避免复制运行中的 Model。P2/P3 的 ReservationDecision、ReservationSnapshot 需要保留派生类型。|

## 2. 存储目录与版本

调用者为每个冻结批次提供独立根目录。建议使用实验编号、比较编号和配置指纹的规范摘要定位目录，原编号保存在内容中。首次创建拒绝接管未知非空目录。所有路径由模块内部生成，原始 run_id、slot_id 和外部 JSON 中的路径均不直接拼入文件名。

|相对路径|内容与更新规则|
|---|---|
|config.json|一次写入的规范 ExperimentConfig，含全部场景、策略规则、版本、种子、指标、来源及假设。|
|attempts/〈run_id 的 SHA-256〉.json|一次完整 RunOutcome。包括 ExperimentRecord、RunIdentity、MetricsResult、RunData、基础及预约需求、需求摘要、随机子种子和全部 diagnostics。每个物理编号仅一份，按需读取。|
|manifest.json|当前有效清单。保存 config 文件摘要与规范配置指纹、revision、完整 ExperimentPlan 及授权字段、按提交顺序排列的尝试索引、预分配编号、执行中登记、中断历史、选择历史和环境版本。一次原子替换发布所有索引变化。|
|writer.lock|本地写者互斥用的系统文件锁，覆盖读校验到提交全过程。进程退出由系统释放。锁文件存在本身不表示写者仍在运行。|

各 JSON 文件采用 UTF-8、稳定键序和紧凑分隔符。封装字段为 format、schema_version、kind、payload、payload_sha256。format 固定 seat-sim-experiment，首版整数版本 1，摘要对规范化的前四项计算。清单另存其引用文件的 SHA-256 和字节数。读取拒绝未知版本、种类错误、重复 JSON 键、非有限数字、缺字段、多余字段、错误类型及非法枚举值。升级需显式迁移并保留原库。摘要用于检测意外损坏，无法提供对恶意重写的认证。

## 3. 序列化与恢复校验

1. 固定类型白名单及显式字段契约，按 dataclass 字段递归编码，保留类型标签，禁止按文件内名称动态导入。JSON 数组按字段恢复为 tuple，StrEnum 按声明还原。区分整数、字符串编号、布尔、零值、空元组与 null。关键字字段按名传入。RunIdentity.pair_key 由构造器重建并与槽位核对。保留原计时、等待历史、锁记录、SelectionResult、Failure 和所有诊断。派生摘要由 summarize_batch 按需生成。
2. 以 validate_config 重建配置并比对规范内容及指纹。用 build_plan 重建基准计划，逐项比对槽位、顺序、用途、授权、策略及 config_id。五字段键为 experiment_id、comparison_id、scenario_id、seed、demand_id。另核对 strategy_version、behavior_version。拒绝批次内重复 run_id，包括预留、执行中与历史编号的非法复用。
3. 对照文件字节摘要、载荷摘要和索引，核对 slot_id、run_id、RunData.run_id、MetricsResult.run_id、T、L、容量与种子。重算 arrivals 和 reservation_intents 的 demand_digest，同一 PairKey 下有完整需求的尝试必须一致。空需求可有效。需求生成中途失败可能只有 arrivals，缺摘要的部分输入保留其失败诊断并禁止作为重放源。
4. 正常结果应同时有数据和指标。无指标的执行失败必须有诊断，允许缺少 RunData 或保留部分产物。FAILED 可附已提交前缀，INCOMPLETE 保留真实终态和原因。校验指标版本、运行状态、区间及边界一致性。完整核验可用 compute_metrics 复核业务字段，原计时独立核对。恢复前执行 resolve_experiment，重放选择历史验证最终选择。损坏时报告文件、字段、槽位和编号，拒绝将损坏结果视作空槽。

## 4. 拟定公开接口

拟新增 src/seat_sim/experiments/persistence.py 和内部编解码模块 _json_codec.py。使用标准库，保留已验收业务接口。

|接口|用途|
|---|---|
|ExperimentStore.create(root, config)|保存配置及 build_plan 产生的全量空计划。相同已初始化配置可重开，冲突拒绝。|
|ExperimentStore.open(root, expected_config=None)|验证版本、清单、配置和身份，返回只读视图与可用的存储操作。|
|store.inspect() / store.verify()|返回冻结的进度、选择历史、中断清单，或逐文件完整核验。面向 240 槽位时逐个释放原始快照。|
|store.load_outcome(run_id) / store.load_batch()|读取单次尝试或恢复现有 BatchResult，完整批次包含全部已提交历史和未执行槽位。|
|store.save_batch(batch, expected_revision)|导入或追加兼容快照。旧历史须为前缀，配置与计划基准一致。首次导入记录当前选择为 imported，历史未知部分明示。已有库的选择变更走专用接口。相同内容重复保存返回原修订号。|
|store.resume(slot_ids=None)|预检后只执行真正未启动的目标槽位，按计划顺序逐次提交，返回冻结进度。已登记中断需先解决。|
|store.retry(slot_id) / store.select_run(slot_id, run_id, reason)|显式重跑分配新编号并追加历史。显式切换复用 Runner 选择校验，记录原因及旧、新编号。|
|store.recover() / store.acknowledge_interruption(run_id, reason)|对登记中的完整文件执行校验和补提交。缺少完成证据时由调用者确认中断，保留原编号与原因，随后可显式 retry。|

选择事件保存单调序号、UTC 时间、slot_id、原编号、新编号、动作和原因。首次预选在登记时固定，提交后记录生效。相同选择重复请求幂等。只有从持久化入口开始记录的历史可以完整追溯，外部多次切换后才导入的 BatchResult 仅含最后一次选择。

## 5. 提交与恢复协议

1. 单写者取得系统锁，读取最新清单并校验预期修订。并发或陈旧写入明确报冲突。对本批待执行的所有首跑预分配 UUID，持久化预留集合。未开始的预留槽仍属于待执行。执行单槽前先将对应登记改成 running 并原子发布。
2. 复用 run_one 的显式 run_id 和当前 Runner 的需求重放入口。优先按 PairKey 加载已核验的同组需求，首次则按原配置生成。重跑用同一路径预登记新编号，遵循 rerun 的重放和追加语义。按物理尝试隔离执行失败。存储异常中止后续派发，保留已完成的返回对象供重试落盘。
3. 各文件在目标目录建立独占临时文件，完整写入、flush、fsync、关闭、回读验证后发布。不可变文件使用同卷原子无覆盖发布，已有同编号同内容可复用，异内容报冲突。清单使用 os.replace 原子替换并在平台支持时同步目录。写入后回读验证。首次初始化若只有完整 config，可在确认匹配且无其他历史时继续初始化。
4. 成功写入尝试后，一次替换清单提交索引、登记状态和正式选择。首跑不论结果均采用预先指定编号。重跑保留旧选择，只有此前首跑被确认中断且没有已提交记录时，显式重试才按首次可提交尝试预选。批量导入先写所有新对象后一次发布清单，导入中断可用同一批次重试。无登记的孤立对象不会自动采用。

|中断或异常点|恢复行为|
|---|---|
|只有预留编号|按已有编号继续未启动槽。|
|running，缺少完整尝试文件|报告状态未知，暂停该槽，禁止自动重跑。人工确认后保留中断登记，重试使用全新编号。|
|完整尝试已发布，清单尚未替换|由登记编号定位唯一文件，核对归属、摘要和业务状态后补交一次。再次恢复幂等。|
|清单已发布，调用方尚未收到成功返回|重读最新清单，已提交编号直接返回，避免重复执行或重复记账。|
|正式结果为 FAILED、INCOMPLETE 或执行失败|保留诊断及正式选择，排除在自动续跑之外。显式重跑不改变原选择。|
|清单、已索引文件缺失或损坏，版本不兼容|停止恢复并报告。禁止静默重建、降级或补跑。保留现场供备份恢复。|

保证范围为本机单写者下的进程中断与可检测的写入失败。进程可能在仿真结束和结果持久化之间退出，无法证明该次是否已算完，因此保留人工确认步骤。断电耐久性受操作系统和文件系统影响。完整 load_batch 需要容纳全部历史，日常恢复优先使用清单及单次读取。

## 6. 编码与验收计划

|阶段|新增测试与期望|
|---|---|
|编解码|tests/test_persistence.py 使用小型测试夹具覆盖 P0～P3、混合编号、枚举、等待段、预约派生对象、空需求、失败前缀。断言对象相等、嵌套真实类型及冻结性，重读汇总与原汇总一致。|
|存储与身份|配置、空计划、部分槽位、全部尝试、选择切换后重开。覆盖同内容重复保存、同编号异内容、跨槽复用、配置冲突、伪造需求摘要、错误版本及额外字段。|
|中断恢复|tests/test_persistence_recovery.py 使用 pytest 临时目录，注入写入、同步、发布和清单替换前后故障。模拟重开、并发写入与旧修订。断言旧清单可读或新清单完整，已提交运行调用次数保持一次。|
|统计与回归|覆盖 FAILED、INCOMPLETE、无指标、未运行及显式换选。验证恢复后的 resolve_experiment 和 summarize_batch，保留原 409 项并核对节点。保存专项及完整日志、原模块 SHA-256、Git 差异和开发报告。|

## 7. 评审决定

采用单写者、按运行恢复和两阶段发布。PENDING 表示未启动，首跑可预留 UUID。运行前将 RUNNING 和编号原子提交到 Manifest。第一阶段在同目录写临时 Attempt，flush、fsync、关闭、回读验证，原子无覆盖发布。第二阶段在新 Manifest 内同时登记文件 SHA-256、大小、运行结局及正式选择，再原子替换。SUCCESS、FAILED、INCOMPLETE 来自实际结果，执行失败无指标时以 FAILED 登记并保留诊断。RUNNING 若已有完整匹配的孤立 Attempt 则补登记，否则保持待核实，人工确认后登记 INTERRUPTED，只有显式 retry 才以新编号重试。

selection_history 仅追加，存序号、旧新编号、槽位、UTC 时间、动作及原因。规范 JSON 和摘要双重校验，拒绝未知版本与字段、路径穿越、损坏和同编号异内容。只使用 JSON。Windows 在本地支持硬链接的卷上通过 os.link 发布不可变文件，os.replace 替换同目录清单，文件同步后关闭句柄再发布。通过 msvcrt.locking 非阻塞独占锁定首字节，POSIX 用 flock。陈旧锁以能否取得系统锁判断，保留锁文件，不按时间、PID 或文件存在性删除。共享盘及断电耐久性需另行验证。
