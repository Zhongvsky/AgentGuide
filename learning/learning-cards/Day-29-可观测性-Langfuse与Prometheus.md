# Day 29 · 可观测性（Langfuse Cloud 全链路追踪 + Prometheus `/metrics`）

> 第 29 / 62 个学习日（第 4–5 周 · 第 6 / 8 天）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：Day 24–28 我们陆续打通了 Profiling、分层缓存、FastAPI 异步化、SSE 流式输出与批处理调度，但一旦 Agent 上线运行，系统依然是个“黑盒”——哪个节点耗时飙高、一次诊断花了多少 Token 与美元、HTTP 错误率或并发水位是否异常，靠 `print` 根本无从得知。今天我们把系统接入**双维度可观测体系**：**Langfuse（OpenTelemetry Trace 树 + Token 成本账本）**管“单次请求内部发生了什么”，**Prometheus（时序 RED 指标 + 自定义 AI 业务指标）**管“系统整体健康度与吞吐水位”。

---

## 一、 今日主题与核心目标

- **主题**：Langfuse v5 OpenTelemetry Trace/Span 树追踪、Token 与美元成本核算、`prometheus-fastapi-instrumentator` 服务监控与自定义 AI 业务指标暴露
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **为什么 Agent 可观测性必须拆成 Tracing（追踪）与 Metrics（指标）两条腿？**
     - **Tracing（Langfuse / OpenTelemetry）是“显微镜”**：针对**单次请求**记录完整的父子调用树（Root Agent Span → Retriever Span → Tool Span → Generation Span），包含每步输入/输出、模型名称、`input`/`output` Token 数、单次美元成本以及异常堆栈，专门用于定位“**某一条 Bad Case 为什么答错了、卡在哪一步**”。
     - **Metrics（Prometheus `/metrics`）是“心电图”**：以极低开销在内存中聚合**全局时序统计**——标准服务 RED 指标（Rate 请求速率、Errors 错误率、Duration 时延分布）+ 自定义 AI 业务指标（成功/失败次数、累计输入/输出 Token、诊断耗时直方图），专门用于**看板告警与压测验收**。
  2. **Langfuse v5 底层架构心智模型（OTel Native）**：
     - 现代 Langfuse SDK 基于 OpenTelemetry 标准构建：一次诊断以顶层 `agent` Observation 作为根节点，通过上下文管理器把 `user_id`、`session_id`、`tags` 向下透传给子级 `retriever`、`tool` 与 `generation` 节点；
     - 为确保单元测试和离线开发零网络阻塞，Langfuse 客户端支持注入内存 `InMemorySpanExporter` 捕获真实 OTel Span；配置好 Langfuse Cloud Key 后，同一套代码即可无缝将 Trace 推送至云端控制台。
  3. **Prometheus 暴露端点与文本格式防坑**：
     - FastAPI 通过 `Instrumentator` 自动采集 HTTP 状态码与时延分布并暴露 `/metrics`；
     - 在单元测试中反复创建多个 `FastAPI` 实例时，若全部注册到默认的全局 `REGISTRY`，会触发 `Duplicated timeseries in CollectorRegistry` 报错，因此工程上应支持传入独立的 `CollectorRegistry` 实现隔离。
- **今日 3 个紧凑关卡（`day29.py`）**：
  - **关卡 1**：`compute_token_cost` & `traced_isp_diagnosis`——实现按模型定价表的 Token 成本精算，以及基于 Langfuse SDK 构建嵌套 Trace 树（`agent` → `retriever` / `tool` / `generation`）并完整采集用量、成本与异常标记；
  - **关卡 2**：`summarize_otel_trace_spans`——解析真实 OpenTelemetry Span 列表，从底层属性还原 Trace 树结构、用户/会话属性、Token 用量与美元成本账本；
  - **关卡 3**：`create_observable_isp_app` & `parse_prometheus_text_metric`——搭建带自定义 AI 业务指标与 `Instrumentator` `/metrics` 端点的 FastAPI 服务，并编写 Prometheus 文本格式指标解析器完成闭环验收（附带可选 Langfuse Cloud 真实上报探针）。

---

## 二、 精选参考资源（≤3 条）

1. **Langfuse Python SDK & OpenTelemetry Tracing 文档**：<https://langfuse.com/docs/observability/sdk/python/overview>
2. **Prometheus FastAPI Instrumentator 官方仓库**：<https://github.com/trallnag/prometheus-fastapi-instrumentator>
3. **Prometheus Exposition Text Format 规范**：<https://prometheus.io/docs/instrumenting/exposition_formats/>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 确保已注册 **Langfuse Cloud（免费版）** 并把 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`、`LANGFUSE_HOST` 写入 `.env`（未联网或暂未配置时，本地 OTel 内存通道仍可跑通全部主验收）；
  - 区分 Trace（单请求树状明细）与 Metrics（全局计数器/直方图）各自解决的工程问题。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览 Pydantic 契约与隔离测试脚手架（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收与 Langfuse Cloud 云端 Trace 核对（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：实现 `compute_token_cost` 与 `traced_isp_diagnosis`，验证嵌套 Observation 层级、Token/Cost 绑定与异常捕获；
- [ ] **必做（关卡 2）**：实现 `summarize_otel_trace_spans`，从真实 OTel Span 序列中精准提取根/子 Span 数、节点类型序列、Token 与成本汇总；
- [ ] **必做（关卡 3）**：实现 `create_observable_isp_app` 与 `parse_prometheus_text_metric`，验证 `POST /diagnose` 成功/失败后 `GET /metrics` 同时输出 HTTP RED 指标与自定义 AI 指标；
- [ ] **可选（云端联调）**：配置 `.env` 中的 Langfuse Cloud Key 后重跑 `day29.py`，登录云端控制台查看 `isp_diagnosis_agent` 完整瀑布流视图。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-29-可观测性-Langfuse与Prometheus/day29.py
```
**判定标准**：
1. 关卡 1–2 验证真实 Langfuse SDK 产生 `1` 个根 `agent` Span 与 `3` 个子 Span（`retriever` / `tool` / `generation`），准确记录 `user_id`、`session_id`、`tags`、Token 用量与美元成本，且故障注入时能标记错误并安全 flush；
2. 关卡 3 验证 `POST /diagnose`（2 次成功 + 1 次异常）后，`GET /metrics` 返回 `200` 且同时包含标准 `http_requests_total` 与自定义 `isp_diagnosis_requests_total`、`isp_llm_tokens_total`、`isp_diagnosis_duration_seconds_count`；
3. 终端打印：
   `🎉 [PASSED]: Day 29 关卡全通！Langfuse 全链路追踪与 Prometheus 指标可观测闭环完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，本课为第 **6 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **2** 个学习日。
- **⚠️ 前置物料预警（Day 30–31 必用！）**：
  - **Day 30** 将编写多阶段 `Dockerfile` 并本地构建镜像，**Day 31** 将使用轻量化 **Docker Compose**（`FastAPI + Redis` + 卷挂载 `Milvus-Lite`，Standalone Milvus 三件套作为可选扩展）并跑 **Locust** 双口径压测。请提前确认本机 **Docker Desktop** 可正常启动，并预先执行 `uv add structlog locust`，避免占用后续夜间编码时间！
