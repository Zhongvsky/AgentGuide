"""
Day 25: 分层缓存优化（API Prompt Caching + Redis 异步缓存）
================================================================
本脚本为 Day 25 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 build_cacheable_messages 与 compute_prefix_cache_metrics（前缀缓存稳定构造与校验）
2. 关卡 2：实现 make_cache_key 与 AsyncRedisCache.get_or_compute（redis.asyncio 异步缓存层）
3. 关卡 3：实现 run_cached_isp_pipeline_ab（分层缓存接入与冷/热流量 A/B 量化对比）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import copy  # noqa: F401
import hashlib  # noqa: F401
import json
import os
import sys
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import fakeredis.aioredis
import redis.asyncio as aioredis
from openai import OpenAI
from pydantic import BaseModel

# Windows 控制台 UTF-8 防御
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ==========================================
# 0. 环境配置、Pydantic 契约与模拟脚手架（开箱即用）
# ==========================================


def get_llm_config() -> Dict[str, str]:
    """返回统一的本地/兼容模型端点配置"""
    return {
        "base_url": os.getenv("OPENAI_BASE_URL", "http://127.0.0.1:3425/v1"),
        "api_key": os.getenv("OPENAI_API_KEY", "EMPTY"),
        "model": os.getenv("MODEL_NAME", "auto/hy4flash-free"),
    }


class PrefixCacheCheck(BaseModel):
    """Prompt Prefix Caching 前缀一致性校验结果"""

    prefix_hash_a: str
    prefix_hash_b: str
    is_prefix_reusable: bool
    estimated_prefix_tokens: int


class CacheLookupResult(BaseModel):
    """单次 Redis 缓存查询结果"""

    key: str
    cache_hit: bool
    value: Any
    elapsed_ms: float


class CacheABReport(BaseModel):
    """冷/热流量分层缓存 A/B 对比报告"""

    total_requests: int
    cache_hits: int
    hit_rate_pct: float
    cold_avg_ms: float
    warm_avg_ms: float
    speedup_ratio: float


async def create_redis_client() -> Tuple[Any, str]:
    """
    创建异步 Redis 客户端（开箱即用）。
    优先尝试连接本地 Redis（REDIS_URL 或 127.0.0.1:6379）；
    若未启动本地 Redis 服务，则自动回退到进程内 FakeRedis，确保离线无阻验收。
    """
    redis_url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        await asyncio.wait_for(client.ping(), timeout=1.0)
        return client, f"Real Redis ({redis_url})"
    except Exception:
        try:
            await client.aclose()
        except Exception:
            pass
        fake_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        return fake_client, "FakeRedis (in-memory fallback)"


def build_mock_isp_system_spec() -> str:
    """构造用于测试 Prompt Caching 的长静态 ISP 诊断系统提示词（开箱即用）"""
    base_rules = [
        "你是计算摄影与 ISP 画质缺陷诊断专家，负责依据 Pipeline Spec 与量化算子指标推导调参方案。",
        "核心模块涵盖：FGF（Fast Guided Filter）、TMC（Tone Mapping Curve）、MFNR（Multi-Frame Noise Reduction）、AWB、LTM。",
        "安全规范：严禁编造 XML 中不存在的参数名；所有参数修改建议必须引用定量实测值与模块物理机理。",
        "常见故障：SA8155 FGF edge_weight 过小叠加 guide_radius 过大易引发强边缘 Halo 光晕；",
        "ORIN TMC highlight_rolloff 过高叠加 chroma_ratio 偏低易引发高光区域偏品红（Magenta Cast）；",
        "SA8155 MFNR motion_thresh 过低或膨胀系数过大易导致运动物体出现双轮廓 Ghosting 鬼影。",
    ]
    # 扩充为稳定长前缀（模拟生产环境长 Spec + Few-shot 示例）
    return "\n".join(base_rules * 12)


def build_mock_tools_schema() -> List[Dict[str, Any]]:
    """构造模拟 Tool Schema 列表（故意包含未排序顺序）"""
    return [
        {
            "type": "function",
            "function": {
                "name": "parse_isp_config",
                "description": "解析指定芯片与模块的 ISP XML 参数字典",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "chip": {"type": "string"},
                        "module": {"type": "string"},
                    },
                    "required": ["chip", "module"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "calc_halo_sdf",
                "description": "计算边缘法向环带 SDF Halo 溢出 P95 分位数",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_id": {"type": "string"},
                        "roi": {"type": "string"},
                    },
                    "required": ["image_id", "roi"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "calc_noise_envelope",
                "description": "计算暗部局部方差与信噪比包络",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_id": {"type": "string"},
                        "iso": {"type": "integer"},
                    },
                    "required": ["image_id", "iso"],
                },
            },
        },
    ]


async def mock_rag_retrieve(chip: str, module: str, defect: str) -> Dict[str, Any]:
    """模拟耗时 ~35ms 的 Milvus + Rerank 检索调用"""
    await asyncio.sleep(0.035)
    return {
        "chip": chip,
        "module": module,
        "defect": defect,
        "top_doc": f"[{chip}/{module}] {defect} 根因排查：检查增益上限与边缘权重阈值。",
    }


async def mock_deterministic_isp_tool(
    tool_name: str, args: Dict[str, Any]
) -> Dict[str, Any]:
    """模拟耗时 ~25ms 的确定性图像量化算子调用"""
    await asyncio.sleep(0.025)
    seed_val = sum(ord(ch) for ch in f"{tool_name}:{json.dumps(args, sort_keys=True)}")
    return {
        "tool": tool_name,
        "args": args,
        "score": round((seed_val % 100) / 100.0, 2),
        "status": "ok",
    }


def probe_real_llm_prefix_cache(
    messages_a: List[Dict[str, str]],
    messages_b: List[Dict[str, str]],
    tools: List[Dict[str, Any]],
) -> None:
    """尝试向本地兼容模型端点发两次长前缀请求，观察 usage 中的 cached_tokens 字段（开箱即用）"""
    cfg = get_llm_config()
    try:
        client = OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"], timeout=12.0)
        for idx, msgs in enumerate([messages_a, messages_b], start=1):
            resp = client.chat.completions.create(
                model=cfg["model"],
                messages=msgs,  # type: ignore[arg-type]
                tools=tools,  # type: ignore[arg-type]
                max_tokens=32,
                temperature=0.0,
            )
            usage = resp.usage
            prompt_tok = getattr(usage, "prompt_tokens", None) if usage else None
            details = getattr(usage, "prompt_tokens_details", None) if usage else None
            cached_tok = getattr(details, "cached_tokens", 0) if details else 0
            print(
                f"   - 真实端点请求 #{idx}: prompt_tokens={prompt_tok}, cached_tokens={cached_tok}"
            )
    except Exception as exc:
        print(
            f"   - [提示] 本地模型端点不可达或不支持工具前缀探针，已跳过在线探测: {exc}"
        )


# ==========================================
# 1. 关卡 1：API Prompt Caching 前缀稳定性设计
# ==========================================


def build_cacheable_messages(
    system_spec: str,
    tools_schema: List[Dict[str, Any]],
    user_query: str,
    request_time: str,
) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
    """
    【关卡 1A 契约】：构造对 API Prompt Caching（Prefix Caching）友好的消息列表与工具定义。

    输入契约：
    - system_spec: 静态系统提示词规范（长文本前缀）。
    - tools_schema: 工具 Schema 字典列表（每次调用传入的排列顺序可能不同）。
    - user_query: 当前用户提问文本。
    - request_time: 本次请求的时间戳字符串（动态变化）。

    输出契约：
    - 返回二元组 `(messages, canonical_tools)`：
      1. `messages`: 标准角色消息列表（至少包含 `system` 与 `user` 两条消息）：
         - `system` 消息内容必须只包含静态 `system_spec`，严禁混入动态 `request_time` 或 `user_query`；
         - `request_time` 与 `user_query` 必须放置在最后的 `user` 消息中。
      2. `canonical_tools`: 按工具名称（支持 `function.name` 或顶层 `name`）升序排序后的工具列表，
         且必须与传入的 `tools_schema` 深拷贝隔离（不可原地篡改输入列表）。
    """
    # TODO 1A: 构造稳定前缀消息列表与规范排序的工具 Schema

    messages = []
    messages.append({"role": "system", "content": system_spec})
    messages.append(
        {"role": "user", "content": f"[request_time: {request_time}]\n" + user_query}
    )

    canonical_tools = sorted(
        copy.deepcopy(tools_schema),
        key=lambda tool: (
            str(tool["function"].get("name", ""))
            if isinstance(tool.get("function"), dict)
            else str(tool.get("name", ""))
        ),
    )

    return (messages, canonical_tools)


def compute_prefix_cache_metrics(
    messages_a: List[Dict[str, str]],
    tools_a: List[Dict[str, Any]],
    messages_b: List[Dict[str, str]],
    tools_b: List[Dict[str, Any]],
) -> PrefixCacheCheck:
    """
    【关卡 1B 契约】：校验两次请求的静态前缀（system 消息 + tools 定义）是否具备 KV Cache 复用条件。

    行为契约：
    - 对每组 `(messages, tools)` 仅提取静态前缀部分（即非 `user` 的稳定前置消息，如 `system` 消息，以及完整 `tools`）；
    - 使用规范 JSON 序列化后计算 SHA-256 十六进制指纹 `prefix_hash_a` 与 `prefix_hash_b`；
    - 当 `prefix_hash_a == prefix_hash_b` 时，`is_prefix_reusable` 为 `True`，否则为 `False`；
    - `estimated_prefix_tokens` 为静态前缀文本总字符数按 `max(1, len(text) // 4)` 估算的整数。
    """
    # TODO 1B: 计算两次请求的静态前缀 SHA-256 指纹并输出 PrefixCacheCheck

    message_sys_a = {}
    for msg in messages_a:
        if msg["role"] == "system":
            message_sys_a = msg
            break
    data_a = {"message_sys": message_sys_a, "canonical_tools": tools_a}
    canonical_str_a = json.dumps(
        data_a,
        sort_keys=True,  # 递归对所有层级的字典按 key 升序排列
        ensure_ascii=False,  # 保留中文原样，避免转义差异
        separators=(",", ":"),  # 去掉多余空格，生成最紧凑的唯一串
    )
    prefix_hash_a = hashlib.sha256(canonical_str_a.encode("utf-8")).hexdigest()

    message_sys_b = {}
    for msg in messages_b:
        if msg["role"] == "system":
            message_sys_b = msg
            break
    data_b = {"message_sys": message_sys_b, "canonical_tools": tools_b}
    canonical_str_b = json.dumps(
        data_b,
        sort_keys=True,  # 递归对所有层级的字典按 key 升序排列
        ensure_ascii=False,  # 保留中文原样，避免转义差异
        separators=(",", ":"),  # 去掉多余空格，生成最紧凑的唯一串
    )
    prefix_hash_b = hashlib.sha256(canonical_str_b.encode("utf-8")).hexdigest()

    return PrefixCacheCheck(
        prefix_hash_a=prefix_hash_a,
        prefix_hash_b=prefix_hash_b,
        is_prefix_reusable=(prefix_hash_a == prefix_hash_b),
        estimated_prefix_tokens=max(1, len(canonical_str_a) // 4),
    )


# ==========================================
# 2. 关卡 2：Redis 异步业务缓存层（redis.asyncio）
# ==========================================


def make_cache_key(namespace: str, payload: Dict[str, Any]) -> str:
    """
    【关卡 2A 契约】：生成确定性、与字典键插入顺序无关的 Redis Cache Key。

    契约要求：
    - 返回格式必须为 `"{namespace}:{sha256_hex}"`；
    - 对 `payload` 内部嵌套字典也必须保证键顺序无关性（例如 `{"a": 1, "b": 2}` 与 `{"b": 2, "a": 1}` 生成完全相同的 Key）；
    - `namespace` 为空或空白字符串时应抛出 `ValueError`。
    """
    # TODO 2A: 实现规范化哈希 Cache Key 生成器
    canonical_str = json.dumps(
        payload,
        sort_keys=True,  # 递归对所有层级的字典按 key 升序排列
        ensure_ascii=False,  # 保留中文原样，避免转义差异
        separators=(",", ":"),  # 去掉多余空格，生成最紧凑的唯一串
    )
    sha256_hex = hashlib.sha256(canonical_str.encode("utf-8")).hexdigest()

    if namespace.strip():
        return f"{namespace}:{sha256_hex}"
    else:
        raise ValueError("namespace is None or Null")


class AsyncRedisCache:
    """【关卡 2B 契约】：基于 redis.asyncio 的异步 JSON 结果缓存器"""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.hits = 0
        self.misses = 0

    async def get_or_compute(
        self,
        namespace: str,
        payload: Dict[str, Any],
        ttl_sec: int,
        compute_fn: Callable[[], Awaitable[Any]],
    ) -> CacheLookupResult:
        """
        【关卡 2B 契约】：异步“先查缓存、未命中再回源计算并带 TTL 落库”闭环。

        行为契约：
        1. 参数校验：若 `ttl_sec <= 0`，必须立即抛出 `ValueError`；
        2. 构造确定性 Key 并记录单次操作起止耗时 `elapsed_ms`；
        3. 若 Redis 中存在该 Key：反序列化 JSON 后返回 `CacheLookupResult(cache_hit=True, ...)`，并使 `self.hits += 1`；
        4. 若未命中：异步执行 `await compute_fn()` 获取结果，序列化为 JSON 并带 `ttl_sec` 过期时间写入 Redis，
           使 `self.misses += 1`，返回 `CacheLookupResult(cache_hit=False, ...)`；
        5. 边界要求：不得将 `None` 作为有效计算结果写入缓存；若缓存里存在损坏的不可解析 JSON，应按未命中安全回源覆盖。
        """
        # TODO 2B: 实现 AsyncRedisCache.get_or_compute
        if ttl_sec <= 0:
            raise ValueError("ttl_sec must be positive.")

        t0 = time.perf_counter()
        key = make_cache_key(namespace, payload)

        raw = await self.client.get(key)
        if raw:
            try:
                value = json.loads(raw)
                self.hits += 1
                elapsed_ms = (time.perf_counter() - t0) * 1000
                return CacheLookupResult(
                    key=key, cache_hit=True, value=value, elapsed_ms=elapsed_ms
                )
            except (json.JSONDecodeError, TypeError):
                pass

        value = await compute_fn()
        if value is not None:
            await self.client.set(
                key,
                json.dumps(value, ensure_ascii=False),
                ex=ttl_sec,
            )
        self.misses += 1
        elapsed_ms = (time.perf_counter() - t0) * 1000
        return CacheLookupResult(
            key=key, cache_hit=False, value=value, elapsed_ms=elapsed_ms
        )


# ==========================================
# 3. 关卡 3：冷/热流量分层缓存 A/B 对比
# ==========================================


async def run_cached_isp_pipeline_ab(
    cache: AsyncRedisCache,
    workload: List[Tuple[str, str, str]],
    ttl_sec: int = 120,
) -> CacheABReport:
    """
    【关卡 3 契约】：对同一组 ISP 诊断工作负载（`(chip, module, defect)` 三元组列表）执行冷/热 A/B 对比。

    行为契约：
    1. 冷路径（Cold Baseline，不读/写缓存）：对 `workload` 中每条请求顺序执行
       `mock_rag_retrieve(chip, module, defect)` + `mock_deterministic_isp_tool("calc_halo_sdf", {"chip": chip, "module": module})`，
       记录单条平均耗时 `cold_avg_ms`；
    2. 热路径（Warm Cached，接入 `AsyncRedisCache`）：使用同一组 `workload`（包含高频重复请求），
       分别通过 `cache.get_or_compute` 包裹上述检索（命名空间 `"rag"`）与算子调用（命名空间 `"tool"`），
       记录单条平均耗时 `warm_avg_ms`；
    3. 统计并返回 `CacheABReport`：
       - `total_requests`: 本次工作负载总调用次数（注意每条请求含 2 次缓存查询，即 `len(workload) * 2`）
       - `cache_hits`: 热路径阶段新增的命中总次数
       - `hit_rate_pct`: `cache_hits / total_requests * 100`
       - `speedup_ratio`: `cold_avg_ms / warm_avg_ms`
    """
    # TODO 3: 实现冷/热路径耗时采集与 CacheABReport 统计
    worknum = len(workload)

    t0 = time.perf_counter()
    for chip, module, defect in workload:
        await mock_rag_retrieve(chip, module, defect)
        await mock_deterministic_isp_tool(
            "calc_halo_sdf", {"chip": chip, "module": module}
        )
    cold_avg_ms = (time.perf_counter() - t0) * 1000.0 / worknum

    hits0 = cache.hits
    t1 = time.perf_counter()
    for chip, module, defect in workload:
        await cache.get_or_compute(
            namespace="rag",
            payload={"chip": chip, "module": module, "defect": defect},
            ttl_sec=ttl_sec,
            compute_fn=lambda: mock_rag_retrieve(chip, module, defect),
        )
        await cache.get_or_compute(
            namespace="tool",
            payload={"chip": chip, "module": module, "tool": "calc_halo_sdf"},
            ttl_sec=ttl_sec,
            compute_fn=lambda: mock_deterministic_isp_tool(
                "calc_halo_sdf", {"chip": chip, "module": module}
            ),
        )
    warm_avg_ms = (time.perf_counter() - t1) * 1000.0 / worknum

    total_requests = worknum * 2
    return CacheABReport(
        total_requests=total_requests,
        cache_hits=cache.hits - hits0,
        hit_rate_pct=(cache.hits - hits0) / total_requests * 100,
        cold_avg_ms=cold_avg_ms,
        warm_avg_ms=warm_avg_ms,
        speedup_ratio=cold_avg_ms / warm_avg_ms,
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 25 实战】：分层缓存优化（API Prompt Caching + Redis 异步缓存）")
    print("=" * 80)

    # ------------------------------------------
    # 测试 1：关卡 1 Prompt Prefix Caching 稳定性校验
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 API Prompt Caching 前缀稳定性】")
    system_spec = build_mock_isp_system_spec()
    tools_a = build_mock_tools_schema()
    tools_b = list(reversed(copy.deepcopy(tools_a)))  # 故意打乱工具顺序

    msgs_a, canon_tools_a = build_cacheable_messages(
        system_spec=system_spec,
        tools_schema=tools_a,
        user_query="SA8155 FGF Halo 边沿光晕溢出如何调参？",
        request_time="2026-12-08 20:00:01",
    )
    msgs_b, canon_tools_b = build_cacheable_messages(
        system_spec=system_spec,
        tools_schema=tools_b,
        user_query="ORIN TMC 高光偏品红如何排查？",
        request_time="2026-12-08 20:05:49",
    )

    assert len(msgs_a) >= 2 and msgs_a[0]["role"] == "system", "首条消息必须为 system"
    assert (
        "2026-12-08" not in msgs_a[0]["content"]
    ), "动态时间戳绝不能混入 system 前缀！"
    assert [t["function"]["name"] for t in canon_tools_a] == [
        t["function"]["name"] for t in canon_tools_b
    ], "工具列表未按确定性顺序排序！"

    prefix_check = compute_prefix_cache_metrics(
        msgs_a, canon_tools_a, msgs_b, canon_tools_b
    )
    print(f"   - Prefix Hash A: {prefix_check.prefix_hash_a[:16]}...")
    print(f"   - Prefix Hash B: {prefix_check.prefix_hash_b[:16]}...")
    print(
        f"   - 前缀可复用: {prefix_check.is_prefix_reusable} | "
        f"估算前缀 Token 数: {prefix_check.estimated_prefix_tokens}"
    )
    assert prefix_check.is_prefix_reusable is True, "两次请求静态前缀指纹不一致！"
    print("✅ 关卡 1 通过！")

    # ------------------------------------------
    # 测试 2：关卡 2 AsyncRedisCache 键生成与异步读写
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：关卡 2 Redis 异步缓存层（redis.asyncio）】")
    key1 = make_cache_key("rag", {"chip": "SA8155", "meta": {"b": 2, "a": 1}})
    key2 = make_cache_key("rag", {"meta": {"a": 1, "b": 2}, "chip": "SA8155"})
    assert key1 == key2 and key1.startswith(
        "rag:"
    ), f"Cache Key 规范化异常: {key1} vs {key2}"

    redis_client, backend_label = await create_redis_client()
    print(f"   - Redis 后端连接模式: {backend_label}")
    cache = AsyncRedisCache(redis_client)

    try:
        try:
            await cache.get_or_compute(
                "tool", {"x": 1}, ttl_sec=0, compute_fn=lambda: asyncio.sleep(0)
            )
            raise AssertionError("ttl_sec <= 0 必须抛出 ValueError！")
        except ValueError:
            pass

        call_counter = {"n": 0}

        async def _sample_compute() -> Dict[str, Any]:
            call_counter["n"] += 1
            await asyncio.sleep(0.02)
            return {"halo_p95": 0.82}

        r1 = await cache.get_or_compute(
            "tool", {"chip": "SA8155", "roi": "edge"}, 60, _sample_compute
        )
        r2 = await cache.get_or_compute(
            "tool", {"roi": "edge", "chip": "SA8155"}, 60, _sample_compute
        )
        assert (
            r1.cache_hit is False and r2.cache_hit is True
        ), "二次相同语义请求未命中缓存！"
        assert call_counter["n"] == 1, f"回源计算次数应为 1，实际为 {call_counter['n']}"
        print(
            f"   - 首查 Miss: {r1.elapsed_ms:.2f} ms | 二查 Hit: {r2.elapsed_ms:.2f} ms | "
            f"实际回源次数: {call_counter['n']}"
        )
        print("✅ 关卡 2 通过！")

        # ------------------------------------------
        # 测试 3：关卡 3 冷/热流量分层缓存 A/B 对比
        # ------------------------------------------
        print("\n" + "=" * 80)
        print("🔍 【测试 3：关卡 3 冷/热流量分层缓存 A/B 对比】")
        workload = [
            ("SA8155", "FGF", "Halo"),
            ("ORIN", "TMC", "ColorCast"),
            ("SA8155", "FGF", "Halo"),
            ("SA8155", "FGF", "Halo"),
            ("ORIN", "TMC", "ColorCast"),
            ("SA8155", "MFNR", "Ghosting"),
            ("SA8155", "FGF", "Halo"),
            ("ORIN", "TMC", "ColorCast"),
            ("SA8155", "FGF", "Halo"),
            ("ORIN", "TMC", "ColorCast"),
            ("SA8155", "MFNR", "Ghosting"),
            ("SA8155", "FGF", "Halo"),
        ]
        ab = await run_cached_isp_pipeline_ab(cache, workload, ttl_sec=120)
        print(
            f"   - 总缓存查询: {ab.total_requests} | 命中次数: {ab.cache_hits} | "
            f"命中率: {ab.hit_rate_pct:.1f}%"
        )
        print(
            f"   - Cold 平均耗时: {ab.cold_avg_ms:.2f} ms -> Warm 平均耗时: {ab.warm_avg_ms:.2f} ms "
            f"(加速比 {ab.speedup_ratio:.2f}x)"
        )
        assert ab.hit_rate_pct >= 60.0, f"缓存命中率未达标: {ab.hit_rate_pct:.1f}%"
        assert ab.speedup_ratio >= 3.0, f"缓存加速比未达标: {ab.speedup_ratio:.2f}x"

        print("\n📡 【附加观察：真实本地兼容端点 Prompt Prefix Cache 探针】")
        probe_real_llm_prefix_cache(msgs_a, msgs_b, canon_tools_a)

        print("\n" + "=" * 80)
        print(
            "🎉 [PASSED]: Day 25 关卡全通！Prompt Caching 前缀规范与 Redis 分层缓存验证完成！"
        )
        print("=" * 80)
    finally:
        try:
            await redis_client.aclose()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def _extract_tool_name(tool_def: Dict[str, Any]) -> str:
#     fn_block = tool_def.get("function")
#     if isinstance(fn_block, dict) and "name" in fn_block:
#         return str(fn_block["name"])
#     return str(tool_def.get("name", ""))
#
#
# def build_cacheable_messages(
#     system_spec: str,
#     tools_schema: List[Dict[str, Any]],
#     user_query: str,
#     request_time: str,
# ) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
#     canonical_tools = sorted(
#         copy.deepcopy(tools_schema),
#         key=_extract_tool_name,
#     )
#     messages = [
#         {"role": "system", "content": system_spec},
#         {
#             "role": "user",
#             "content": f"[RequestTime: {request_time}]\n{user_query}",
#         },
#     ]
#     return messages, canonical_tools
#
#
# def compute_prefix_cache_metrics(
#     messages_a: List[Dict[str, str]],
#     tools_a: List[Dict[str, Any]],
#     messages_b: List[Dict[str, str]],
#     tools_b: List[Dict[str, Any]],
# ) -> PrefixCacheCheck:
#     def _hash_prefix(msgs: List[Dict[str, str]], tools: List[Dict[str, Any]]) -> Tuple[str, int]:
#         static_msgs = [m for m in msgs if m.get("role") != "user"]
#         serialized = json.dumps(
#             {"messages": static_msgs, "tools": tools},
#             sort_keys=True,
#             ensure_ascii=False,
#             separators=(",", ":"),
#         )
#         digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
#         return digest, max(1, len(serialized) // 4)
#
#     hash_a, est_tokens = _hash_prefix(messages_a, tools_a)
#     hash_b, _ = _hash_prefix(messages_b, tools_b)
#     return PrefixCacheCheck(
#         prefix_hash_a=hash_a,
#         prefix_hash_b=hash_b,
#         is_prefix_reusable=(hash_a == hash_b),
#         estimated_prefix_tokens=est_tokens,
#     )
#
#
# def make_cache_key(namespace: str, payload: Dict[str, Any]) -> str:
#     ns = namespace.strip()
#     if not ns:
#         raise ValueError("namespace 不能为空")
#     canonical = json.dumps(
#         payload,
#         sort_keys=True,
#         ensure_ascii=False,
#         separators=(",", ":"),
#     )
#     digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
#     return f"{ns}:{digest}"
#
#
# class AsyncRedisCache:
#     def __init__(self, client: Any) -> None:
#         self.client = client
#         self.hits = 0
#         self.misses = 0
#
#     async def get_or_compute(
#         self,
#         namespace: str,
#         payload: Dict[str, Any],
#         ttl_sec: int,
#         compute_fn: Callable[[], Awaitable[Any]],
#     ) -> CacheLookupResult:
#         if ttl_sec <= 0:
#             raise ValueError("ttl_sec 必须大于 0")
#         key = make_cache_key(namespace, payload)
#         t0 = time.perf_counter()
#         cached_raw = await self.client.get(key)
#         if cached_raw is not None:
#             try:
#                 val = json.loads(cached_raw)
#                 self.hits += 1
#                 return CacheLookupResult(
#                     key=key,
#                     cache_hit=True,
#                     value=val,
#                     elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#                 )
#             except json.JSONDecodeError:
#                 pass
#
#         val = await compute_fn()
#         self.misses += 1
#         if val is not None:
#             await self.client.set(
#                 key,
#                 json.dumps(val, ensure_ascii=False),
#                 ex=ttl_sec,
#             )
#         return CacheLookupResult(
#             key=key,
#             cache_hit=False,
#             value=val,
#             elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#         )
#
#
# async def run_cached_isp_pipeline_ab(
#     cache: AsyncRedisCache,
#     workload: List[Tuple[str, str, str]],
#     ttl_sec: int = 120,
# ) -> CacheABReport:
#     t0 = time.perf_counter()
#     for chip, module, defect in workload:
#         await mock_rag_retrieve(chip, module, defect)
#         await mock_deterministic_isp_tool(
#             "calc_halo_sdf", {"chip": chip, "module": module}
#         )
#     cold_avg_ms = ((time.perf_counter() - t0) * 1000.0) / len(workload)
#
#     hits_before = cache.hits
#     t1 = time.perf_counter()
#     for chip, module, defect in workload:
#         await cache.get_or_compute(
#             "rag",
#             {"chip": chip, "module": module, "defect": defect},
#             ttl_sec,
#             lambda c=chip, m=module, d=defect: mock_rag_retrieve(c, m, d),
#         )
#         await cache.get_or_compute(
#             "tool",
#             {"tool": "calc_halo_sdf", "chip": chip, "module": module},
#             ttl_sec,
#             lambda c=chip, m=module: mock_deterministic_isp_tool(
#                 "calc_halo_sdf", {"chip": c, "module": m}
#             ),
#         )
#     warm_avg_ms = ((time.perf_counter() - t1) * 1000.0) / len(workload)
#
#     total_requests = len(workload) * 2
#     cache_hits = cache.hits - hits_before
#     hit_rate_pct = (cache_hits / total_requests) * 100.0 if total_requests else 0.0
#     speedup_ratio = cold_avg_ms / warm_avg_ms if warm_avg_ms > 0 else 1.0
#     return CacheABReport(
#         total_requests=total_requests,
#         cache_hits=cache_hits,
#         hit_rate_pct=hit_rate_pct,
#         cold_avg_ms=cold_avg_ms,
#         warm_avg_ms=warm_avg_ms,
#         speedup_ratio=speedup_ratio,
#     )
# endregion
