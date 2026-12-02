"""
Day 22: 第 4-5 周启航 - 性能 Profiling（cProfile / 阶段耗时拆解）
===================================================================
本脚本为 Day 22 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成架构设计与代码实现：
1. 关卡 1：实现 profile_callable（基于 cProfile + pstats 的函数级热点剖析）
2. 关卡 2：实现 run_instrumented_rag_pipeline（三阶段耗时埋点拆解与瓶颈识别）
3. 关卡 3：实现 benchmark_optimization（优化前后 A/B 量化对照）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import cProfile
import pstats
import re
import sys
import time
from typing import Any, Callable, Dict, List, Literal, Tuple
from pydantic import BaseModel, Field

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
# 0. 数据契约与模拟 ISP RAG 链路（开箱即用）
# ==========================================


class HotspotStat(BaseModel):
    """单个函数的 cProfile 性能热点指标"""

    func_name: str
    ncalls: int
    tottime_ms: float
    cumtime_ms: float
    pct_of_total: float = Field(ge=0.0, le=100.0)


class ProfileReport(BaseModel):
    """cProfile 剖析报告契约"""

    total_time_ms: float
    top_hotspots: List[HotspotStat] = Field(default_factory=list)


class StageBreakdown(BaseModel):
    """全链路三阶段耗时拆解契约"""

    parse_ms: float
    retrieve_ms: float
    llm_rtt_ms: float
    total_ms: float
    bottleneck_stage: Literal["parse", "retrieve", "llm_rtt"]


class OptimizationComparison(BaseModel):
    """优化前后 A/B 量化对照契约"""

    baseline: StageBreakdown
    optimized: StageBreakdown
    saved_ms: float
    speedup_ratio: float


# 模拟待解析的脱敏 ISP 规程语料（重复扩增以放大解析与检索开销）
RAW_ISP_DOCS = [
    (
        f"[DOC-{i:03d}] module=FGF; defect=Halo; "
        f"detail=引导滤波半径 guide_radius 过大(>6)且 edge_weight 过低(<0.2)会导致强边缘亮环光晕。"
    )
    if i % 3 == 0
    else (
        f"[DOC-{i:03d}] module=TMC; defect=ColorCast; "
        f"detail=高光压缩未补偿色度会导致 highlight_rolloff 区域偏紫偏品红。"
    )
    for i in range(600)
]


def naive_parse_docs(raw_docs: List[str]) -> List[Dict[str, str]]:
    """【基线本地解析】：故意在循环内重复编译正则并做冗余扫描（模拟 CPU 热点）"""
    parsed: List[Dict[str, str]] = []
    for doc in raw_docs:
        for _ in range(15):
            m = re.match(
                r"\[(?P<id>DOC-\d+)\]\s+module=(?P<mod>\w+);\s+defect=(?P<def>\w+);\s+detail=(?P<detail>.+)",
                doc,
            )
        if m:
            parsed.append(m.groupdict())
    return parsed


def naive_retrieve(parsed_docs: List[Dict[str, str]], query: str, top_k: int = 3) -> List[Dict[str, str]]:
    """【基线检索】：每次查询都全量线性扫描并反复小写分词"""
    q_tokens = [tok.lower() for tok in query.split() if tok]
    scored = []
    for item in parsed_docs:
        haystack = f"{item['mod']} {item['def']} {item['detail']}".lower()
        hits = sum(1 for tok in q_tokens if tok in haystack)
        if hits > 0:
            scored.append((hits, item))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [pair[1] for pair in scored[:top_k]]


def simulated_llm_call(query: str, contexts: List[Dict[str, str]], rtt_sec: float = 0.06) -> str:
    """【模拟 LLM 网络 RTT】：模拟大模型 API 远程往返等待"""
    time.sleep(rtt_sec)
    top_id = contexts[0]["id"] if contexts else "NONE"
    return f"基于 {top_id} 排查建议：针对「{query}」，建议优先核查对应模块核心参数。"


# 预编译正则与倒排索引（供关卡 3 优化版使用）
_COMPILED_DOC_PATTERN = re.compile(
    r"\[(?P<id>DOC-\d+)\]\s+module=(?P<mod>\w+);\s+defect=(?P<def>\w+);\s+detail=(?P<detail>.+)"
)


def fast_parse_docs(raw_docs: List[str]) -> List[Dict[str, str]]:
    """【优化版解析】：预编译正则 + 单次扫描"""
    parsed: List[Dict[str, str]] = []
    for doc in raw_docs:
        m = _COMPILED_DOC_PATTERN.match(doc)
        if m:
            parsed.append(m.groupdict())
    return parsed


# ==========================================
# 1. 关卡 1：cProfile + pstats 热点剖析器
# ==========================================


def profile_callable(
    fn: Callable[..., Any],
    *args: Any,
    top_n: int = 8,
    **kwargs: Any,
) -> Tuple[Any, ProfileReport]:
    """
    【关卡 1 契约】：使用 cProfile 对任意可调用对象执行性能剖析，并返回业务结果与热点报告。

    输入契约：
    - fn: 待剖析的目标函数。
    - *args / **kwargs: 透传给 fn 的位置与关键字参数。
    - top_n: 返回的 Top 热点函数数量上限（必须 >= 1）。

    输出契约：
    - 返回二元组 (result, report)：
      1. result: fn(*args, **kwargs) 的原始返回值；
      2. report: ProfileReport，其中：
         - total_time_ms: 剖析总耗时（毫秒，> 0）；
         - top_hotspots: 按 cumtime_ms 降序排列的 HotspotStat 列表（最多 top_n 条），
           每条包含 func_name（如 "filename:lineno(func)"）、ncalls、tottime_ms、cumtime_ms、
           以及 pct_of_total（cumtime_ms 占 total_time_ms 的百分比，保留合理精度且在 [0, 100] 之间）。
    """
    # TODO 1: 使用 cProfile.Profile 与 pstats.Stats 完成函数剖析与热点结构化提取
    raise NotImplementedError(
        "【关卡 1 待实现】：请实现 profile_callable！完成后删除本行。"
    )


# ==========================================
# 2. 关卡 2：全链路三阶段耗时埋点拆解
# ==========================================


def run_instrumented_rag_pipeline(
    query: str,
    raw_docs: List[str],
    parser_fn: Callable[[List[str]], List[Dict[str, str]]],
    retriever_fn: Callable[[List[Dict[str, str]], str], List[Dict[str, str]]],
    llm_fn: Callable[[str, List[Dict[str, str]]], str],
) -> Tuple[str, StageBreakdown]:
    """
    【关卡 2 契约】：执行“本地解析 -> 检索 -> LLM 生成”全链路，并精确拆解三阶段耗时。

    输入契约：
    - query: 用户提问；raw_docs: 原始文档列表；
    - parser_fn / retriever_fn / llm_fn: 三个阶段的可调用函数。

    输出契约：
    - 返回二元组 (answer, breakdown)：
      1. answer: llm_fn 返回的最终回答字符串；
      2. breakdown: StageBreakdown，包含 parse_ms、retrieve_ms、llm_rtt_ms、total_ms（三阶段之和），
         以及 bottleneck_stage（三者中耗时最高的阶段名："parse"、"retrieve" 或 "llm_rtt"）。
    """
    # TODO 2: 使用高精度计时器拆解三阶段耗时并判定主瓶颈
    raise NotImplementedError(
        "【关卡 2 待实现】：请实现 run_instrumented_rag_pipeline！完成后删除本行。"
    )


# ==========================================
# 3. 关卡 3：基于 Profiling 的优化 A/B 量化对照
# ==========================================


def benchmark_optimization(
    query: str,
    raw_docs: List[str],
    llm_rtt_sec: float = 0.02,
) -> OptimizationComparison:
    """
    【关卡 3 契约】：运行基线链路与优化链路（使用 fast_parse_docs 与缓存/高效检索），输出量化对照结果。

    行为契约：
    1. 基线链路（baseline）：使用 naive_parse_docs + naive_retrieve + simulated_llm_call(..., rtt_sec=llm_rtt_sec)；
    2. 优化链路（optimized）：使用 fast_parse_docs（消除冗余正则重编译开销）+ 高效检索 + simulated_llm_call(..., rtt_sec=llm_rtt_sec)；
    3. 计算 saved_ms（baseline.total_ms - optimized.total_ms）与 speedup_ratio（baseline.total_ms / optimized.total_ms）。
    """
    # TODO 3: 实现基线与优化链路 A/B 实测对照并返回 OptimizationComparison
    raise NotImplementedError(
        "【关卡 3 待实现】：请实现 benchmark_optimization！完成后删除本行。"
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


def main() -> None:
    print("=" * 80)
    print("【Day 22 实战】：性能 Profiling（cProfile 热点剖析 + 全链路耗时拆解）")
    print("=" * 80)

    query = "FGF Halo guide_radius"

    # ------------------------------------------
    # 测试 1：cProfile 热点剖析器
    # ------------------------------------------
    print("\n🔍 【测试 1：cProfile + pstats 函数级热点剖析】")
    parsed_res, prof_report = profile_callable(naive_parse_docs, RAW_ISP_DOCS, top_n=5)
    assert len(parsed_res) == len(RAW_ISP_DOCS)
    assert prof_report.total_time_ms > 0
    assert 1 <= len(prof_report.top_hotspots) <= 5
    cum_list = [h.cumtime_ms for h in prof_report.top_hotspots]
    assert cum_list == sorted(cum_list, reverse=True), "top_hotspots 未按 cumtime_ms 降序排列！"
    print(f"✅ 关卡 1 通过：总耗时 {prof_report.total_time_ms:.2f} ms，Top-1 热点 = {prof_report.top_hotspots[0].func_name}")
    for h in prof_report.top_hotspots[:3]:
        print(f"   - {h.func_name} | calls={h.ncalls} | tot={h.tottime_ms:.2f}ms | cum={h.cumtime_ms:.2f}ms ({h.pct_of_total:.1f}%)")

    # ------------------------------------------
    # 测试 2：全链路三阶段耗时拆解
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：全链路三阶段耗时拆解（解析 vs 检索 vs LLM RTT）】")
    answer, breakdown = run_instrumented_rag_pipeline(
        query=query,
        raw_docs=RAW_ISP_DOCS,
        parser_fn=naive_parse_docs,
        retriever_fn=naive_retrieve,
        llm_fn=lambda q, ctx: simulated_llm_call(q, ctx, rtt_sec=0.06),
    )
    assert "DOC-" in answer
    assert breakdown.parse_ms > 0 and breakdown.retrieve_ms > 0 and breakdown.llm_rtt_ms >= 50.0
    assert abs(breakdown.total_ms - (breakdown.parse_ms + breakdown.retrieve_ms + breakdown.llm_rtt_ms)) < 1e-3
    print(
        f"✅ 关卡 2 通过：parse={breakdown.parse_ms:.2f}ms | "
        f"retrieve={breakdown.retrieve_ms:.2f}ms | "
        f"llm_rtt={breakdown.llm_rtt_ms:.2f}ms | "
        f"主瓶颈={breakdown.bottleneck_stage}"
    )

    # ------------------------------------------
    # 测试 3：优化前后 A/B 量化对照
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：优化前后 A/B 量化对照】")
    comp = benchmark_optimization(query=query, raw_docs=RAW_ISP_DOCS, llm_rtt_sec=0.01)
    assert comp.saved_ms > 0, f"优化后耗时未下降！saved_ms={comp.saved_ms}"
    assert comp.speedup_ratio > 1.5, f"加速比不足 1.5x：speedup_ratio={comp.speedup_ratio:.2f}"
    print(
        f"✅ 关卡 3 通过：baseline={comp.baseline.total_ms:.2f}ms -> "
        f"optimized={comp.optimized.total_ms:.2f}ms | "
        f"节省={comp.saved_ms:.2f}ms | 加速比={comp.speedup_ratio:.2f}x"
    )
    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 22 关卡全通！全链路 Profiling 耗时拆解与优化闭环达成！")
    print("=" * 80)


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def profile_callable(
#     fn: Callable[..., Any],
#     *args: Any,
#     top_n: int = 8,
#     **kwargs: Any,
# ) -> Tuple[Any, ProfileReport]:
#     profiler = cProfile.Profile()
#     profiler.enable()
#     try:
#         result = fn(*args, **kwargs)
#     finally:
#         profiler.disable()
#
#     stats = pstats.Stats(profiler)
#     total_sec = max(stats.total_tt, 1e-9)
#     rows = []
#     for (filename, lineno, func_name), (cc, nc, tt, ct, _callers) in stats.stats.items():
#         short_file = filename.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
#         rows.append(
#             HotspotStat(
#                 func_name=f"{short_file}:{lineno}({func_name})",
#                 ncalls=nc,
#                 tottime_ms=round(tt * 1000, 3),
#                 cumtime_ms=round(ct * 1000, 3),
#                 pct_of_total=round(min(100.0, (ct / total_sec) * 100), 2),
#             )
#         )
#     rows.sort(key=lambda r: r.cumtime_ms, reverse=True)
#     return result, ProfileReport(
#         total_time_ms=round(total_sec * 1000, 3),
#         top_hotspots=rows[: max(1, top_n)],
#     )
#
#
# def run_instrumented_rag_pipeline(
#     query: str,
#     raw_docs: List[str],
#     parser_fn: Callable[[List[str]], List[Dict[str, str]]],
#     retriever_fn: Callable[[List[Dict[str, str]], str], List[Dict[str, str]]],
#     llm_fn: Callable[[str, List[Dict[str, str]]], str],
# ) -> Tuple[str, StageBreakdown]:
#     t0 = time.perf_counter()
#     parsed = parser_fn(raw_docs)
#     t1 = time.perf_counter()
#     contexts = retriever_fn(parsed, query)
#     t2 = time.perf_counter()
#     answer = llm_fn(query, contexts)
#     t3 = time.perf_counter()
#
#     parse_ms = (t1 - t0) * 1000
#     retrieve_ms = (t2 - t1) * 1000
#     llm_rtt_ms = (t3 - t2) * 1000
#     total_ms = parse_ms + retrieve_ms + llm_rtt_ms
#     stages = {"parse": parse_ms, "retrieve": retrieve_ms, "llm_rtt": llm_rtt_ms}
#     bottleneck = max(stages, key=stages.get)
#     return answer, StageBreakdown(
#         parse_ms=parse_ms,
#         retrieve_ms=retrieve_ms,
#         llm_rtt_ms=llm_rtt_ms,
#         total_ms=total_ms,
#         bottleneck_stage=bottleneck,
#     )
#
#
# def benchmark_optimization(
#     query: str,
#     raw_docs: List[str],
#     llm_rtt_sec: float = 0.02,
# ) -> OptimizationComparison:
#     _, baseline = run_instrumented_rag_pipeline(
#         query=query,
#         raw_docs=raw_docs,
#         parser_fn=naive_parse_docs,
#         retriever_fn=naive_retrieve,
#         llm_fn=lambda q, ctx: simulated_llm_call(q, ctx, rtt_sec=llm_rtt_sec),
#     )
#     _, optimized = run_instrumented_rag_pipeline(
#         query=query,
#         raw_docs=raw_docs,
#         parser_fn=fast_parse_docs,
#         retriever_fn=naive_retrieve,
#         llm_fn=lambda q, ctx: simulated_llm_call(q, ctx, rtt_sec=llm_rtt_sec),
#     )
#     saved_ms = baseline.total_ms - optimized.total_ms
#     speedup_ratio = baseline.total_ms / max(optimized.total_ms, 1e-6)
#     return OptimizationComparison(
#         baseline=baseline,
#         optimized=optimized,
#         saved_ms=saved_ms,
#         speedup_ratio=speedup_ratio,
#     )
# endregion
