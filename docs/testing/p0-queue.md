# P0 模块五 · FIFO 等待队列开发报告

依据 [V1.2 §2.3、§2.4、§3.1、§3.2](../需求分析与系统架构设计报告.md) 及本轮正式约束。交付 [queue.py](../../src/seat_sim/simulation/queue.py)、[test_queue.py](../../tests/test_queue.py)、本报告及下列日志。模块已完成，待验收。

## 实测结果

Windows，Python 3.15.3，pytest 9.2.0，项目虚拟环境。开发前 117 项通过。最终运行 **158 passed in 1.00s**，包括 Seat 25、Room 31、StudentAgent 29、Selection 32、FIFO 41。四个已验收模块源码的 SHA-256 在开发前后完全一致。

| 检查范围 | 累计通过 | 详细日志 |
|---|---:|---|
| 不可变 QueueEntry、截止边界 | 6 | [01](p0-queue-01.log) |
| 容器、查询与构造检查 | 9 | [02](p0-queue-02.log) |
| 到达预检、耐心参数、重复编号 | 15 | [03](p0-queue-03.log) |
| 批量入队、同批洗牌、随机流隔离、异常保护 | 25 | [04](p0-queue-04.log) |
| 多人超时、中间成员删除、放弃确认 | 28 | [05](p0-queue-05.log) |
| 只读资格、超时阻断、实际持座核验 | 32 | [06](p0-queue-06.log) |
| 队列与学生双向一致性 | 38 | [07](p0-queue-07.log) |
| 同刻事件、跨窗口清场和竞争补选协作 | 41 | [08](p0-queue-08.log) |
| 全部业务测试 | 158 | [回归日志](p0-queue.log) |

第六轮首次运行时，中间成员删除测试的一段断言误放在另一个用例中，引发 NameError。修正位置后重新执行，第六轮日志为复测结果。各轮是累计检查，不能相加计算用例数。

另用两个 Python 进程执行[跨进程复现检查](p0-queue-replay.log)。给定相同测试场景、分钟、种子和成员集合，反转输入顺序并更换 PYTHONHASHSEED 后，混合类型编号的结果均为 `('B', '3', 0, 12, 'A', 3)`。测试数据没有写入实验配置。

## 实现与交接

WaitingQueue(scenario_id, seed) 使用有序 dict，键为学生业务编号，值为冻结的 QueueEntry(student_id, enqueue_time, deadline)。len、contains、get_entry 和 snapshot 分别返回队长、成员存在性、指定成员和只读队序元组。指定成员删除仅由两个确认接口完成，避免无原因删除等待记录。

1. 入队前可调用 validate_arrivals(students, current_time, patience_by_id) 预检 ARRIVED 批次。外部对全批学生调用 start_waiting 后，enqueue_batch 使用相同参数复核 WAITING 状态、无持座、起点、编号唯一性及本批期限映射。全部通过后才洗牌并追加。每分钟一次非空批次，空批次不占用该分钟。
2. 先按整数值、后按字符串字典序规范化编号，保留整数与字符串的类型差异。用队列用途标识、场景、种子及分钟的 JSON 编码创建批次专属 random.Random，再对本批洗牌一次。旧队列不重排，不使用内置 hash() 或 Selection 的随机流。复现条件包括相同分钟与相同成员集合，增减成员后不保证共同成员的相对顺序。
3. 耐心为外部提供的正整数分钟。deadline = enqueue_time + patience_minutes。expired_entries(t) 按队序返回所有 t ≥ deadline 的记录，不修改队列。外部先执行 abandon_waiting(t)，再用 confirm_abandoned(student, t) 核对等待记录、退出时间和原因并删除指定成员。归档及 Mesa 注销留给后续 Model。
4. eligible_student_ids(free_capacity, t) 只读返回队首至多可用座位数的编号。任何位置仍有超时成员时抛出 RuntimeError，空座数为零也不会掩盖遗漏。Selection 计算方案不会出队。
5. 外部按队序执行 Room.assign 和 StudentAgent.take_seat，最后调用 confirm_seated(student, t, room=room)。相较原草案增加必传关键字参数 room，仅通过公开 get_seat 核实实际占用状态和持有人。队首资格、时限和本段成功记录均通过才删除。即到即坐的等待时长为零。
6. 提交完成后通过 check_consistency(students_by_id) 对照完整学生映射，检查时间顺序、归属、状态、等待起点和遗漏成员。窗口边界先保存 snapshot，清场沿用同一队列，保留原队序、起点及截止时间。

## 协作边界与复测

跨模块用例手动调用真实接口，验证同刻释放、超时、新到达时原有效队首获座，新到者留队；同座竞争的补选者也按原队序确认；截止时等待者可以在清场放弃或入座。队列操作失败不会部分写入队列。队列不回滚外部已经提交的 Room 或 StudentAgent 变更，后续 Model 仍需协调组合预检与提交。未实现调度器、其他管理策略或正式实验。

项目根目录复测命令：

```powershell
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests/test_queue.py
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -v tests
```
