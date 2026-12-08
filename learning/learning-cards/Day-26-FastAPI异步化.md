# Day 26 · FastAPI 异步化（`AsyncOpenAI` / `httpx` + 并发工具调度）

> 第 26 / 64 个学习日（第 4–5 周 · 第 3 / 8 天）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：Day 25 我们用 Prompt Caching 与 Redis 打掉了重复请求的延迟；但当遇到**全新未命中请求**、需要同时查多路 RAG、跑多个独立图像算子、再调模型总结时，如果继续用同步阻塞 I/O（`requests` / 同步 `OpenAI`）串行排队，单次请求延迟等于所有步骤耗时之和，且一个 CPU 算子就能把整个 FastAPI 事件循环卡死。今天把全链路升级为 **非阻塞异步并发（`httpx.AsyncClient` + `asyncio.gather` + `asyncio.to_thread` + `AsyncOpenAI`）**。

---

## 一、 今日主题与核心目标

- **主题**：FastAPI 异步高并发调度、外部 HTTP/LLM 异步客户端与 CPU 密集型算子事件循环隔离
- **核心概念与 I/O Schema 设计（预习直通车）**：
  - **异步并发的三条工程铁律**：
    1. **I/O 等待必须让出事件循环**：在 `async def` 路由里使用同步 `requests` 或 `time.sleep` 会把整个单线程事件循环锁死，导致其他并发请求全部排队假死。外部 HTTP 与 LLM 调用必须迁移到 `httpx.AsyncClient` 与 `AsyncOpenAI`。
    2. **独立步骤用 `asyncio.gather` 并发 + 单点异常/超时隔离**：当一次诊断需要同时调用 `calc_halo_sdf`、`calc_noise_envelope` 或查询多个 RAG 子库时，总耗时应收敛到 $\max(T_i)$ 而非 $\sum T_i$；同时每个子任务必须包裹超时与异常兜底，不能因为某一个工具超时而拖垮整批结果。
    3. **CPU 密集算子必须卸载到线程池（`asyncio.to_thread`）**：计算摄影图像算子（矩阵遍历、SDF 计算、OpenCV 滤波）不触发网络 `await`，在 `async def` 里直接调用依然会卡死事件循环；必须卸载至工作线程执行，保持主事件循环心跳畅通。
  - **今日 3 个紧凑关卡（`day26.py`）**：
    - **关卡 1**：`dispatch_tools_concurrently`——实现支持单工具超时隔离与异常结构化降级的异步并发工具调度器；
    - **关卡 2**：`AsyncISPServiceClient`——实现基于 `httpx.AsyncClient` 的并发批量 RAG 查询，以及基于线程池卸载的非阻塞 CPU 图像算子封装；
    - **关卡 3**：`create_async_isp_app` & `benchmark_async_endpoint`——搭建并发编排的 FastAPI `POST /diagnose` 路由，并结合事件循环心跳探针完成“串行 vs 异步并发”压测对照。

---

## 二、 精选参考资源（≤3 条）

1. **FastAPI Async / Concurrency 官方指南**：<https://fastapi.tiangolo.com/async/>
2. **HTTPX `AsyncClient` 官方文档**：<https://www.python-httpx.org/async/>
3. **Python `asyncio` 并发与 `to_thread` 官方文档**：<https://docs.python.org/3/library/asyncio-task.html>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 区分 `async def` 路由 vs `def` 路由在 FastAPI 中的调度差异（为什么在 `async def` 里误写同步 `time.sleep` 比直接写普通 `def` 更危险）；
  - 思考为什么 `asyncio.gather` 默认会在首个任务抛异常时向上传播中断，生产环境应该如何做单任务异常/超时隔离。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览契约与内置 `MockTransport` / `ASGITransport` 脚手架（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收与 `AsyncOpenAI` 并发探针观察（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：在 `day26.py` 中实现 `dispatch_tools_concurrently`，验证多工具并发加速、单工具超时隔离（不拖累同批成功工具）及未知/异常工具结构化降级；
- [ ] **必做（关卡 2）**：在 `day26.py` 中实现 `AsyncISPServiceClient.fetch_rag_batch` 与 `run_cpu_operator_nonblocking`，验证多路 HTTP 并发与 CPU 算子不阻塞事件循环；
- [ ] **必做（关卡 3）**：在 `day26.py` 中实现 `create_async_isp_app` 与 `benchmark_async_endpoint`，跑通 `POST /diagnose` 并发编排，实测并发加速比 ≥ `2.0x` 且心跳探针 `heartbeat_ticks >= 3`；
- [ ] **进阶（真机观察）**：观察 `main()` 末尾基于 `AsyncOpenAI` + `asyncio.gather` 向本地兼容端点（`127.0.0.1:3425/v1`）并发发送双请求的总耗时对比。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-26-FastAPI异步化/day26.py
```
**判定标准**：
1. 关卡 1 验证 3 个并发工具（含 1 个慢工具超时）在规定超时内完成并返回对应顺序的 `ToolExecResult`，有效工具正常 `ok=True`，慢工具与异常工具结构化降级 `ok=False`；
2. 关卡 2 验证批量 RAG 并发返回且 HTTP 500 单点异常不崩全批，CPU 算子执行期间异步心跳不中断；
3. 关卡 3 实测 `speedup_ratio >= 2.0`、`heartbeat_ticks >= 3`，终端打印：
   `🎉 [PASSED]: Day 26 关卡全通！FastAPI 异步化与非阻塞并发调度验证完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，本课为第 **3 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **5** 个学习日。
- **前置物料预警**：
  - **Day 29** 将接入 **Langfuse Cloud（免费版）**，请提前注册账号并备好 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`，避免占用工作日夜间编码时间。
