# Day 21 · ISP 研究助手与 MCP 初探（第 3 周里程碑收官）

> 第 21 / 60 个学习日｜第 3 周 · Agent 开发、Context Engineering 与 MCP  
> **第 3 周收官**：前 6 天我们手撕了 ReAct、Tool Calling、Text-to-SQL、Function Calling、Context Engineering 与运行时熔断。今天作为第 3 周里程碑收官日，我们引入 **MCP（Model Context Protocol）** 标准协议，把本地 ISP 知识检索工具封装为独立可复用的 **MCP Server**，并搭建「ISP 研究助手」通过标准客户端协议完成工具发现与调用闭环！

---

## 一、 承前启后与痛点剖析

在 Day 15–20 中，我们的工具（如 `lookup_isp_param`、SQLite 查询器）都直接硬编码写在 Agent 进程的 `TOOL_REGISTRY` 字典里。随着系统演进到项目一与项目二，这种紧耦合方式会暴露三大痛点：

1. **工具无法跨 Agent 复用**：RAG 团队写了一个 ISP 知识检索工具，诊断 Agent 团队想用，只能复制粘贴代码或各自重写 HTTP 胶水层。
2. **语言与环境边界被锁死**：本地 C++ 算子/Python 图像工具与上层编排框架（甚至未来的 IDE/Claude Desktop/Cursor）无法用统一协议即插即用。
3. **工具发现与 Schema 维护割裂**：每次改工具参数，都要同时改工具函数和上层 Agent 的 `tools` JSON Schema 声明。

**MCP（Model Context Protocol）** 正是为解决“AI 应用与外部工具/数据源之间的 M×N 集成爆炸”而生的开放标准协议（类比“AI 时代的 USB-C 接口”）：
- **MCP Server**：用标准化方式暴露 `Tools`（可执行动作）、`Resources`（只读上下文资源）与 `Prompts`，自动从 Python 类型注解与 Docstring 生成标准 JSON Schema；
- **MCP Client**：通过 `stdio`（本地子进程标准输入输出）或 `SSE / Streamable HTTP`（远程服务）连接任意 MCP Server，动态执行 `list_tools()` 发现工具并 `call_tool()` 触发调用。

---

## 二、 今日主题与核心目标

- **主题**：ISP 研究助手 + 最小可运行 MCP Server（第 3 周里程碑）
- **核心目标**（3 个紧凑关卡，纯编码 ~90 分钟）：
  1. **封装最小可运行 MCP Server**（`isp_mcp_server.py`）：基于 `MCPServer`（`mcp` v2 SDK）暴露本地 ISP 缺陷知识检索工具（`search_isp_knowledge`），支持按关键词与模块标签检索内置 ISP 知识库；
  2. **实现异步 MCP 客户端桥接器**（`list_mcp_tools` & `call_mcp_tool`）：通过 `stdio_client` + `ClientSession` 拉起 MCP Server 子进程，完成协议握手、工具列表发现与结构化工具调用；
  3. **搭建「ISP 研究助手」闭环**（`run_isp_research_assistant`）：将 MCP 动态发现的工具 Schema 转换为通用 Tool Calling 格式，联动离线/本地模型完成“用户提问 → 识别需查知识库 → 跨进程调用 MCP Server → 生成带来源依据的研究结论”全链路。

---

## 三、 精选参考资源（≤3 条）

1. **Model Context Protocol Official Docs (Architecture & Quickstart)**：<https://modelcontextprotocol.io/introduction>
2. **MCP Python SDK (`modelcontextprotocol/python-sdk`)**：<https://github.com/modelcontextprotocol/python-sdk>
3. **Anthropic: Introducing the Model Context Protocol**：<https://www.anthropic.com/news/model-context-protocol>

---

## 四、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理清 MCP 的三层角色：**Host（Agent 应用） ↔ Client（协议会话） ↔ Server（能力提供方）**；
  - 理解为什么本地 MCP Server 常用 `stdio` 传输（`stdin/stdout` 走 JSON-RPC 2.0，因此 Server 内部**绝不能用 `print()` 往 stdout 打调试日志**，否则会污染 JSON-RPC 帧！）。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 环境就绪（10min）→ 3 个紧凑关卡手撕（70min）：
    - 【关卡 1】：实现 `isp_mcp_server.py` 中的 `search_isp_knowledge` MCP 工具；
    - 【关卡 2】：实现 `day21.py` 中的异步 MCP 客户端发现与调用函数（`discover_and_call_mcp_tool`）；
    - 【关卡 3】：实现 `run_isp_research_assistant`，把 MCP 工具接入研究助手主循环；
  - `uv run` 验收与第 3 周里程碑复盘（15min）。

---

## 五、 今日动手清单（Checklist）

- [ ] **必做**：完成 `isp_mcp_server.py` 中的 `search_isp_knowledge` 工具定义，确保输入输出类型注解与 Docstring 清晰（MCP 依赖它们自动生成 `inputSchema`）；
- [ ] **必做**：在 `day21.py` 中使用 `stdio_client` + `ClientSession` 异步连接 `isp_mcp_server.py`，跑通 `initialize()`、`list_tools()` 与 `call_tool()`；
- [ ] **必做**：实现 `run_isp_research_assistant`，将 MCP 工具转换为助手可调用的工具描述并完成端到端 ISP 缺陷研究问答；
- [ ] **进阶（读懂即可）**：对比 Day 16 本地 `TOOL_REGISTRY` 与 Day 21 `MCP Server` 在跨进程隔离、Schema 自动推导与多项目复用上的工程差异。

---

## 六、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-21-ISP研究助手与MCP初探/day21.py
```
**判定标准**：
1. 关卡 1 + 关卡 2 成功通过 `stdio` 协议拉起独立子进程 `isp_mcp_server.py`，动态发现工具 `search_isp_knowledge`（含自动生成的 `inputSchema`），并返回命中的 ISP 知识条目；
2. 关卡 3「ISP 研究助手」针对测试问题（如 `FGF` 模块边缘 Halo 成因与排查参数）完成“发现 MCP 工具 → 跨进程调用 → 汇总研究报告”全闭环，终端打印：
   `🎉 [PASSED]: Day 21 关卡全通！第 3 周里程碑（ISP 研究助手 + MCP Server）圆满收官！`

---

## 七、 阶段里程碑倒计时与前置物料预警

- **第 3 周里程碑**：**今日（Day 21）即第 3 周收官里程碑日！** 完成后将正式迈入第 4–5 周「工程性能、流式交互、可观测与部署（Day 22–29）」。
- **前置物料预警**：Day 22–26 均使用本地环境与现有依赖（`cProfile` / `AsyncOpenAI` / FastAPI SSE）；**请务必在 Day 27 前的周末提前注册 Langfuse Cloud（免费版）账号并获取 `LANGFUSE_PUBLIC_KEY` 与 `LANGFUSE_SECRET_KEY`**，避免占用工作日夜间编码时间。
