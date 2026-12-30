# Day 34 学习复盘 · LangGraph ③：断点恢复与 HITL（`Checkpointer` + `interrupt` + `Command`）

> 完成日期：2026-12-30（周三）  
> 阶段：第 6 周 · 第 3 / 8 天（LangGraph + VLM 多模态 + Agent Eval）  
> 代码入口：[day34.py](day34.py) ｜ 任务卡：[../../learning-cards/Day-34-LangGraph3-断点恢复与HITL.md](../../learning-cards/Day-34-LangGraph3-断点恢复与HITL.md)

---

## 一、 核心心智模型沉淀

1. **为什么需要 `Checkpointer` + `thread_id`**：
   - 在真实服务端中，高危写操作（如修改线上 ISP 参数）不能通过 `input()` 阻塞 HTTP 连接等待人工审批。
   - `Checkpointer`（开发期 `InMemorySaver`，生产期无缝替换为 `SqliteSaver` / `PostgresSaver`）充当全局多租户状态数据库，在每个 Super-step 结算点自动落盘不可变快照（`Checkpoint`）；
   - `config={"configurable": {"thread_id": ...}}` 作为会话主键，将不同并发工单隔离在互不干扰的存储桶中，实现“挂起释线程 → 跨请求隔离 → 断点精准恢复”。
2. **`interrupt(payload)` 与 `Command(resume=...)` 的底层原理（Replay 重放）**：
   - `interrupt(payload)` 是双向传递门：首次触发时立即中止节点并向外暴露 `payload`（可通过 `StateSnapshot.interrupts`、`StateSnapshot.tasks` 或首轮 `invoke` 返回值 `__interrupt__` 获取）；
   - 当通过 `app.invoke(Command(resume=decision), config)` 恢复时，由于 Python 无法跨进程序列化栈帧与行号，LangGraph 会**从被中断节点的开头重新执行（Replay）**，再次遇到 `interrupt()` 时按顺序匹配并返回 `decision`；
   - **工程铁律**：绝不能将非幂等副作用放在 `interrupt()` 之前；挂起前如需发通知，应拆为独立前置节点（如 `propose -> notify -> approval`），或在外部通知服务基于 `(ticket_id, step)` 幂等键去重。
3. **`app.get_state(config)` 与 `StateSnapshot`**：
   - `app.invoke(...)` 仅返回状态字典，而 `app.get_state(config)` 返回的 `StateSnapshot` 具名元组才包含权威调度状态 `.next`（暂停时为 `("approval",)`，彻底结束为 `()`）、`.values`、`.tasks` 与 `.interrupts`。

---

## 二、 实战踩坑与原理深挖实录

| 关卡 / 主题 | 现象 / 疑问 | 根因与核心认知 | 解决方案 |
|---|---|---|---|
| 1 (`interrupt` 参数) | `TypeError: Type is not msgpack serializable: Interrupt` | 向 `response_schema=` 传入了 `{字段: Python类型}` 字典；LangGraph 将 `dict` 视为 JSON Schema 原样放入 `Interrupt`，导致 `ormsgpack` 无法序列化 `bool`/`Optional`/`str` 类型对象 | 省略 `response_schema` 直接传 `interrupt(payload)`，或传入真正的 `TypedDict` / Pydantic `BaseModel` **类**由 `TypeAdapter` 生成 JSON Schema（注意 `BaseModel` 会返回模型实例而非 `dict`） |
| 1 (`payload["prompt"]`) | 若直接 `state.get("prompt")` 会得到 `None` | 上游 `TuningHITLState` 无 `prompt` 键 | 在 `human_approval_node` 中主动拼接可读审批提示文案，并做好 `(decision.get("comment") or "").strip()` 兜底 |
| 2 (`StateGraph` 构造) | 疑惑 `build_hitl_tuning_graph` 为何不读取 `state` | 建图与编译期只负责装配拓扑和注入持久化器 `builder.compile(checkpointer)`；运行时才由引擎向节点/路由喂入 `state` 或由外部调用 `app.get_state(config)` | 使用 `StateGraph(TuningHITLState)` 装配 4 节点及 `add_conditional_edges` 并绑定 `checkpointer` 编译 |

---

## 三、 实测验收结果（四大端到端场景全通）

| 场景 | `paused` | `applied` | `final_value` | 轨迹 |
|---|---|---|---|---|
| A: LOW 自动放行 | `False` | `True` | `1.08` | `propose:CCM_SAT=1.08:LOW -> approval:auto -> apply:CCM_SAT=1.08` |
| B: HIGH 改值批准 | `True` | `True` | `5.5` | `propose:FGF_HALO_SUPPRESS=8.0:HIGH -> approval:approved -> apply:FGF_HALO_SUPPRESS=5.5` |
| C: HIGH 人工驳回 | `True` | `False` | `None` | `propose:TMC_STRENGTH=9.5:HIGH -> approval:rejected -> abort:TMC_STRENGTH` |
| D: 隔离后恢复 d1 | `True->False` | `True` | `7.2` | `propose:FGF_RING_GAIN=7.2:HIGH -> approval:approved -> apply:FGF_RING_GAIN=7.2` |

- 终端输出：`🎉 [PASSED]: Day 34 关卡全通！LangGraph Checkpointer 断点恢复与 HITL 人工审批闭环完成！`

---

## 四、 面试高频追问自检

1. **多 Worker / 多副本 FastAPI 集群中，为什么不能用 `InMemorySaver`？换成持久化数据库后，长期挂起或版本升级的 Checkpoint 有什么隐患？**  
   → 内存持久化器无法跨进程/跨机器共享，且重启即丢；生产需用 `SqliteSaver`/`PostgresSaver`，并针对长期未审批工单配置 TTL 过期策略，以及针对代码升级导致节点名或状态字段变更的旧 Checkpoint 做版本隔离/迁移或兜底重开。
2. **为什么 `interrupt()` 之前禁止写非幂等副作用？如果使用 `app.get_state(config).next` 相比仅看 `state.get("__interrupt__")` 有什么优势？**  
   → 恢复时会从节点开头重放（Replay）；`get_state(config).next` 同时兼容动态 `interrupt()` 与静态 `interrupt_before` 断点，还能在连续多断点场景与跨 HTTP 请求无本地返回值场景下准确判定图是否收敛到 `END`（`()`）。
