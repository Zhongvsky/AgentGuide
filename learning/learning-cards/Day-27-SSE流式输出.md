# Day 27 · SSE 流式输出（FastAPI `StreamingResponse` + Agent 步骤实时推送）

> 第 27 / 64 个学习日（第 4–5 周 · 第 4 / 8 天）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：Day 26 我们用 `AsyncOpenAI`、`httpx.AsyncClient` 与 `asyncio.gather` 把后端 `/diagnose` 的吞吐和并发效率打上去了，但对前端用户而言，“黑盒转圈圈等 3~5 秒再一口气弹出整篇报告”依然体验极差。今天把交互链路升级为 **SSE（Server-Sent Events）流式推送**——后端边检索、边跑算子、边吐出模型 Token，让客户端在百毫秒内看到首条进度事件（TTFE / TTFT），实现全链路流式实时反馈。

---

## 一、 今日主题与核心目标

- **主题**：SSE 协议帧编解码、异步 Agent 进度事件流生成器与 FastAPI `StreamingResponse` 流式交付
- **核心概念与 I/O Schema 设计（预习直通车）**：
  - **为什么 Agent 首选 SSE 而不是全双工 WebSocket？**
    1. **语义天然契合**：用户发 1 次诊断请求（`POST`），服务端在几十秒内持续单向回推“步骤状态 + 工具进度 + 流式 Token + 最终结论”。SSE 基于标准 HTTP/1.1 或 HTTP/2 长连接，天然复用现有认证、网关、负载均衡和断线重连（`id:` / `Last-Event-ID`），无需维护 WebSocket 状态机与复杂心跳握手。
    2. **防网关缓冲坑点**：FastAPI 配合 Nginx 或反向代理部署时，如果响应头没加 `Cache-Control: no-cache` 和 `X-Accel-Buffering: no`，代理层会把 SSE 数据攒满一个缓冲区（比如 4KB）才统一吐给前端，导致“假流式”。
    3. **SSE 线格式（Wire Format）铁律**：每条事件以 `\n\n`（或 `\r\n\r\n`）结尾；多行文本必须每行都带 `data: ` 前缀；以 `:` 开头的行（如 `: keepalive\n\n`）是注释心跳行，解析端必须忽略；TCP 流是字节分片的，一次 `chunk` 可能包含半条或两条半事件，必须靠缓冲拆帧而非假设 `1 chunk == 1 event`。
  - **今日 3 个紧凑关卡（`day27.py`）**：
    - **关卡 1**：`format_sse_event` & `parse_sse_stream`——实现符合 RFC/WHATWG 规范的 SSE 事件序列化编码器，以及支持任意分块（TCP 粘包/拆包）与心跳注释过滤的增量解码器；
    - **关卡 2**：`stream_agent_diagnosis_events`——构建异步诊断事件生成器，实时产出 `stage_start`、`rag_done`、`tool_done`、`token` 增量块与 `final` 汇总事件，并支持单步异常结构化推送与优雅退出；
    - **关卡 3**：`create_sse_isp_app` & `consume_sse_diagnosis_client`——搭建 `POST /diagnose/stream`（`StreamingResponse` + 生产级 SSE 响应头），并通过本地真实 `uvicorn` 服务 + `httpx` 流式客户端验证**首事件到达时间（TTFE）显著早于整条流结束时间**（规避 `ASGITransport` 内存缓冲假流式陷阱）。

---

## 二、 精选参考资源（≤3 条）

1. **FastAPI `StreamingResponse` 官方文档**：<https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse>
2. **MDN Server-Sent Events（Using server-sent events）**：<https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events>
3. **HTTPX Streaming Responses 官方文档**：<https://www.python-httpx.org/async/#streaming-responses>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 看懂 SSE 帧结构：`event:`、`id:`、`data:`、注释行 `:` 与 `\n\n` 分隔符；
  - 思考为什么流式生成过程中，服务端如果已经把 `200 OK` 和响应头发出去了，中间某步工具突然报错时不能再返回 HTTP `500` 状态码，而必须通过事件流本身发送 `error` 事件。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 Pydantic 事件契约与流式测试脚手架（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收与 `AsyncOpenAI(..., stream=True)` 真机探针观察（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：在 `day27.py` 中实现 `format_sse_event` 与 `parse_sse_stream`，验证单行/多行 `data`、空 `event/id`、`: keepalive` 注释忽略及任意碎字节分片重组的正确性；
- [ ] **必做（关卡 2）**：在 `day27.py` 中实现 `stream_agent_diagnosis_events`，验证阶段事件顺序、Token 增量边到边吐出，以及工具失败时发送结构化 `error` 事件而不静默断流；
- [ ] **必做（关卡 3）**：在 `day27.py` 中实现 `create_sse_isp_app` 与 `consume_sse_diagnosis_client`，验证 `text/event-stream` 响应头、事件有序消费以及 `ttfe_ms < total_ms * 0.5` 真流式判据；
- [ ] **进阶（真机观察）**：观察 `main()` 末尾基于 `AsyncOpenAI` `stream=True` 向本地兼容端点（`127.0.0.1:3425/v1`）发起流式请求的 TTFT 与总耗时差异。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-27-SSE流式输出/day27.py
```
**判定标准**：
1. 关卡 1 验证碎字节分片（如每 7 字节切分）输入 `parse_sse_stream` 后仍能 100% 还原 `event` / `id` / 多行 `data` 并自动跳过心跳注释；
2. 关卡 2 验证正常流依序产出 `stage_start -> rag_done/tool_done -> token... -> final`，故障场景下平稳产出 `error` 事件；
3. 关卡 3 实测响应头包含 `text/event-stream` 与 `no-cache`，且 `ttfe_ms < total_ms * 0.5`（首事件在总耗时一半之前到达），终端打印：
   `🎉 [PASSED]: Day 27 关卡全通！FastAPI SSE 流式输出与 Agent 实时步骤推送验证完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，本课为第 **4 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **4** 个学习日。
- **前置物料预警**：
  - **Day 29**（后天）将接入 **Langfuse Cloud（免费版）**，如尚未注册请尽快在空闲时间完成注册并备好 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`，避免占用届时编码时间。
