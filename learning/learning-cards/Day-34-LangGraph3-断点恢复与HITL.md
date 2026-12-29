# Day 34 · LangGraph ③：断点恢复与 HITL（`Checkpointer` + `interrupt` + `Command`）

> 第 34 / 62 个学习日（第 6 周 · 第 3 / 8 天）｜第 6 周 · LangGraph + VLM 多模态 + Agent Eval  
> **承前启后**：Day 33 我们打通了 `agent ⇄ tools` 循环纠错，并在最后留下一个生产痛点——**遇到高危写操作（如修改生产 ISP XML 参数）或跨 HTTP 请求人工确认时，内存态图无法暂停与续跑**。今天我们为图接入 `Checkpointer` 持久化引擎与 `interrupt` 人工审批机制，跑通“挂起存档 → 跨线程隔离 → 人工裁决恢复”的完整 HITL（Human-in-the-Loop）闭环。

---

## 一、 今日主题与核心目标

- **主题**：LangGraph Persistence（`InMemorySaver` / `SqliteSaver` 抽象）、`thread_id` 会话隔离、`get_state` 状态快照检查、`interrupt` 与 `Command(resume=...)` 人工审批
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **Checkpointer 在每个 Super-step 结束时做了什么？**
     - 编译图时传入 `checkpointer`，LangGraph 就会在每个超步结算完成后，自动按 `config={"configurable": {"thread_id": "..."}}` 保存一份不可变的状态快照（Checkpoint），包括当前 `values` 与下一步待执行节点 `next`。
     - 不同 `thread_id` 的状态在 Checkpointer 中完全物理隔离，互不串扰（本地零依赖验证用 `InMemorySaver`，生产持久化只需替换为 `SqliteSaver` / `PostgresSaver`，图代码一行不用改）。
  2. **`interrupt(payload)` 与 `Command(resume=value)` 的底层机制（重要暗坑！）**：
     - 当节点执行到 `interrupt(payload)` 时，图引擎**立刻中止当前节点执行**，保留上一步快照并把 `payload` 暴露在状态与返回值的 `__interrupt__` 中，等待外部人工裁决；
     - 当外部通过 `app.invoke(Command(resume=decision), config)` 恢复执行时，LangGraph 会**从被中断节点的开头重新执行一次**，此时 `interrupt(payload)` 不再挂起，而是直接把 `decision` 作为返回值交给你！
     - **工程铁律**：`interrupt(...)` 之前的逻辑在恢复时会**重放（Replay）**，因此**绝对不要把发邮件、写库、扣费等副作用放在 `interrupt()` 之前**！
  3. **今日业务场景：ISP 高危调参审批工作流**：
     ```mermaid
     flowchart LR
         S((START)) --> P["propose<br/>生成调参提案与风险评级"]
         P --> A{"approval<br/>LOW 自动放行<br/>HIGH 触发 interrupt() 挂起"}
         A -.->|"approved"| AP["apply<br/>写入生效配置"]
         A -.->|"rejected"| AB["abort<br/>拒绝并保留原配置"]
         AP --> E((END))
         AB --> E
     ```
- **今日 3 个紧凑关卡（`day34.py`，纯离线零网络阻塞）**：
  - **关卡 1**：`human_approval_node`——区分 `LOW` 自动放行与 `HIGH` 触发 `interrupt(...)` 挂起，并支持人工“批准 / 覆写调参值（`override_value`）/ 驳回”三种裁决；
  - **关卡 2**：`build_hitl_tuning_graph`——装配 4 节点 HITL 调参审批图并绑定传入的 `checkpointer` 编译；
  - **关卡 3**：`run_hitl_workflow`——驱动「首轮运行 → `get_state` 探测暂停断点 → `Command(resume=...)` 恢复收尾」闭环，验证多 `thread_id` 并发隔离。

---

## 二、 精选参考资源（≤3 条）

1. **LangGraph Persistence（Checkpointer 与 Thread 概念）**：<https://langchain-ai.github.io/langgraph/concepts/persistence/>
2. **LangGraph Human-in-the-Loop（`interrupt` 与 `Command`）**：<https://langchain-ai.github.io/langgraph/concepts/human_in_the_loop/>
3. **LangGraph `interrupt` API Reference**：<https://langchain-ai.github.io/langgraph/reference/types/#langgraph.types.interrupt>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理解为什么 `interrupt()` 恢复时会重放当前节点、以及为什么外部必须传入 `{"configurable": {"thread_id": ...}}`；
  - 理清 `app.get_state(config)` 返回快照中的 `.next` 与 `.tasks`（`interrupts`）字段用途。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 `TuningHITLState`、预置 `propose`/`apply`/`abort` 节点（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 4 场景验收与复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：实现 `human_approval_node`，跑通低风险自动通过与高风险 `interrupt` 挂起/改值/驳回；
- [ ] **必做（关卡 2）**：实现 `build_hitl_tuning_graph`，完成 `propose -> approval -> (apply / abort)` 装配并接入 `checkpointer`；
- [ ] **必做（关卡 3）**：实现 `run_hitl_workflow`，通过 `get_state` 检测断点并用 `Command(resume=...)` 恢复完成 4 组端到端验收（含双 `thread_id` 并发隔离）。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-34-LangGraph3-断点恢复与HITL/day34.py
```
**判定标准**：
1. 场景 A（低风险 `LOW`）：不触发中断（`paused == False`），自动批准并走到 `apply` 落盘生效；
2. 场景 B（高风险 `HIGH` 批准且人工微调 `override_value`）：首轮在 `"approval"` 挂起（`paused == True`、`next_nodes == ("approval",)`），`Command(resume=...)` 恢复后按人工修正值生效；
3. 场景 C（高风险 `HIGH` 驳回）：挂起后由人工驳回，精准分流至 `"abort"` 节点，拒绝生效且 `applied == False`；
4. 场景 D（双 `thread_id` 并发隔离）：`thread_high_1` 挂起期间，`thread_low_2` 独立跑完互不干扰，随后 `thread_high_1` 仍能从原断点恢复；
5. 终端打印：
   `🎉 [PASSED]: Day 34 关卡全通！LangGraph Checkpointer 断点恢复与 HITL 人工审批闭环完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 6 周，Day 32–39）共 8 个学习日，本课为第 **3 / 8** 天，距离 **Day 39（LangGraph + VLM/算子 MCP + Agent Eval 离线基线）** 还有 **5** 个学习日。
- **⚠️ 前置物料预警**：
  - **Day 36（VLM 多模态）前**：空闲时用 5 分钟探针测试当前本地/兼容端点是否支持 `image_url`（base64）多模态传参，并备好 3–5 张合成脱敏画质测试图（含局部 ROI）；
  - **Day 38–39（Agent Eval）前**：提前执行 `uv add ragas`。
