# Day 28 · Batching 与推理原理（Embedding/Rerank 批处理 + KV Cache / PagedAttention / TTFT·TPOT）

> 第 28 / 64 个学习日（第 4–5 周 · 第 5 / 8 天）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：Day 26 与 Day 27 我们用异步并发和 SSE 流式输出打通了接口层的“吞吐”与“首响体验”，但如果底层 Embedding、Cross-Encoder 重排和大模型推理本身还是逐条串行调用或显存低效碎片化，GPU/CPU 算力就会在空转与无效 Padding 中被白白浪费。今天聚焦 **推理引擎侧的高效批处理（Batching）与显存调度原理**——既手撕真实本地 BGE 模型的动态分桶/微批调度，又用可计算代码彻底吃透 KV Cache、PagedAttention、Prefix Caching 与 TTFT/TPOT 指标。

---

## 一、 今日主题与核心目标

- **主题**：Embedding / Rerank 动态微批与长度分桶（Length Bucketing）、Async 连续微批聚合队列、KV Cache 显存估算、PagedAttention 块分配与 TTFT/TPOT 计算
- **核心概念与 I/O Schema 设计（预习直通车）**：
  1. **为什么不能对变长文本直接开固定 `batch_size=32`？**
     - **Token 预算保护**：32 条 10-token 短 Query 与 32 条 512-token 长 Spec 文档的显存和注意力计算量相差数十倍。生产级批处理必须同时受 **`max_batch_size`（条数上限）** 与 **`max_total_tokens`（Token 预算上限）** 双约束。
     - **Padding 浪费与长度分桶（Length Bucketing）**：同一批次内的所有样本都会被填充（Pad）到**本批次最长序列的长度**。把 1 条 250 字长文档和 15 条 10 字短 Query 混在同一批，相当于强迫 15 条短句一起做 250 长度的矩阵乘法。先按长度排序分桶再按批编码，最后按原始下标还原输出顺序，可在数值等价的前提下大幅砍掉无效 Padding 计算。
  2. **高并发单条请求如何享受 Batch 加速？——动态微批队列（Dynamic Micro-Batching）**
     - 客户端通常每次只发 1 条文本请求，不可能等用户自己凑够 16 条再发。服务端可在后台维护异步微批队列：**凑满 `max_batch_size` 或到达 `max_wait_ms` 超时窗口立即合并发车**，一次前向推理后把结果精确分发回各自的 `Future`。
  3. **LLM 推理三大底层核心指标与显存调度**：
     - **KV Cache 显存账本**：Decoder-Only 自回归生成每步只需为新 Token 计算 K/V 并追加缓存，单条请求（或批量）占用的 KV Cache 显存为：
       $$\text{Bytes} = 2 \times L \times H_{\text{kv}} \times D_{\text{head}} \times S \times B \times \text{dtype\_bytes}$$
       其中 $2$ 代表 Key 和 Value，$L$ 为层数，$H_{\text{kv}}$ 为 KV 头数（GQA 可大幅压缩该项），$D_{\text{head}}$ 为单头维度，$S$ 为序列总长，$B$ 为并发 Batch，$2\text{ bytes}$ 对应 FP16/BF16。
     - **PagedAttention 与 Prefix Caching**：传统连续预分配必须按 `max_model_len` 为每个请求提前占满显存，导致严重内部碎片；PagedAttention 借鉴操作系统虚拟内存分页思想，按固定 `block_size`（如 `16` tokens）按需分配物理块，且对公共前缀（System Prompt / Tools Schema）的**完整前缀块**通过引用计数实现跨请求零拷贝共享。
     - **TTFT vs TPOT vs ITL**：
       - **TTFT（Time To First Token）**：Prefill 阶段耗时，决定用户“何时看到第一个字”；
       - **TPOT（Time Per Output Token）**：Decode 阶段平均每生成 1 个后续 Token 的耗时，决定“吐字有多快”；
       - **ITL（Inter-Token Latency）**：相邻两 Token 之间的间隔分布（关注 P95 是否卡顿）。
