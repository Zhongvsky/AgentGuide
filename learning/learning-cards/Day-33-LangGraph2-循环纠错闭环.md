# Day 33 · LangGraph ②：循环纠错闭环（`ToolNode` + 回边 + 熔断护栏）

> 第 33 / 62 个学习日（第 6 周 · 第 2 / 8 天）｜第 6 周 · LangGraph + VLM 多模态 + Agent Eval  
> **承前启后**：Day 32 我们用 `StateGraph` 搭好了单向条件路由图（DAG），每一条边都只往前走。今天我们只需要**把一条边指回上游节点**，就能把 DAG 升级为**带错误回溯与步数熔断的 `agent ⇄ tools` 循环纠错 Agent**，并直观对比它与 Day 18/22 手写 `while` 循环的结构差异。

---

## 一、 今日主题与核心目标

- **主题**：`add_messages` 消息归约器、`ToolNode` 工具执行与异常自愈捕获、带 `max_steps` 熔断的条件回边
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **有向无环图（DAG）→ 有环状态机（Cycle）**：
     - 只需在 `tools` 节点完成后加一条**静态回边** `tools -> agent`，Agent 就能在看到工具返回后决定：是继续调下一个工具、修正参数重试，还是直接输出最终回答结束流程。
  2. **为什么必须让工具报错回流，而不是直接抛异常炸穿整个图？**
     - 当模型传错参数（例如芯片型号不在白名单、增益值为负数）时，直接 `raise ValueError` 会导致整条诊断请求 500 崩溃；
     - 生产级做法是把异常捕获为一条带错误标记的 **`ToolMessage`** 写回 `messages`，沿回边送回 `agent` 节点——让模型亲自看到报错文案并**在下一轮自动修正参数重试**（Self-Correction）。
  3. **有环图的生命线：运行时步数熔断（`max_steps`）**：
     - 一旦拓扑中存在环，就必须防止“模型一直传错参数 → 一直重试 → 烧光 Token”。
     - 今天我们升级条件路由：除了判断“有没有 `tool_calls`”，还要优先判断“是否触及 `max_steps`”，一旦触顶立即跳入 `"halt"` 兜底收尾节点，而不是死循环。
  4. **今日拓扑架构（`agent ⇄ tools` + `halt` 熔断出口）**：
     ```mermaid
     flowchart LR
         S((START)) --> A["agent<br/>推理决策 (steps + 1)"]
         A -.->|"有 tool_calls 且未超限"| T["tools (ToolNode)<br/>执行工具 / 异常转 ToolMessage"]
         T -->|"静态回边：继续观察"| A
         A -.->|"有 tool_calls 但达 max_steps"| H["halt<br/>熔断兜底收尾"]
         A -.->|"无 tool_calls"| E((END))
         H --> E
     ```
- **今日 3 个紧凑关卡（`day33.py`，纯离线零网络阻塞）**：
  - **关卡 1**：`make_agent_node`——封装 Agent 决策节点，调用注入的模型函数并返回增量消息与递增后的 `steps`；
  - **关卡 2**：`route_after_agent`——实现带 `max_steps` 优先熔断的条件路由（区分 `"tools"` / `"halt"` / `END`）；
  - **关卡 3**：`build_self_correcting_tool_graph`——装配支持工具报错自动捕获回流的 `agent ⇄ tools` 循环图，跑通「正常调用 / 参数报错自愈 / 死循环熔断」三组验收场景，并对照 Day 18/22 手写 `while` 循环做结构复盘。

---

## 二、 精选参考资源（≤3 条）

1. **LangGraph ToolNode 与错误处理文档**：<https://langchain-ai.github.io/langgraph/how-tos/tool-calling-errors/>
2. **LangGraph Persistence & Agent Loop Quickstart**：<https://langchain-ai.github.io/langgraph/tutorials/introduction/>
3. **LangGraph `add_messages` 与 MessagesState 说明**：<https://langchain-ai.github.io/langgraph/concepts/low_level/#working-with-messages-in-graph-state>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理清 `add_messages` 与自定义列表 Reducer 的异同、工具异常回流 `ToolMessage` 的自愈机制、`max_steps` 熔断优先级；
  - 回顾 Day 18/22 里自己手写 `while` 循环时维护 `tool_calls` 与 `max_steps` 的代码量与耦合点。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 `ToolAgentState`、ISP 工具集与 3 个模拟场景（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收与结构对照复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：实现 `make_agent_node`，确保不原地修改 `state`，每次执行只返回增量消息与 `steps + 1`；
- [ ] **必做（关卡 2）**：实现 `route_after_agent`，确保 `tool_calls` + 达 `max_steps` 时优先熔断至 `"halt"`；
- [ ] **必做（关卡 3）**：实现 `build_self_correcting_tool_graph`，跑通全部 3 大场景（含 `ToolMessage.status == "error"` 报错自愈闭环与 `halt` 熔断终止）。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-33-LangGraph2-循环纠错闭环/day33.py
```
**判定标准**：
1. 场景 A（正常单轮调用）：`steps == 2`，成功调用 `calc_halo_score` 并输出最终结论，`halted == False`；
2. 场景 B（参数报错自愈闭环）：第 1 轮传参触发工具 `ValueError` → 未崩溃且生成 `status="error"` 的 `ToolMessage` → 第 2 轮修正参数后成功拿到指标 → 第 3 轮输出最终回答（`steps == 3`，`halted == False`）；
3. 场景 C（持续重试触发熔断）：在 `max_steps=3` 时准确跳入 `"halt"` 节点终止，返回 `halted == True` 与熔断说明；
4. 终端打印：
   `🎉 [PASSED]: Day 33 关卡全通！LangGraph ToolNode 循环纠错与熔断闭环完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 6 周，Day 32–39）共 8 个学习日，本课为第 **2 / 8** 天，距离 **Day 39（LangGraph + VLM/算子 MCP + Agent Eval 离线基线）** 还有 **6** 个学习日。
- **⚠️ 前置物料预警**：
  - **Day 36（VLM 多模态）前**：抽空用 5 分钟探针测试本地/兼容端点是否支持 `image_url`（base64）传参，并准备 3–5 张合成脱敏画质测试图（含局部 ROI）；
  - **Day 38–39（Agent Eval）前**：提前执行 `uv add ragas`。
