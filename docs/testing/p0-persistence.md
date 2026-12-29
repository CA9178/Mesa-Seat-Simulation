# Experiment Persistence 开发与验收报告

依据 [修订后的设计](../design/persistence-design.md)。本批使用 Windows 本地文件系统、Python 3.15.3 和标准库实现串行实验库，测试使用 pytest 临时目录和小型夹具。

## 验证结论

|项目|实际结果|
|---|---|
|[专项日志](p0-persistence-unit.log)|22 passed in 7.32s|
|[完整日志](p0-persistence.log)|431 passed in 9.43s|
|用例核对|按 PASSED 节点名称比较 p2.log 的 409 项与新增 22 项之和，和完整日志相符|
|源码核对|原有 22 个 Python 源文件与本轮开始时的 SHA-256 全部一致|

项目根目录复现命令如下。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_persistence.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```

## 接口

从 seat_sim.experiments.persistence 导入 ExperimentStore。调用结束自动关闭文件描述符，写操作的系统锁随上下文退出释放。每次读取均以磁盘清单为准。

|接口|契约|
|---|---|
|ExperimentStore.create(root, config)|创建独立目录或复用同一配置，保存全部空槽。配置冲突、未知非空目录拒绝。|
|ExperimentStore.open(root, expected_config=None)|重新加载冻结配置并核验已索引历史。可额外比对预期配置。|
|inspect() / verify()|前者返回冻结 Manifest，核对配置与计划、选择链。后者逐文件验证并调用 resolve_experiment。pending_slots 列出可自动启动的槽，尚未预留的空槽由计划表示。|
|load_outcome(run_id) / load_batch()|按编号读取单次 RunOutcome，或按提交顺序恢复完整 BatchResult，可直接传给 summarize_batch。|
|save_batch(batch, expected_revision)|导入已有批次或追加兼容历史。已有提交必须是输入前缀，相同内容重复保存幂等。追加使用 inspect().revision 防止陈旧写入。导入只知道当时的正式选择。|
|resume(slot_ids=None)|先检查恢复，再执行未启动目标，按槽提交，返回清单。已启动或已完成的槽不会自动重复执行。|
|recover()|只核查和补登记已经发布的完整 Attempt。|
|acknowledge_interruption(run_id, reason)|人工确认 RUNNING 缺少完整结果，记录 INTERRUPTED 和原因。|
|retry(slot_id)|人工显式追加新 UUID。已有正式选择保持原值；首次运行在提交前中断且已确认时，为替代首跑预选新编号。|
|select_run(slot_id, run_id, reason)|只接受同槽已提交记录。切换时原子追加 sequence、slot_id、old_run_id、new_run_id、UTC timestamp、action 和 reason。重复相同选择幂等。|

建议调用顺序为 create → resume → verify → load_batch。重启后先 open → recover，查看 attempts 中的 RUNNING，查明中断原因后按需确认并重试。失败和未完成结果都保留原始计数、诊断和正式身份。无指标执行失败以 FAILED 登记，原 ExperimentRecord.metrics 仍为 None，统计模块继续区分执行失败。

## JSON 与提交协议

- config.json 保存规范 ExperimentConfig。manifest.json 保存完整计划、授权字段、配置指纹与文件摘要、修订号、Python/Mesa 版本、尝试登记与 selection_history。attempts/ 下文件名为原 run_id 的 SHA-256 加 .json。每个文件包含 RunOutcome 的完整记录、需求、预约意愿、随机种子、诊断、RunData 和 MetricsResult。
- UTF-8 JSON 封装 format、schema_version=1、kind、payload、payload_sha256。后者覆盖前四项。清单另存每个已提交文件的 SHA-256 与大小。读取时按本地字段契约恢复元组、枚举及预约子类型，重建 PairKey，核对需求摘要、槽位、版本、运行编号及重算业务指标。计时来自保存值。禁止未知类型、字段、版本和重复 JSON 键。单次完整性保护针对意外损坏。
- 预留 PENDING 后先写入 RUNNING，再调用 Runner.run_one。临时文件与目标同目录，flush、fsync、关闭并回读校验。Attempt 通过 os.link 无覆盖发布。随后一次 os.replace 发布新清单及正式选择。Windows writer.lock 使用 msvcrt 非阻塞字节锁，进程异常退出后通过操作系统重新获取，保留锁文件。
- 若清单仍为 RUNNING 且结果文件完整，按登记编号验证后补交。缺文件时等待人工确认。遇到损坏、错槽或哈希不符停止恢复。未登记的外部批量导入对象只允许原批次重试时匹配复用。存储提交异常保留异常及其 outcome，避免将写入错误当作业务失败。

## 故障与恢复证据

|专项测试|验证内容|
|---|---|
|test_round_trip_four_strategies、test_selection_history、test_multiple_selection_changes_are_append_only|四策略完整结果、冻结类型、统计摘要、重复保存、历史换选和重开|
|test_crash_boundaries、test_half_written_attempt|半截写入、同步失败、硬链接发布前后、清单替换前后，逐项核对前次成功结果，禁止恢复时重复调用仿真|
|test_manual_confirmation、test_failed_and_incomplete_no_auto_retry|进程中断语义、确认后换号、FAILED、INCOMPLETE、执行失败、未执行槽位|
|test_process_exit_and_lock|独立 Python 进程写锁冲突、持锁 os._exit 退出、另一进程重开并续跑、原结果核对|
|test_corruption_rejected、test_digest_conflict_even_with_valid_file_checksum|已索引文件缺失、截断、哈希不符、未知版本、额外字段、重复键及需求摘要冲突|
|test_conflict、test_safe_file_names_and_stale_revision、test_unindexed_import_is_idempotent|编号内容冲突、配置冲突、路径穿越输入、陈旧修订、导入清单发布失败及幂等重试|

## SHA-256 对照

原文件两次值相同时列一次完整摘要。路径以 src/seat_sim 为基准，seat_sim 前缀表示包根。

|文件|开始与结束对照|结束 SHA-256|
|---|---|---|
|seat_sim/config.py|一致|E021538464C916A83F9D60EA10D0A2B97D25010EE5373CA1164B7F10E8E925E2|
|seat_sim/__init__.py|一致|33DF7D41DD975BCC14A82B54A4FDFFFA7D8DF59E3630B7E0D4226D6883CF4521|
|analysis/collector.py|一致|BBF2E6E2DE1FD6E58AA1046B33AB6B8B77729307DBF6368BFC5F6C1D0C64C35F|
|analysis/descriptive.py|一致|E53B7893CB929F07B9428DD7C7BA1CC3AC627C583DE7F9F425735A9986450E06|
|analysis/metrics.py|一致|3C1669618C527CC0A3DB9ECF2C9AE8BC0AFFA48976D4E1CC6B2453CAD3FD147C|
|analysis/statistics.py|一致|AFCC3B12940335B28F43B10D726626CEE3B984D17396C272CD5DCF50EAFDCCF1|
|analysis/__init__.py|一致|68C5627712E5B886104934A603478C5F7A89599EF59168C22CC392D760CE4460|
|experiments/persistence.py|新增|A1D2A09DEE3A99EA481C7A504654A57532A851D6AC9F4763CBA2470561D9B67B|
|experiments/runner.py|一致|75CC8CF66C0AA9C0C851510A2988386287D9F12207880448EC501439151CD4D3|
|experiments/scenarios.py|一致|CB0DE2DBEC43383529E57EEE55A450314F7206D7AB862D48893F8ADEDB4DEC80|
|experiments/timing.py|一致|FBA8E7AA795625D4B348EE9EE5FF71F9672EF0D81C2BA8174254DAF2D4DDB850|
|experiments/_json_codec.py|新增|916257C5B0FD06D5E54DB804E6BE0C290ED7780F485736F8BCCC64D5E7E21631|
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

## Git 与适用边界

本轮修订原未跟踪的 docs/design/persistence-design.md，新增 src/seat_sim/experiments/persistence.py、src/seat_sim/experiments/_json_codec.py、tests/test_persistence.py 和本报告。两份日志位于 docs/testing，按仓库规则忽略。开始时已有 9 个修改文件、8 个未跟踪文件，均保留。git diff --check 通过，未暂存或提交。

恢复粒度为物理运行。窗口内中断没有可恢复的 Mesa 内存状态。外部导入前的换选历史无法从当前 BatchResult 反推。文件系统需支持硬链接和同卷原子替换。验证覆盖 Windows 本地进程故障，断电、网络共享、POSIX 锁行为和正式规模性能尚待独立验证。完整 load_batch 需要容纳全部原始历史，verify 会逐个读取并复算业务指标。本批未执行预实验或正式实验。
