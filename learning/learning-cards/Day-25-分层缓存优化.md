# Day 25 · 分层缓存优化（API Prompt Caching + Redis）

> 第 25 / 64 个学习日（第 4–5 周 · 第 2 / 8 天）｜第 4–5 周 · 工程性能、流式交互、可观测与部署  
> **承前启后**：昨天 Day 24 我们用 `cProfile` 拆出了铁一般的账单——`LLM RTT` 占了全链路 70%~85% 的耗时，局部优化 CPU 解析只能把端到端推到 `1.14x`。今天打响削减 `LLM RTT` 与重复计算的第一枪：**分层缓存**——上层用 **API Prompt Caching** 保住模型 KV Cache 前缀复用，下层用 **Redis（`redis.asyncio`）** 缓存高频 RAG 检索与确定性算子结果，让重复热路径直接从百毫秒降到毫秒级。

---

## 一、 今日主题与核心目标

- **主题**：大模型前缀缓存协议（Prompt Caching）与 `redis.asyncio` 异步业务缓存实战
- **核心概念与 I/O Schema 设计（预习直通车）**：
  - **两层缓存各管一段**：
    1. **API Prompt Caching（模型侧 KV Cache 复用）**：大模型推理最贵的是 Prefill（对超长 System Prompt + 几十个 Tools Schema + 静态知识前缀计算 KV 矩阵）。只要多次请求共享**字节级完全一致的前缀**（且长度达到服务端阈值，如 ≥ 1024 tokens），服务端即可直接复用 KV Cache，大幅降低 TTFT 与输入 Token 账单。
       - **常见破坏前缀命中的两大地雷**：① 在 `system` 消息里塞当前时间戳、Trace ID 等动态字段；② 每次请求动态构造 `tools` 列表却没有固定排序，导致 JSON 字节序漂移。
    2. **Redis 业务层结果缓存（应用侧直接短路）**：对于**高频相同的 RAG 检索**、**确定性图像算子 / 规则查询**（输入完全决定输出，如同一张图 ROI + 同一组配置），根本不需要再进模型或 Milvus 重算一遍——用 `namespace:sha256` 作 Key 存入 Redis 并设置合理 TTL，命中直接毫秒级返回。
  - **今日 3 个紧凑关卡（`day25.py`）**：
    - **关卡 1**：`build_cacheable_messages` & `compute_prefix_cache_metrics`——构造前缀稳定的消息/工具结构（动态变量后置、工具列表规范排序），并用 SHA-256 指纹校验跨请求前缀是否可复用；
    - **关卡 2**：`make_cache_key` & `AsyncRedisCache.get_or_compute`——实现字典键序无关的确定性 Cache Key 生成，以及基于 `redis.asyncio` 的异步读写、TTL 控制与命中计数；
    - **关卡 3**：`run_cached_isp_pipeline_ab`——将异步缓存接入模拟 ISP 检索与确定性工具链路，完成冷/热流量 A/B 压测并输出 `CacheABReport`。

---

## 二、 精选参考资源（≤3 条）

1. **OpenAI Prompt Caching 官方指南**：<https://platform.openai.com/docs/guides/prompt-caching>
2. **redis-py `redis.asyncio` 官方文档**：<https://redis.readthedocs.io/en/stable/examples/asyncio_examples.html>

---

## 三、 时间规划（提前预习 + 实操 ~2 小时，纯编码 ~90 分钟）

- **提前预习（15~25 分钟）**：
  - 理解 KV Cache Prefill 为什么怕“前缀第 10 个字节变了”；
  - 思考为什么字典 `{"a": 1, "b": 2}` 与 `{"b": 2, "a": 1}` 在不做规范序列化时会打穿缓存变成两个不同的 Key，以及 TTL 设太长或太短分别有什么线上风险。
- **集中实操（总 ~2 小时，纯编码+调试 ~90 分钟）**：
  - 环境确认（10min，可先 `docker run -d --name agent-redis -p 6379:6379 redis:7-alpine`，若暂未启动 Docker，脚本也内置了 `fakeredis` 兼容兜底）→ 3 个紧凑关卡手撕（65–80min）→ `uv run` 验收与真实端点探针观察（15min）。

---

## 四、 今日动手清单（Checklist）

- [ ] **必做（关卡 1）**：在 `day25.py` 中实现 `build_cacheable_messages` 与 `compute_prefix_cache_metrics`，通过前缀稳定性与指纹复用校验；
- [ ] **必做（关卡 2）**：在 `day25.py` 中实现 `make_cache_key` 与 `AsyncRedisCache.get_or_compute`，跑通 `redis.asyncio` 缓存读取、未命中回源、TTL 写入与统计；
- [ ] **必做（关卡 3）**：在 `day25.py` 中实现 `run_cached_isp_pipeline_ab`，完成冷/热流量 A/B 对比（命中率 ≥ 60%，加速比 ≥ 3.0x）；
- [ ] **进阶（真机观察）**：观察 `main()` 末尾向本地兼容端点（`127.0.0.1:3425/v1`）连续发送两次长前缀请求的 `usage` 返回，确认兼容协议下 `cached_tokens` 字段行为。

---

## 五、 量化验收标准

在终端执行：
```powershell
uv run python learning/Daily/Day-25-分层缓存优化/day25.py
```
**判定标准**：
1. 关卡 1 验证两轮不同 `request_time` 与不同 `user_query` 的请求生成**完全一致的 `prefix_hash`**，且未污染原始传入列表；
2. 关卡 2 验证相同语义但键序不同的字典生成相同 Cache Key，TTL ≤ 0 抛出 `ValueError`，二次查询命中 `cache_hit=True`；
3. 关卡 3 实测 `hit_rate_pct >= 60.0`、`speedup_ratio >= 3.0`，终端打印：
   `🎉 [PASSED]: Day 25 关卡全通！Prompt Caching 前缀规范与 Redis 分层缓存验证完成！`

---

## 六、 阶段里程碑倒计时与前置物料预警

- **阶段里程碑**：本阶段（第 4–5 周，Day 24–31）共 8 个学习日，明日为第 **2 / 8** 天，距离 **Day 31（Docker Compose 全栈 + Locust 压测报告）** 还有 **6** 个学习日。
- **前置物料预警**：
  - **Day 25（本课）**：建议提前启动本地 Redis（`docker run -d --name agent-redis -p 6379:6379 redis:7-alpine`）以体验真实网络 Redis；若暂未启动，脚本内置 `fakeredis` 自动降级，不影响关卡验收；
  - **Day 29** 将接入 **Langfuse Cloud（免费版）**，请提前注册账号并备好 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`。
