# Day 25 学习复盘：分层缓存优化（API Prompt Caching + Redis）

> 日期：2026-12-08 周二  
> 阶段：第 4–5 周 · 工程性能、流式交互、可观测与部署（第 2 / 8 天）

## 一、核心架构与实测量化成果

承接 Day 24 Profiling 暴露的 `LLM RTT` 主瓶颈，今天构建了“应用侧业务短路 + 模型侧前缀复用”的双层缓存体系：

1. **API Prompt Caching 前缀稳定性（`build_cacheable_messages` & `compute_prefix_cache_metrics`）**：
   - 严格贯彻“静态长文本前置、动态时间戳与提问置后、工具 Schema 按名称确定性排序并 `copy.deepcopy` 隔离”的前缀工程规范；
   - 两轮不同 `request_time` 与不同 `user_query` 请求生成完全一致的静态前缀指纹 `2f753ead4c96b332...`（`is_prefix_reusable=True`，估算静态前缀 `1403` tokens）；
   - **真实本地兼容端点探针实测（`127.0.0.1:3425/v1` → `auto/hy4flash-free`）**：热身之后连续两轮不同提问实测返回 **`cached_tokens=2048` / `2459`** 与 **`cached_tokens=2368` / `2455`**，真机验证高达 **83.3%–96.5%** 的 Prefill KV Cache 复用率。
2. **Redis 异步业务缓存层（`make_cache_key` & `AsyncRedisCache.get_or_compute`）**：
   - 基于规范 JSON（`sort_keys=True`、`separators=(",", ":")`）+ SHA-256 构造嵌套键序无关的 `namespace:sha256` 确定性 Key；
   - 实现标准异步 Cache-Aside 闭环：首查回源 `30.69 ms` → 二查命中 **`0.16 ms`**（回源函数仅执行 1 次），同时守住 `ttl_sec <= 0` 拒绝、空白 `namespace` 拦截、不缓存 `None`（但正常缓存 `0`/`[]`/`False`）、损坏 JSON 安全回源覆盖与精确命中计数四道边界。
3. **冷 / 热流量 A/B 量化对比（`run_cached_isp_pipeline_ab`）**：
   - 12 条 ISP 诊断请求（共 `24` 次缓存查询）：命中 `18` 次，命中率 **`75.0%`**；
   - 单条请求平均耗时由 **`77.61 ms` 降至 `19.55 ms`（加速比 `3.97x`）**。

## 二、实战踩坑与修复记录

1. **复制粘贴与浅拷贝隐患**：`compute_prefix_cache_metrics` 早期将 `messages_a` 误用于 B 组校验造成假阳性；`tools_schema.copy()` 仅浅拷贝外层列表，改为 `copy.deepcopy` 后才彻底隔离内层工具字典。
2. **Redis 值序列化与真值陷阱**：`redis.asyncio` 不允许直接 `set` Python `dict`（报 `DataError`），需 JSON 序列化；同时不能用 `if value:` 代替 `if value is not None:`，否则合法返回值 `0`/`[]`/`False` 会被误拒缓存。
3. **空白串校验与计费时机**：`namespace.strip("")` 传入空串无法剔除空格，应使用无参 `namespace.strip()`；`self.hits += 1` 必须放在 `json.loads` 成功之后，否则损坏 JSON 会同时累加 `hits` 和 `misses`。
4. **协程漏 `await` 与花括号手误**：冷路径漏写 `await` 导致 `RuntimeWarning` 且耗时失真；`payload={{...}}` 双层花括号变成不可哈希 `set` 触发 `TypeError`。
5. **账单分母与增量口径**：`cold_avg_ms`/`warm_avg_ms` 分母为请求条数 `len(workload)`，而 `total_requests` 为总缓存查询次数 `len(workload) * 2`；`cache_hits` 与 `hit_rate_pct` 均需以 `cache.hits - hits0` 增量口径计算，避免混入前置测试命中数。

## 三、架构升华（Mock Interview 沉淀）

1. **高并发防击穿（Singleflight）与防雪崩（Jittered TTL）**：
   - **Singleflight**：进程内维护 `inflight: dict[key, asyncio.Future]`，同一热点 Key 并发未命中时只放行第 1 个协程回源查 Milvus，其余协程 `await` 同一个 Future 共享结果；
   - **Jittered TTL**：在基础 `ttl_sec` 上叠加随机扰动（如 `+0%~20%`），打散同批预热 Key 的集体过期时间。
2. **上下文裁剪与 Prompt Caching 协同（静态前缀隔离 + 双水位压缩）**：
   - 将不可变的 `system` 与排序后的 `tools` 钉死在最前端；对话历史在到达高水位前保持只追加（Append-only）以吃满 KV Cache，触达高水位时一次性压缩回低水位，将少量重建代价均摊至多轮。
