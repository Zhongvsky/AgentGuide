# Day 35 · LangGraph ④：Subgraph 与协作模式（Subgraph + `Send` 并行 + Supervisor）

> 第 35 / 62 个学习日（第 6 周 · 第 4 / 8 天）｜第 6 周 · LangGraph + VLM 多模态 + Agent Eval  
> **承前启后**：Day 32–34 我们打通了路由、循环纠错与 Checkpointer 人工审批，但始终运行在**单图单线程**中。进入画质诊断真实场景后，一张复杂夜景样张往往同时存在多个待排查 ROI（边缘 Halo、暗部噪声、高光鬼影），串行处理既慢又容易让各模块中间变量把主状态字典撑爆。今天我们用 **Subgraph（子图状态隔离）+ `Send`（动态 Map-Reduce 扇出）+ Supervisor 汇总** 搭建多角色并发协作流，为明天接入 VLM 初筛做最后一块编排拼图。

> **⚠️ 前置物料预警（请在明天 Day 36 实操前空闲时间备好）**：  
> - **Day 36（VLM 多模态 ①）**：用 5 分钟跑一次最小连通性探针，确认当前本地/兼容模型端点是否支持 OpenAI `image_url`（base64）多模态传参；同时准备 **3–5 张合成脱敏画质测试图**（含局部 ROI）；  
> - **Day 38–39（Agent Eval）**：提前执行 `uv add ragas`。

---

## 一、 今日主题与核心目标

- **主题**：LangGraph `Subgraph`（编译子图作为节点与私有状态隔离）、`Send(node, arg)` 动态并行扇出（Map-Reduce）、Supervisor 汇聚模式、Multi-Agent 框架选型对比
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **Compiled Subgraph（子图模块化与私有状态隔离）**：
     - 在 LangGraph 中，一个已经 `.compile()` 的子图本身就是一个标准节点，可以直接通过 `builder.add_node("roi_worker", compiled_subgraph)` 挂进父图。
     - **状态映射规则**：子图与父图拥有各自的 `TypedDict` Schema。同名键（如 `roi_reports`、`trace`）会在子图入/出边界自动传递与归约合并；子图独有的私有键（如 `raw_metrics`、`target_chip`）只在子图内部流转，**绝不泄漏污染父图 `State`**（同时也能避免多个并发 `Send` 子图向父图无 Reducer 的 `LastValue` 字段重复回写触发 `InvalidUpdateError`）。
     - **拓扑透视**：调用 `app.get_graph(xray=True).draw_mermaid()` 可穿透父节点直接展开子图内部拓扑。
  2. **`Send(node, arg)` 动态 Map-Reduce 并行扇出**：
     - 当编译期无法确定要并行几个分支时（例如每张图检测出的异常 ROI 数量 0~N 动态变化），条件边路由函数可以返回一个 `List[Send]`（如 `[Send("roi_worker", {...}), ...]`）。
     - 每个 `Send` 会携带一份独立的局部输入字典，并发启动一个 `"roi_worker"` 子图实例；所有并发分支在超步结算后，通过父图定义好 `operator.add` 归约器的列表字段（如 `roi_reports`）自动汇聚（Reduce），随后统一进入下游 `"reduce"` 节点。
     - **空列表防御边界**：若 `roi_tasks` 为空，绝不能返回空列表 `[]` 导致图悬空，应直接返回字符串 `"reduce"` 路由至汇总节点兜底。
  3. **Multi-Agent 主流框架选型对比（读懂即可，面试高频）**：

     | 维度 | **LangGraph（本路线核心）** | **CrewAI** | **Microsoft Agent Framework (MAF / AutoGen 演进)** |
     |---|---|---|---|
     | **核心抽象** | 显式有向状态机（`StateGraph` + Reducer + Edge） | 角色扮演（Role / Goal / Backstory + Task Crew） | 异步事件驱动消息群聊 / 参与者路由（Actor 模型） |
     | **控制力与确定性** | **极高**：状态流转、循环熔断、分支白名单完全由代码硬约束 | 中低：依赖 Prompt 驱动角色自主委派，路径偶发漂移 | 中高：强在多 Agent 异步会话编排，但复杂状态机需手写约定 |
     | **持久化与 HITL** | 原生 `Checkpointer` + `interrupt()` + 时间旅行回溯 | 偏向单次任务流，复杂断点恢复需额外封装 | 支持异步消息持久化与事件中断 |
     | **适用场景** | **工业级生产系统**（强状态审计、防幻觉护栏、高危 HITL、确定性+LLM 混合流） | 快速搭建内容创作/调研型多角色 Demo 原型 | 企业级分布式多智能体消息协作与科研原型 |

  4. **今日业务架构：多 ROI 并发诊断 Supervisor 工作流**：
     ```mermaid
     flowchart LR
         S((START)) --> P["prepare<br/>工单校验与初始化"]
         P -->|"roi_tasks 非空<br/>[Send('roi_worker', ...)]"| W["roi_worker (Subgraph)<br/>extract_metrics → diagnose"]
         P -->|"roi_tasks 为空"| R["reduce<br/>Supervisor 汇总排序"]
         W -->|"operator.add 汇聚 roi_reports"| R
         R --> E((END))
     ```
