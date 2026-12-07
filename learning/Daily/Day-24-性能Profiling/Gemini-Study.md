# Day 24 学习复盘：性能 Profiling（`cProfile` / `py-spy`）与 Agent 链路耗时拆解

> 日期：2026-12-07 周一  
> 阶段：第 4–5 周 · 工程性能、流式交互、可观测与部署（第 1 / 8 天）

## 一、核心架构与实测量化成果

今天打通了从“凭直觉猜瓶颈”到“确定性剖析 + 阶段归因 + A/B 量化验证”的工程闭环：

1. **确定性剖析封装（`profile_with_cprofile`）**：
   - 使用 `cProfile.Profile().runcall(target_fn)` 采集耗时（内部自带 `try...finally: disable()` 保证异常安全），通过 `pstats.Stats` 生成可读报告，并将 `ps.stats` 显式按 `cumtime`（`v[3]`）降序切片为毫秒级 `FunctionStat`。
2. **三阶段耗时归因（`classify_pipeline_breakdown`）**：
   - 端到端实测基线耗时 `216.20 ms`，拆解为三笔明账：**LLM RTT `160.55 ms`**（主瓶颈 `llm_rtt`）、**Local Parse `41.40 ms`**、**Retrieval `13.29 ms`**。
   - 核心认知：`cProfile` 统计挂钟时间，I/O 等待（`time.sleep`）会显性计入 `cumtime`；而默认模式的 `py-spy` 仅采样 On-CPU 活跃线程，对纯 I/O 等待几乎隐身（线上查低 CPU 慢请求需开 `--idle` 或配合 Trace）。
3. **热点等价优化与 A/B 对照（`parse_isp_log_batch_fast` & `optimize_local_parse_and_compare`）**：
   - 先通过 `parse_isp_log_batch_fast(log_lines) == parse_isp_log_batch(log_lines)` 等价门禁校验；
   - 将双正则编译提到循环外、去除无意义的 `json.dumps`/`json.loads` 往返，并用 `str.split()` 替代 `re.split()`；
   - **实测结果**：本地解析耗时由 **`39.87 ms -> 11.70 ms`（下降 70.6%）**；整条端到端链路总耗时由 **`215.44 ms -> 188.27 ms`（加速比 1.14x）**，直观验证了阿姆达尔定律（局部优化完成后，总延迟上限被 `llm_rtt` 锁死，需要后续缓存/并发/流式手段接力）。

## 二、实战踩坑与修复记录

1. **`pstats.sort_stats` 不改变 `ps.stats` 字典顺序**：`sort_stats("cumtime")` 只排序用于打印的内部键列表，直接遍历 `ps.stats.items()` 既无序也不受 `top_n` 截断；必须手动按 `v[3]` 降序排列并切片 `[:top_n]`。
2. **f-string 漏花括号与拼写**：`ps.stats.item()` 少 `s`，且 `f"{filename}:{lineno}(funcname)"` 漏 `{}` 会导致函数名退化为字面量，直接破坏关卡 2 的子串匹配归因。
3. **`total_ms` 归因口径**：`StageBreakdown.total_ms` 应保留传入的真实端到端耗时，不能简单以三阶段之和覆盖（会抹掉编排调度与未入榜开销）。
4. **`str.split()` 遗漏与等价门禁**：`m.group("body").strip()` 未调用 `.split()` 时按单字符迭代导致 `metrics` 全空，被等价断言第一时间拦截。
5. **微基准 vs 端到端链路失真**：曾一度直接剖析裸 `parse_isp_log_batch` 得出虚高的 `3.07x` 加速比；改为剖析完整 `run_isp_diag_pipeline_baseline`（并调大 `top_n=30` 防快函数落榜截断）后，得到真实端到端 `1.14x` 加速比。
