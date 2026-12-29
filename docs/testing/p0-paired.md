# Statistics 第三阶段 · 配对比较开发与验收报告

依据 [统计设计 §2～6](../design/statistics-design.md)。本轮新增 [paired.py](../../src/seat_sim/analysis/paired.py)、[test_paired.py](../../tests/test_paired.py) 和本报告。

## 接口和证据

调用 compare_paired(batch.records, metric, baseline="P0", candidate="P3", plan=batch.plan, confidence_level=0.95)。batch 可由 ExperimentStore.load_batch() 恢复，metric 为冻结 MetricKey。返回按实验、比较组、场景、用途排序的 PairedComparison 元组。每组标明两策略及各自 config_id，同一比较组同场景同用途的每侧应各有一种配置。完全没有涉及指定策略的计划返回空元组。

- A · prepare_samples 通过 resolve_experiment 验证全部计划与正式运行。按 experiment_id、comparison_id、scenario_id、seed、demand_id 匹配。跨组需求复用遵循 Descriptive 的独立性检查。有效两侧的行为版本必须一致。pairs 与 unmatched 按种子和需求编号排序。每条 Match 的 baseline、candidate 分别保留 SamplePoint、Exclusion 或 None（缺计划槽位）。双侧未运行对应一条含两个 NOT_RUN 的记录。history 保留未选定尝试。正式失败、未完成、执行失败、指标缺失、空值和非有限值沿用原分类。
- B · difference 为候选减基准，保留原单位与符号。比例指标的 percentage_points、mean_percentage_points 乘 100 展示。组级 relative_change 为配对候选均值减配对基准均值再除以配对基准均值，空组或基准均值为零返回 None。0.50 到 0.62 为 +12 个百分点、相对增加 24%。[1,3] 对 [2,3] 相对增加 25%，额外单侧样本不影响结果。
- C · 只取完整对，每对一票。差分投影在内部复用 Descriptive 的 _summarize_group。mean、variance、std、median 分别为差值均值、分母 n−1 的样本方差、其平方根和中位数。n=0 四项为空，n=1 仅均值和中位数有效。
- D · 区间为均差 ± t 分位数 × s/√n，分位概率为 (1+置信水平)/2。t_statistic 为均差除以标准误，自由度 n−1，p_value 为 2 × t.sf(|t|,df)。少于两对或差值方差为零时，t 和 p 均为空并保留 test_reason。零方差保留退化区间。SciPy 缺失时保留描述量和不可用原因。手算 [1,1,1] 对 [2,4,6] 得 [1,3,5]，均值及中位数 3，方差 4，标准差 2，95% 区间约 [−1.9683,7.9683]，t≈2.59808，df=2，p≈0.12169。测试交叉核对 scipy.stats.ttest_rel、反向符号和 90% 区间。
- E · test_real_four_strategies_restored 通过真实 Runner、Model、Collector、Metrics、Persistence 与统计模块，使用三种子小型夹具并追加一次重跑。六种两两组合均检验正式换选前后样本、配对身份、冻结性、输入逆序等值。完整对齐时对照 Descriptive 两侧均值及其差。测试数据仅用于功能验证。

## F · 实际回归

项目根目录使用 .venv 的 Python，参数为 -B -m pytest -p no:cacheprovider -v --tb=short，专项目标 tests/test_paired.py，完整目标 tests。阶段日志为累计覆盖。

|阶段|通过数|日志|
|---|---:|---|
|A|7|[匹配](p0-paired-a.log)|
|B|8|[差值](p0-paired-b.log)|
|C|10|[描述统计](p0-paired-c.log)|
|D|18|[推断](p0-paired-d.log)|
|E|20，2.28 秒|[最终专项](p0-paired-unit.log)|
|F|453，9.98 秒|[完整回归](p0-paired.log)|

与 p0-descriptive-current.log 逐项核对，原 433 个 PASSED 节点和本批 20 个节点之和与完整日志一致。Git 工作区在开始前已有其他阶段变更。本轮仅新增上列三个文件和本地忽略的六份日志。git diff --check 通过，无暂存或提交。

## SHA-256 核对

按包内目录及文件名列出，原文件起止值一致时只展示一次。