- **今日 3 个紧凑关卡（`day35.py`，纯离线零网络阻塞）**：
  - **关卡 1**：`build_roi_subgraph`——构建并编译 2 节点私有状态隔离的 ROI 诊断子图；
  - **关卡 2**：`dispatch_roi_branches`——实现基于 `Send` 的动态扇出分发函数（含空任务列表直达 `"reduce"` 边界）；
  - **关卡 3**：`build_multi_roi_supervisor_graph`——装配 `prepare -> roi_worker(Subgraph) -> reduce` 父图并编译，跑通并发汇聚、`xray` 拓扑与私有状态隔离验收。

---

## 二、 精选参考资源（≤3 条）

1. **LangGraph Subgraphs（子图与状态隔离）**：<https://langchain-ai.github.io/langgraph/concepts/subgraphs/>
2. **LangGraph Map-Reduce & `Send` API**：<https://langchain-ai.github.io/langgraph/concepts/low_level/#send>
3. **LangGraph Multi-Agent Architectures（Supervisor / Network）**：<https://langchain-ai.github.io/langgraph/concepts/multi_agent/>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理解为什么 `Subgraph` 的私有状态键不会进入父图，而共享归约通道（`operator.add`）能把多个并发 `Send` 的结果自动聚齐；
  - 读懂上表 **LangGraph vs CrewAI / MAF** 的工程选型定位。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 `ROISubgraphState` / `MultiROIDiagnosisState` 与预置节点（10min）→ 3 个紧凑关卡手撕（60–75min）→ `uv run` 4 场景验收与复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **读懂即可**：对照理解 LangGraph vs CrewAI / MAF 的适用边界与选型理由；
- [ ] **必做（关卡 1）**：实现 `build_roi_subgraph`，编译 2 节点 ROI 诊断子图并验证私有字段 `raw_metrics` 隔离；
- [ ] **必做（关卡 2）**：实现 `dispatch_roi_branches`，用 `Send` 实现动态数量 ROI 扇出与空列表 `"reduce"` 兜底；
- [ ] **必做（关卡 3）**：实现 `build_multi_roi_supervisor_graph`，将子图直接作为父图节点装配并跑通 3 组端到端并发汇聚测试。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-35-LangGraph4-Subgraph与协作模式/day35.py
```
**判定标准**：
1. **私有状态隔离**：父图最终输出字典中**不存在**子图私有键 `raw_metrics`，但完整汇聚了各分支产出的 `roi_reports` 与 `trace`；
2. **多 ROI 并发 Map-Reduce**：3 个异构 ROI（`Halo` / `DarkNoise` / `Ghost`）并发经过子图计算后全部汇总至 `supervisor_reduce_node`，按严重度/ID 正确排序并生成总结；
3. **空 ROI 边界防呆**：`roi_tasks=[]` 时不崩溃、不触发 `roi_worker`，直接流转至 `reduce` 输出 `0 个异常 ROI`；
4. **`xray=True` 拓扑透视**：父图 `draw_mermaid()` 含 `prepare` / `roi_worker` / `reduce`，开启 `xray=True` 后能看到子图内部 `extract_metrics` 与 `diagnose` 节点；
5. 终端打印：
   `🎉 [PASSED]: Day 35 关卡全通！LangGraph Subgraph 隔离与 Send 动态并发协作闭环完成！`

---

## 六、 阶段里程碑倒计时

- **阶段里程碑**：本阶段（第 6 周，Day 32–39）共 8 个学习日，本课为第 **4 / 8** 天，距离 **Day 39（LangGraph + VLM/算子 MCP + Agent Eval 离线基线）** 还有 **4** 个学习日；本课通关后，**LangGraph 四大核心专题（路由 / 循环 / HITL / Subgraph & `Send`）正式收官**，下个学习日直接切入 **VLM 多模态实战**！
