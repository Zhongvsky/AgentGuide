# Day 22 · 性能 Profiling（`cProfile` / `py-spy` 耗时拆解）

> 第 22 / 60 个学习日｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：第 3 周我们已经打通了 ReAct、Function Calling、Context 裁剪、熔断护栏与 MCP 跨进程工具链。但“功能跑通”只是起点——当用户抱怨接口 P99 高达 3 秒时，盲目优化代码往往南辕北辙。今天我们迈入第 4–5 周工程性能篇，用 **`cProfile` + `pstats` + 阶段耗时埋点**，把一条看似黑盒的 ISP RAG/Agent 链路拆解成 **本地解析 vs 向量检索 vs LLM RTT** 的量化账单，精准定位真瓶颈！

---

## 一、 今日主题与核心目标

- **主题**：性能 Profiling（CPU 热点剖析与全链路耗时拆解）
- **核心目标**（3 个紧凑关卡，纯编码 ~90 分钟）：
  1. **封装 `cProfile` + `pstats` 函数级热点剖析器**（`profile_callable`）：在不修改目标函数源码的前提下，捕获执行期间的函数调用次数、`tottime`（自身耗时）与 `cumtime`（累计耗时），输出结构化 `ProfileReport`；
  2. **实现全链路阶段耗时拆解**（`run_instrumented_rag_pipeline`）：对“ISP 文档本地解析 → 向量/关键词检索 → 大模型生成（LLM RTT）”三阶段进行高精度 `perf_counter` 埋点，量化各阶段毫秒耗时与占比并自动判定瓶颈阶段；
  3. **基于 Profiling 数据的优化与 A/B 量化对照**（`benchmark_optimization`）：对比基线版本与优化版本（如正则预编译 + 检索索引预建/缓存），用真实数据验证总耗时下降倍率与热点转移。

---

## 二、 精选参考资源（≤3 条）

1. **Python Official Docs — `cProfile` & `pstats`**：<https://docs.python.org/3/library/profile.html>
2. **Python `time.perf_counter()` 高精度计时规范**：<https://docs.python.org/3/library/time.html#time.perf_counter>
3. **py-spy: Sampling Profiler for Python Programs（生产级火焰图工具）**：<https://github.com/benfred/py-spy>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 区分 **`tottime`（自身函数体耗时，不含子调用）** 与 **`cumtime`（累计耗时，含所有子函数调用）**：找“谁在消耗 CPU”看 `tottime`，找“哪条调用链拖慢整体”看 `cumtime`；
  - 区分 **CPU-bound（本地解析/正则/分词）** 与 **I/O-bound（LLM RTT 网络等待）**：`cProfile` 能精确抓出 CPU 热点，但在 `time.sleep` / 网络等待上 `tottime` 会反映在底层等待函数上，生产中常配合阶段埋点 + `py-spy` 采样火焰图联合定位。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 环境就绪（10min）→ 3 个紧凑关卡手撕（70min）：
    - 【关卡 1】：实现 `profile_callable`（`cProfile` 采样 + `pstats` 解析排序）；
    - 【关卡 2】：实现 `run_instrumented_rag_pipeline`（三阶段高精度拆解与瓶颈判定）；
    - 【关卡 3】：实现 `benchmark_optimization`（基线 vs 优化版 A/B 量化对照）；
  - `uv run` 验收与简短复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做**：完成 `profile_callable`，正确启停 `cProfile.Profile()` 并通过 `pstats.Stats` 提取按 `cumtime` 降序排列的 Top-N 热点；
- [ ] **必做**：完成 `run_instrumented_rag_pipeline`，精确拆解 `parse_ms`、`retrieve_ms`、`llm_rtt_ms` 并准确识别占比最高的主瓶颈阶段；
- [ ] **必做**：完成 `benchmark_optimization`，对比优化前后耗时并验证加速比（`speedup_ratio > 1.5`）；
- [ ] **进阶（读懂即可）**：理解为何线上高并发 FastAPI 服务不能长期开启 `cProfile`（插桩开销大），而应使用基于采样读进程内存的 `py-spy`（`uv tool run py-spy top --pid <PID>`）生成火焰图。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-22-性能Profiling/day22.py
```
**判定标准**：
1. 关卡 1 输出合法 `ProfileReport`，准确捕获基线链路中的 CPU 热点函数及 `tottime_ms` / `cumtime_ms`；
2. 关卡 2 清晰拆解出 `parse` / `retrieve` / `llm_rtt` 三阶段毫秒耗时与百分比，并正确标记主瓶颈；
3. 关卡 3 验证优化版链路相比基线显著提速（`speedup_ratio > 1.5`），终端打印：
   `🎉 [PASSED]: Day 22 关卡全通！全链路 Profiling 耗时拆解与优化闭环达成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **第 4–5 周里程碑倒计时**：距离第 4–5 周收尾（Day 29：Docker Compose 全栈 + Locust 压测报告）还有 **8 个学习日**（今天是第 4 周第 1 晚）。
- **前置物料预警**：Day 23（明天/下一单元）将使用 **Redis**（本地 Docker 或内存降级模拟均可）；**请务必在 Day 27 前的周末提前注册 Langfuse Cloud（免费版）账号并获取 `LANGFUSE_PUBLIC_KEY` 与 `LANGFUSE_SECRET_KEY`**。