|源码|核对|最终 SHA-256|
|---|---|---|
|seat_sim/config.py|一致|E021538464C916A83F9D60EA10D0A2B97D25010EE5373CA1164B7F10E8E925E2|
|seat_sim/__init__.py|一致|33DF7D41DD975BCC14A82B54A4FDFFFA7D8DF59E3630B7E0D4226D6883CF4521|
|analysis/collector.py|一致|BBF2E6E2DE1FD6E58AA1046B33AB6B8B77729307DBF6368BFC5F6C1D0C64C35F|
|analysis/descriptive.py|一致|BB127771F8A9C4A3C36044E7A3DB36538AC38C050C639EF81976F86952AA2ED3|
|analysis/metrics.py|一致|3C1669618C527CC0A3DB9ECF2C9AE8BC0AFFA48976D4E1CC6B2453CAD3FD147C|
|analysis/paired.py|新增|2E81D1CA728B38B65A91F30A6F1D5C8FD20E17BCE9F608D93DD24E39E90F9750|
|analysis/statistics.py|一致|AFCC3B12940335B28F43B10D726626CEE3B984D17396C272CD5DCF50EAFDCCF1|
|analysis/__init__.py|一致|68C5627712E5B886104934A603478C5F7A89599EF59168C22CC392D760CE4460|
|experiments/persistence.py|一致|A1D2A09DEE3A99EA481C7A504654A57532A851D6AC9F4763CBA2470561D9B67B|
|experiments/runner.py|一致|75CC8CF66C0AA9C0C851510A2988386287D9F12207880448EC501439151CD4D3|
|experiments/scenarios.py|一致|CB0DE2DBEC43383529E57EEE55A450314F7206D7AB862D48893F8ADEDB4DEC80|
|experiments/timing.py|一致|FBA8E7AA795625D4B348EE9EE5FF71F9672EF0D81C2BA8174254DAF2D4DDB850|
|experiments/_json_codec.py|一致|916257C5B0FD06D5E54DB804E6BE0C290ED7780F485736F8BCCC64D5E7E21631|
|experiments/__init__.py|一致|87434316645B327E2DFDEA6E2B6784822A317C3FD3D9F407BAFD875066021687|
|simulation/model.py|一致|841378E36A7C47D347F82AC1954868DC0FE35A0F7D4B2B9EB5CBB5B3EF10CB71|
|simulation/queue.py|一致|94BF6FAAB6D4B7E1416A37B062A48076D141D7B79A8BB7557B2699B8FBB703D3|
|simulation/reservation.py|一致|B05B4D42812F064F3C89106A63848F1121AC9DD97EF8C9326584EF3CED3EE8A7|
|simulation/room.py|一致|45F6CA03B5FDB3567AD0C990A533B5D852EFF2AD486789B528562ACBCD0383D7|
|simulation/seat.py|一致|D9EE5A39083E7FCAE0326F39798D6C49D12BB838B6B62D5FA1974FA05C852E5F|
|simulation/student.py|一致|FCBB8802BB7597309E813141B0932CC87BC447BFEA74C06005B39A2530055423|
|simulation/__init__.py|一致|18319B8F90F8937AE2505AB236E778B12D6D9EA86748012338F87FFA9954D8BF|
|strategies/policy.py|一致|F9AF31F8DA53DCB6A01E8626FCF4B83ACE85AE9DB0EB61C4BC9AE1EB77D523BB|
|strategies/reservation.py|一致|0A5E3BC5B7137276AC62216CE762FF1DD64FB865C0267A3B88B4685FDB782BE5|
|strategies/selection.py|一致|27ACCCF51994450535135DA531B687FA55BFE0341692CA7460DE6D455AD764E6|
|strategies/__init__.py|一致|6251EBCA526342194091C3A1B211777E8A882A20CCD1CBEC92BE340C180FC7CD|

## 遗留风险

推断为探索性双侧配对 t 检验，p 值未经多重比较校正。小样本、偏态差值及非随机缺失影响解释，应同时报告有效对和排除情况。SciPy 缺失通过模拟导入失败覆盖。差分投影依赖 Descriptive 的内部函数，后续修改其契约时应保留集成回归。配置差异的业务授权仍由 Runner 和实验预检承担。未执行正式实验。
