# Day 24 · 性能 Profiling（`cProfile` / `py-spy`）

> 第 24 / 64 个学习日（第 4–5 周启航）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：第 3 周我们把 Agent 的工具底座、MCP 与容错护栏全部搭起来了。但跑通只是第一步——一旦上线，用户就会问：“为什么一次请求要 3 秒？”今天进入第 4–5 周性能优化篇第一站：用 **`cProfile` 与 `py-spy`** 做精确耗时拆解，把黑盒延迟拆成 **LLM RTT vs 检索计算 vs 本地解析** 三笔明账，先定位真瓶颈，再动手优化。

---

## 一、 今日主题与核心目标

- **主题**：Python 确定性剖析（`cProfile`）与采样火焰图（`py-spy`）实战
- **核心概念与 I/O Schema 设计（预习直通车）**：
  - **两种 Profiler 的本质区别**：
    - **`cProfile`（确定性剖析 / Deterministic）**：记录每一次函数调用与返回，数据精确但有一定插桩开销（尤其对高频小函数）；适合本地复现、单元测试与 A/B 对比优化前后指标。
    - **`py-spy`（采样剖析 / Sampling）**：以固定频率（如 100Hz）从进程外部读取调用栈，**无需改代码、极低开销**，适合线上排查死循环、CPU 飙升或异步阻塞，并能直接导出火焰图（SVG）。
  - **两个核心指标**：
    - `tottime`（Self Time）：函数**自身内部**消耗的时间，不含它调用的子函数；
    - `cumtime`（Cumulative Time）：函数**从进入到退出**的总耗时（含子函数）。排查“哪个业务阶段最慢”看 `cumtime`，排查“哪几行热点代码最吃 CPU”看 `tottime`。
  - **今日 3 个紧凑关卡（`day24.py`）**：
    - **关卡 1**：`profile_with_cprofile(target_fn, top_n)`——封装确定性剖析器，采集并按累计耗时排序输出 `FunctionStat` 列表与可读报告；
    - **关卡 2**：`classify_pipeline_breakdown(stats, total_ms)`——将剖析结果归因拆解为 `llm_rtt_ms`、`retrieval_ms`、`local_parse_ms` 三大阶段，输出 `StageBreakdown` 并判定最大瓶颈；
    - **关卡 3**：`optimize_local_parse_and_compare(log_lines, queries)`——针对 Profiling 暴露出的本地解析热点实现等价加速版本（语义必须与基线 100% 一致），并完成优化前后的量化对比（`OptimizationReport`）。

---

## 二、 精选参考资源（≤3 条）

1. **Python `cProfile` & `pstats` 官方文档**：<https://docs.python.org/3/library/profile.html>
2. **py-spy (Sampling Profiler for Python)**：<https://github.com/benfred/py-spy>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 区分 `tottime` 与 `cumtime`，理解为什么不能用 `time.time()` 到处打 `print` 代替 Profiler；
  - 思考在 AI Agent 链路中，**I/O 密集型（LLM RTT）** 与 **CPU 密集型（正则解析/向量打分）** 在 `cProfile` 里各自会呈现出什么特征。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 环境确认（5min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收 + `py-spy` 命令行体验与简短复盘（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：在 `day24.py` 中实现 `profile_with_cprofile`，完成函数级耗时采集与排序；
- [ ] **必做（关卡 2）**：在 `day24.py` 中实现 `classify_pipeline_breakdown`，拆清 `llm_rtt` / `retrieval` / `local_parse` 三阶段耗时占比；
- [ ] **必做（关卡 3）**：在 `day24.py` 中实现本地解析等价优化并输出优化前后 A/B 对比报告（解析耗时下降 ≥ 40%）；
- [ ] **进阶（读懂/命令行体验）**：尝试用 `uv run --with py-spy py-spy record -o profile.svg -- python ...` 观察采样火焰图与 `cProfile` 结果的异同。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-24-性能Profiling/day24.py
```
**判定标准**：
1. 关卡 1 输出按累计耗时降序排列的 Top-N `FunctionStat` 与 `pstats` 文本摘要；
2. 关卡 2 准确拆解出三阶段毫秒耗时并正确识别当前最大瓶颈阶段；
3. 关卡 3 优化版解析结果与基线版 100% 一致，且 `parse_reduction_pct >= 40.0`、`speedup_ratio > 1.0`，终端打印：
   `🎉 [PASSED]: Day 24 关卡全通！cProfile 耗时拆解与热点优化验证完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，今日为第 **1 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **7** 个学习日。
- **前置物料预警**：
  - **明日（Day 25）** 将使用 **Redis** 做高频检索与确定性工具结果缓存，请提前确认本地 Redis 服务或 Docker 容器可正常启动；
  - **Day 29** 将接入 **Langfuse Cloud（免费版）**，请提前注册账号并备好 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`。
