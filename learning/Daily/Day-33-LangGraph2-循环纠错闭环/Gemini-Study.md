# Day 33 学习复盘 · LangGraph ②：循环纠错闭环（`ToolNode` + 回边 + 熔断护栏）

> 完成日期：2026-12-29（周二）  
> 阶段：第 6 周 · 第 2 / 8 天（LangGraph + VLM 多模态 + Agent Eval）  
> 代码入口：[day33.py](day33.py) ｜ 任务卡：[../../learning-cards/Day-33-LangGraph2-循环纠错闭环.md](../../learning-cards/Day-33-LangGraph2-循环纠错闭环.md)

---

## 一、 核心心智模型沉淀

1. **从 DAG 到有环状态机（Cycle）**：
   - 只需添加一条静态回边 `tools -> agent`，单向路由图就演化为多轮推理-观测闭环，同时原生兼容一轮并行多工具调用与多轮串行依赖调用。
2. **超步结算（Super-step）与 `add_messages` 归约器**：
   - 节点函数（满足 `StateNode` 鸭子类型 `_Node` 协议或 `Runnable` 接口）只负责读取当前快照并产出局部增量字典；引擎在两个节点切换之间的超步结算点自动调用归约器更新 `State`。
   - `add_messages` 按消息 `id` 执行 **Append-or-Update**（新 ID 追加，同 ID 覆盖），要求节点统一返回 `[ai_message]` 列表以对齐 `List[BaseMessage]` 类型契约并兼容多条并发增量的情况。
3. **异常回流自愈 vs 崩溃**：
   - 通过 `ToolNode(tools, handle_tool_errors=True)` 统一接管工具路由与分发，将工具抛出的 `ValueError` 等参数错误捕获为 `ToolMessage(status="error")` 并沿回边喂回模型，驱动模型下一轮自我修正参数。
4. **有环图的熔断优先路由与协议闭环**：
   - 条件路由 `route_after_agent` 必须将 `steps >= max_steps` 置于工具派发之前，在触发工具副作用前直接抢占切往 `halt_node`；
   - 生产多轮续聊中若存在未响应的 `AIMessage.tool_calls`，需在 `halt_node` 补齐合成错误 `ToolMessage` 或用 `RemoveMessage` / 同 ID 覆写保持原子组协议合法，避免下轮请求 OpenAI API 报 400 错误。

---

## 二、 实战踩坑与修复实录

| 关卡 | 踩坑现象 | 根因 | 修复思路 |
|---|---|---|---|
| 1 (`make_agent_node`) | `AssertionError: messages 增量异常` | 返回了单个 `AIMessage` 对象而非单元素列表 | 改为 `{"messages": [ai_message], "steps": steps + 1}` |
| 2 (`route_after_agent`) | `AIMessage(content='done', tool_calls=[])` 被误路由到 `"tools"` | 使用了 `getattr(..., "tool_calls", None) is not None`，而 `AIMessage.tool_calls` 默认值为空列表 `[]`（`[] is not None` 为 `True`） | 改为真值判断 `if getattr(msg_latest, "tool_calls", None):`；并区分好数值 `0`（应避开 `or` 误伤）与列表非空判断的差异 |

---

## 三、 实测验收结果（三大端到端场景全通）

| 场景 | `steps` | `halted` | 工具消息数 | 最终输出摘要 |
|---|---|---|---|---|
| A: 正常单轮调用 | `2` | `False` | `1` | `诊断完成，工具实测：chip=SA8155, edge_gain=5.0, halo_risk=6.75, level=HIGH` |
| B: 报错自动纠错 | `3` | `False` | `2` | `已自动纠错重试并完成诊断：chip=SA8295, edge_gain=6.0, halo_risk=8.1, level=HIGH` |
| C: 死循环熔断 | `3` | `True` | `2` | `【熔断终止】已达到最大推理步数上限 (steps=3, max_steps=3)...` |

- `app.get_graph().draw_mermaid()` 正确输出 `agent`、`tools`、`halt`、`__start__`、`__end__` 及循环回边拓扑；
- 终端输出：`🎉 [PASSED]: Day 33 关卡全通！LangGraph ToolNode 循环纠错与熔断闭环完成！`

---

## 四、 面试高频追问自检

1. **是否所有工具异常都应该通过 `handle_tool_errors=True` 回流给模型重试？**  
   → 不应一刀切。参数越界、枚举名错误等“模型可修正”的校验类异常适合回流自愈；而权限越界、SQL 只读安全拦截、网络超时或鉴权失效等“不可自愈/安全红线”异常应分级处理，防止模型反复尝试或绕过护栏。
2. **为什么不能只依赖 LangGraph 默认的 `recursion_limit=25`，还要手写业务级 `max_steps` + `halt` 节点？**  
   → 默认 `recursion_limit` 触发后会直接抛出 `GraphRecursionError` 异常中断请求，且按图跳转步数（node hops）而非推理轮次计数；业务级 `halt` 节点能按模型推理轮次精确控预算，并在熔断时输出结构化兜底文案与 `halted=True` 状态。