- **今日 3 个紧凑关卡（`day28.py`）**：
  - **关卡 1**：`split_into_batches_by_token_budget` & `batch_encode_with_bucketing`——实现双约束微批切分与长度分桶批编码（对接本地 `BAAI/bge-small-zh-v1.5` 实测 Padding 降幅与向量数值等价性）；
  - **关卡 2**：`batch_rerank_pairs` & `AsyncMicroBatchQueue`——实现 Cross-Encoder（`BAAI/bge-reranker-base`）分批重排，以及基于 `asyncio.Queue + Future` 的并发请求动态微批聚合适配器；
  - **关卡 3**：`estimate_kv_cache_bytes`、`simulate_paged_kv_allocation` & `compute_llm_latency_metrics`——量化计算 MHA vs GQA KV Cache 显存、模拟 PagedAttention + Prefix Caching 物理块利用率，并从流式时间戳序列提取 TTFT/TPOT/ITL-P95。

---

## 二、 精选参考资源（≤3 条）

1. **SentenceTransformers Computing Embeddings（Batching 与长度优化）**：<https://www.sbert.net/examples/applications/computing-embeddings/README.html>
2. **vLLM PagedAttention 论文与原理博客**：<https://blog.vllm.ai/2023/06/20/vllm.html>
3. **HuggingFace LLM Inference Performance Engineering（TTFT/TPOT/KV Cache）**：<https://huggingface.co/docs/text-generation-inference/conceptual/streaming>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 推演一遍：为什么长短文本混排时“先排序分桶、算完再按原始下标还原”不会改变任何一条文本的向量值；
  - 用笔算一次 Llama-3-8B（$L=32, H_{\text{kv}}=8, D_{\text{head}}=128$, FP16）在上下文 8192、并发 16 下的 KV Cache 显存占用（GB）。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 浏览模型缓存加载与数据契约（10min）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 运行实测本地 BGE 批处理加速比与显存报告（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：实现 `split_into_batches_by_token_budget` 与 `batch_encode_with_bucketing`，验证混长 ISP 语料下 Padding 浪费显著下降且向量与单条逐个编码完全一致；
- [ ] **必做（关卡 2）**：实现 `batch_rerank_pairs` 与 `AsyncMicroBatchQueue`，验证本地 Cross-Encoder 批处理排序及 10 并发单条请求自动聚合成 $\le 4$ 次批量调用；
- [ ] **必做（关卡 3）**：实现 KV Cache 显存计算、PagedAttention + Prefix Caching 块分配模拟与 TTFT/TPOT/ITL-P95 指标统计；
- [ ] **观察（BGE 真机对照）**：对比本地 `BAAI/bge-small-zh-v1.5` 逐条编码（`batch_size=1` 循环）与分桶批量编码的耗时差异。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-28-Batching与推理原理/day28.py
```
**判定标准**：
1. 关卡 1 验证混长文本分桶后 `padding_reduction_pct > 15.0%`，且还原顺序后的每条向量与逐条基准余弦相似度 `> 0.9999`；
2. 关卡 2 验证 Cross-Encoder 分批重排置顶真值文档，且 10 路并发 `submit` 自动合并为 $\le 4$ 次底层批调用并返回精确结果；
3. 关卡 3 验证 MHA vs GQA KV Cache 计算、PagedAttention 结合 Prefix Caching 显存节省率 `> 50%`，以及 TTFT/TPOT/ITL-P95 精确输出，终端打印：
   `🎉 [PASSED]: Day 28 关卡全通！Batching 批处理与大模型推理底层原理量化验证完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，本课为第 **5 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **3** 个学习日。
- **⚠️ 前置物料强预警（明天必用！）**：
  - **Day 29（下一个学习日）** 将正式接入 **Langfuse Cloud（免费版）** 追踪 Agent 调用链与 Token 成本。请务必在明天开工前完成账号注册，并在 `.env` 或环境变量中准备好 `LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` 与 `LANGFUSE_HOST`（如 `https://cloud.langfuse.com`），避免占用夜间 2 小时编码时间！
