# Day 32 · LangGraph ①：状态与路由（`StateGraph` + Reducer + 条件边）

> 第 32 / 62 个学习日（第 6 周 · 第 1 / 8 天）｜第 6 周 · LangGraph + VLM 多模态 + Agent Eval  
> **承前启后**：你已按个人节奏跳过 Day 29–31（可观测与容器部署专题，后续可按需回补），今天直接启航第 6 周核心编排框架 **LangGraph**。在第 15–23 天我们曾用纯 Python `while` 循环手写 ReAct 与原生 Tool Calling 调度器——当逻辑变成多分支、多专家、可升级、可中断恢复时，手写 `if/else + while` 会迅速演变成难以维护的面条代码。今天我们用 `StateGraph` 把 **ISP 画质故障初筛与多路路由工作流** 建模为显式有向图，打下项目二（画质故障自动诊断 Agent）的编排地基。

---

## 一、 今日主题与核心目标

- **主题**：LangGraph 核心原语——`TypedDict` 共享状态（State）、归约器（Reducer）、节点局部更新（Node Delta）与条件边（Conditional Edges）
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **为什么从手写 `while` 循环升级到 `StateGraph`？**
     - 手写循环把“状态读写、业务逻辑、跳转控制”揉在同一个函数里，一旦引入多分支汇聚、异常回溯或人工审批（HITL），很难追踪“当前走到哪一步、谁改了哪些字段”。
     - LangGraph 把工作流拆成三个正交概念：**State（共享黑板）**、**Node（纯计算工人）**、**Edge（显式流转路由表）**。每个节点只关心“读黑板 → 干一件事 → 交回局部更新补丁”。
  2. **State 的两种更新语义：覆盖 vs 归约（Reducer）**
     - 默认字段采用 **Overwrite（覆盖）** 语义：新返回的键值会直接替换旧值；
     - 日志/轨迹/消息历史等累积型字段需要通过 **Reducer** 定义合并策略（如保序追加、清洗空值、去重且不原地篡改旧列表）。
  3. **条件边（Conditional Edges）的职责边界**
     - 路由函数只读取当前 State，返回下一个目标节点标识；**绝不修改 State，也尽量不做重型 I/O**。
     - 当存在安全闸门（如置信度不足、类型未知）时，必须优先于业务分支命中人工兜底节点。
  4. **今日拓扑架构（多路分发 → 汇聚 → 二次升级判定）**：
     ```mermaid
     flowchart LR
         S((START)) --> P["parse_ticket<br/>工单解析"]
         P -->|"unknown / conf < 0.6"| M["manual_triage"]
         P -->|"halo"| H["halo_expert"]
         P -->|"noise"| N["noise_expert"]
         P -->|"color_cast"| C["color_expert"]
         M & H & N & C -->|"severity == P0"| E["escalate_alert"]
         M & H & N & C -->|"otherwise"| R["compile_report"]
         E --> R
         R --> Z((END))
     ```
- **今日 3 个紧凑关卡（`day32.py`，纯离线零网络阻塞）**：
  - **关卡 1**：`merge_trace`（状态归约器）与 `parse_ticket_node`（工单解析节点，输出局部状态补丁）；
  - **关卡 2**：`route_after_parse`（主分支条件路由与安全闸门）与 `route_after_specialist`（P0 升级二次路由）；
  - **关卡 3**：`build_isp_routing_graph`（装配并编译完整的 7 节点条件路由图，跑通 6 条典型工单并导出 Mermaid 拓扑）。

---

## 二、 精选参考资源（≤3 条）

1. **LangGraph Graph API 官方概览（State / Nodes / Edges / Reducers）**：<https://langchain-ai.github.io/langgraph/concepts/low_level/>
2. **LangGraph Conditional Edges 与 Branching 指南**：<https://langchain-ai.github.io/langgraph/how-tos/branching/>
3. **LangGraph Python 教程（Quickstart）**：<https://langchain-ai.github.io/langgraph/tutorials/introduction/>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理清「覆盖 vs 归约」、「节点只返回增量补丁」、「路由函数只读不改」三个核心心智模型；
  - 确认本地环境已装好 `langgraph`（当前工作空间已预装 `langgraph 1.2.16`）。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 `ISPTicketState` 与测试工单脚手架（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 全量验收与 Mermaid 拓扑复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：实现 `merge_trace`（非空保序不可变归约）与 `parse_ticket_node`（确定性解析并仅返回增量字段）；
- [ ] **必做（关卡 2）**：实现 `route_after_parse`（低置信度优先兜底）与 `route_after_specialist`（P0 升级判定）；
- [ ] **必做（关卡 3）**：实现 `build_isp_routing_graph`，通过全部 6 条 ISP 工单的端到端路径与状态验收，并核对 Mermaid 拓扑结构。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-32-LangGraph1-状态与路由/day32.py
```
**判定标准**：
1. 关卡 1：`merge_trace` 正确过滤空白/None 且不原地篡改入参；`parse_ticket_node` 返回精确局部字段集合，正确处理单命中、多命中、平票与零命中；
2. 关卡 2：`route_after_parse` 在 `defect_type="halo"` 且 `confidence=0.45` 时仍优先拦截至 `"manual_triage"`，未知类型安全兜底；`route_after_specialist` 准确区分 P0/P1；
3. 关卡 3：6 条端到端工单的 `trace` 轨迹、`suggested_module`、`escalated` 与 `final_report` 100% 匹配契约，且输出有效 Mermaid 流程图；
4. 终端打印：
   `🎉 [PASSED]: Day 32 关卡全通！LangGraph StateGraph 状态归约与条件路由闭环完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 6 周，Day 32–39）共 8 个学习日，本课为第 **1 / 8** 天，距离 **Day 39（LangGraph + VLM/算子 MCP + Agent Eval 离线基线）** 还有 **7** 个学习日。
- **⚠️ 前置物料预警（提前准备，不占编码时间）**：
  - **Day 36（VLM 多模态）前**：① 用 5 分钟探针测试当前本地/兼容模型端点是否支持 OpenAI `image_url`（base64）多模态输入与结构化输出；② 准备 3–5 张合成脱敏画质测试图（含局部 ROI）；
  - **Day 38–39（Agent Eval）前**：提前执行 `uv add ragas`（当前环境 `langgraph` 与 `pillow` 已就绪，`ragas` 尚未安装），并初步梳理 Golden Dataset 输入输出样例。
