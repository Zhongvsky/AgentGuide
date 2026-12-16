# Day 28 学习复盘：Batching 与推理原理（Embedding/Rerank 批处理 + KV Cache / PagedAttention / TTFT·TPOT）

> 日期：2026-12-16 周三  
> 阶段：第 4–5 周 · 工程性能、流式交互、可观测与部署（第 5 / 8 天）

## 一、核心架构与实测量化成果

围绕“**双约束长度分桶切批 + 高并发异步动态微批队列 + KV Cache/PagedAttention 显存账本与推理时延指标**”三大底层原理，打通了模型推理层批处理与显存调度量化验证闭环：

1. **Token 预算双约束切批与长度分桶（`split_into_batches_by_token_budget` & `batch_encode_with_bucketing`）**：
   - 同时约束单批条数上限（`max_batch_size`）与单批 Token 总预算（`max_total_tokens`），并对单条超长文本提供独立成批的防死循环兜底；
   - 按 `(原始下标, 文本)` 绑定估算长度排序分桶，批量调用本地 `BAAI/bge-small-zh-v1.5` 后通过 `bucketed_batch.indices` 精确回填原始下标；
   - 实测 16 条混长 ISP 文本：`批次数: 7`，`无序 Padding: 2565` 降至 `分桶后 Padding: 1373`（**Padding 浪费降幅 46.5%**），顺序还原后向量与逐条基准**最小余弦相似度 `1.000000`**。
2. **Cross-Encoder 批重排与异步动态微批聚合（`batch_rerank_pairs` & `AsyncMicroBatchQueue`）**：
   - 本地 `BAAI/bge-reranker-base` 分批打分并降序重排，真值片段（`SA8155 ISP 引导滤波架构规范 4.2.1`）以 **`0.9997`** 得分稳居 Top-1；
   - 基于 `asyncio.Queue` + `asyncio.Future` + `asyncio.create_task` + 剩余时间窗口 `asyncio.wait_for(..., timeout=rem)` 构建服务端动态微批摆渡车，配合哨兵信号 `None` 优雅启停与异常透传隔离；
   - 实测 10 路并发 `submit` 自动聚合成 **3 次**底层批量编码（**平均每批 3.33 条**），返回向量与单条基准完全一致。
3. **KV Cache 显存账本、PagedAttention + Prefix Caching 与 TTFT/TPOT（关卡 3）**：
   - **GQA vs MHA 显存对比**：Llama-3-8B（$L=32, D_{\text{head}}=128, S=8192, B=16$, FP16）下，MHA（32 KV 头）需 **64.00 GB**，GQA（8 KV 头）降至 **16.00 GB**（**节省 75.0%**）；
   - **PagedAttention + Prefix Caching**：8 条共享 2048-token 前缀（128 个完整只读块）的 Agent 请求，传统按 `max_model_len=8192` 静态预分配需 `65536` tokens，Paged+Prefix 仅占 **`3984` tokens（249 物理块，共享 128 块）**，**显存节省 93.9%**；
   - **流式时延与吞吐指标**：基于时间戳序列精确提取 `TTFT: 280.0 ms`、`TPOT: 45.0 ms/tok`、`ITL P95: 97.5 ms`、`总耗时: 550.0 ms`、`吞吐: 12.7 tok/s`。

## 二、实战踩坑与修复记录

1. **`padded_tokens` 槽位误乘全表长度且 `max_token` 封箱未归零**：
   - 初版在切批循环里将 `padded_tokens` 写成 `max_token * len(texts)`（全列表 16 条）且新开批次时未将 `max_token` 归零，导致 Padding 统计虚高至 `18720 -> 13904`（25.7%）；修正为 `len(micro_batch.texts)` 并重置 `max_token = 0` 后，真实统计降幅跃升至 **`46.5%`（`2565 -> 1373`）**。
2. **重复文本字典键覆盖与列表 `.update()` / 全量 `zip` 错位**：
   - 用 `{text: idx}` 字典反查原位在遇到重复 Query 时会丢下标；改用 `(idx, text)` 元组列表排序并用 `bucketed_batch.indices` 二次映射彻底解决重复文本回填问题。
3. **重排漏排序被语料顺序掩盖 + 异步队列生命周期/长度隔离**：
   - `batch_rerank_pairs` 初版未按 `score` 降序排列（仅因测试集首条长文恰好为真值未报错），补齐 `sorted(..., reverse=True)`；
   - `AsyncMicroBatchQueue` 补齐 `self.started` 启停幂等、`submit()` 未启动抛 `RuntimeError`、`batch_calls`/`total_items` 计数以及 `len(batch_vecs) != len(batch_futs)` 异常透传，避免尾部 `Future` 静默挂死。
4. **边界校验笔误与数据类型细节**：
   - `simulate_paged_kv_allocation` 中 `or gen_lens[i]` 漏写 `< 0` 导致正数误触发 `ValueError`；`np.ceil` 改用标准库 `math.ceil` 保持整数物理块数；
   - `compute_llm_latency_metrics` 修正列表直接 `< 0` 的 `TypeError`，改为 `any(t < request_start_s for t in token_timestamps_s)`。

## 三、架构升华与工程思考

- **小批量 CPU 测试下的分桶开销权衡**：在仅 16 条短文的 CPU 本地对照中，单次 `batch_encode_with_bucketing`（含两次切批统计与排序）耗时 `228.3 ms` 略高于逐条单呼 `186.1 ms`（或随系统波动在 `118~136 ms` 附近），这提醒我们在真实生产中需结合批量规模与硬件（GPU 并行阈值）决定是否开启排序，并把对比统计逻辑从在线推理路径剥离。
- **Prefill 抢占与 ITL P95 抖动治理**：均值 `TPOT = 45.0 ms` 下单次 `120 ms` 卡顿直接把 `ITL P95` 拉到 `97.5 ms`，生产推理引擎（如 vLLM）通过 **Chunked Prefill** 将长 Prompt 切块与 Decode 混批调度，避免长请求 Prefill 长时间阻塞在途请求的字间吐字。
