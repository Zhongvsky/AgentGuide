"""
Day 26: FastAPI 异步化（AsyncOpenAI / httpx + 并发工具调度）
================================================================
本脚本为 Day 26 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 dispatch_tools_concurrently（异步并发工具调度与单点超时/异常隔离）
2. 关卡 2：实现 AsyncISPServiceClient（httpx.AsyncClient 并发请求与非阻塞 CPU 算子卸载）
3. 关卡 3：实现 create_async_isp_app 与 benchmark_async_endpoint（FastAPI /diagnose 并发编排与心跳验收）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import json
import os
import sys
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI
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


class ToolCallSpec(BaseModel):
    """待调度工具调用描述"""

    call_id: str
    tool_name: str
    args: Dict[str, Any]


class ToolExecResult(BaseModel):
    """单个工具异步执行的结构化结果"""

    call_id: str
    tool_name: str
    ok: bool
    output: Any = None
    error: Optional[str] = None
    elapsed_ms: float


class DiagnoseRequest(BaseModel):
    """FastAPI /diagnose 异步诊断请求体"""

    image_id: str
    queries: List[str]
    tool_calls: List[ToolCallSpec]
    image_matrix: List[List[float]]


class DiagnoseResponse(BaseModel):
    """FastAPI /diagnose 异步诊断响应体"""

    image_id: str
    rag_results: List[Dict[str, Any]]
    tool_results: List[ToolExecResult]
    cpu_score: float
    summary: str
    elapsed_ms: float


class AsyncBenchmarkReport(BaseModel):
    """串行 vs 异步并发压测与事件循环心跳报告"""

    serial_avg_ms: float
    async_avg_ms: float
    speedup_ratio: float
    heartbeat_ticks: int


AsyncToolFn = Callable[[Dict[str, Any]], Awaitable[Any]]
AsyncSummaryFn = Callable[
    [List[Dict[str, Any]], List[ToolExecResult], float], Awaitable[str]
]


def sync_heavy_halo_kernel(image_matrix: List[List[float]]) -> float:
    """
    模拟同步 CPU 密集型图像算子（开箱即用）。
    注意：内部故意包含阻塞式计算/等待（~90ms），若直接在 async 事件循环中同步调用会冻结整个服务！
    """
    time.sleep(0.09)
    flat = [val for row in image_matrix for val in row]
    if not flat:
        return 0.0
    mean_val = sum(flat) / len(flat)
    peak_val = max(flat)
    return round((peak_val - mean_val) / (peak_val + 1e-6), 4)


def create_mock_rag_http_client() -> httpx.AsyncClient:
    """构造基于 httpx.MockTransport 的离线异步 RAG 服务客户端（开箱即用）"""

    async def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/rag/query" and request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            query = body.get("query", "")
            await asyncio.sleep(0.05)
            if query == "__FORCE_500__":
                return httpx.Response(
                    status_code=500, json={"detail": "mock rag internal error"}
                )
            return httpx.Response(
                status_code=200,
                json={
                    "query": query,
                    "top_doc": f"[ISP Spec] {query} -> 建议核查 edge_weight 与 guide_radius 耦合阈值。",
                    "score": 0.92,
                },
            )
        return httpx.Response(status_code=404, json={"detail": "not found"})

    transport = httpx.MockTransport(_handler)
    return httpx.AsyncClient(transport=transport, base_url="http://mock-rag.local")


def build_mock_async_tools() -> Dict[str, AsyncToolFn]:
    """构造测试用异步图像工具注册表（开箱即用）"""

    async def calc_halo_sdf(args: Dict[str, Any]) -> Dict[str, Any]:
        await asyncio.sleep(0.055)
        return {"halo_p95": 0.84, "roi": args.get("roi", "full")}

    async def calc_noise_envelope(args: Dict[str, Any]) -> Dict[str, Any]:
        await asyncio.sleep(0.055)
        return {"snr_db": 18.2, "iso": args.get("iso", 1600)}

    async def slow_hang_tool(args: Dict[str, Any]) -> Dict[str, Any]:
        await asyncio.sleep(2.5)
        return {"status": "late", "args": args}

    async def broken_tool(args: Dict[str, Any]) -> Dict[str, Any]:
        await asyncio.sleep(0.01)
        raise RuntimeError(f"校准表缺失: {args}")

    return {
        "calc_halo_sdf": calc_halo_sdf,
        "calc_noise_envelope": calc_noise_envelope,
        "slow_hang_tool": slow_hang_tool,
        "broken_tool": broken_tool,
    }


async def mock_llm_summary_fn(
    rag_results: List[Dict[str, Any]],
    tool_results: List[ToolExecResult],
    cpu_score: float,
) -> str:
    """模拟异步大模型最终归纳总结（开箱即用）"""
    await asyncio.sleep(0.015)
    ok_tools = [r.tool_name for r in tool_results if r.ok]
    return f"综合 {len(rag_results)} 条规范、成功算子 {ok_tools} 与 Halo 评分 {cpu_score}，建议适度下调 guide_radius。"


async def probe_async_openai_concurrent() -> None:
    """向本地兼容模型端点并发发送 2 个轻量请求，验证 AsyncOpenAI 异步并发（开箱即用）"""
    cfg = get_llm_config()
    client = AsyncOpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"], timeout=12.0)
    prompts = [
        "用一句话说明 SA8155 FGF Halo 产生原因。",
        "用一句话说明 ORIN TMC 高光偏品红常见诱因。",
    ]
    try:
        t0 = time.perf_counter()

        async def _ask(prompt: str) -> str:
            resp = await client.chat.completions.create(
                model=cfg["model"],
                messages=[{"role": "user", "content": prompt}],
                max_tokens=32,
                temperature=0.0,
            )
            return (resp.choices[0].message.content or "").strip()

        answers = await asyncio.gather(*(_ask(p) for p in prompts))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"   - AsyncOpenAI 并发 2 路总耗时: {elapsed_ms:.1f} ms")
        for idx, ans in enumerate(answers, start=1):
            print(f"   - 响应 #{idx}: {ans[:60]}...")
    except Exception as exc:
        print(
            f"   - [提示] 本地模型端点不可达或请求超时，已跳过 AsyncOpenAI 探针: {exc}"
        )
    finally:
        try:
            await client.close()
        except Exception:
            pass


# ==========================================
# 1. 关卡 1：异步并发工具调度与隔离降级
# ==========================================


async def dispatch_tools_concurrently(
    tool_calls: List[ToolCallSpec],
    tool_registry: Dict[str, AsyncToolFn],
    timeout_sec: float = 2.0,
) -> List[ToolExecResult]:
    """
    【关卡 1 契约】：并发调度一组相互独立的工具调用，并保证单点超时与异常完全隔离。

    输入契约：
    - tool_calls: 待执行的 ToolCallSpec 列表（可为空）。
    - tool_registry: 工具名到异步工具函数的映射字典。
    - timeout_sec: 单个工具调用允许的最大等待秒数（必须为正数，<= 0 时抛出 ValueError）。

    行为与输出契约：
    1. 若 `tool_calls` 为空，直接返回 `[]`；
    2. 所有工具调用必须**并发执行**（总耗时约等于最慢单工具或超时上限，而非串行叠加），
       且返回结果列表顺序必须与输入 `tool_calls` 一一对应；
    3. 单点隔离降级：
       - 若 `tool_name` 不在 `tool_registry` 中，返回 `ok=False`、`output=None`、带明确 `error` 信息的结果；
       - 若某工具执行超出 `timeout_sec` 或抛出任意异常，不得中断同批其他工具，
         该项返回 `ok=False`、`output=None` 与描述性 `error`，正常完成的工具依然返回 `ok=True`；
       - 每条结果需准确记录单次耗时 `elapsed_ms`。
    """
    # TODO 1: 实现并发工具调度与单点超时/异常隔离降级

    async def _run(tool_call: ToolCallSpec, timeout=timeout_sec):
        tool_id = tool_call.call_id
        tool_name = tool_call.tool_name
        tool_args = tool_call.args

        if tool_name not in tool_registry:
            return ToolExecResult(
                call_id=tool_id,
                tool_name=tool_name,
                ok=False,
                output=None,
                error=f"Not found {tool_name} in tool_registry",
                elapsed_ms=0,
            )

        t0 = time.perf_counter()

        try:
            tool_out = await asyncio.wait_for(
                tool_registry[tool_name](tool_args), timeout
            )
            return ToolExecResult(
                call_id=tool_id,
                tool_name=tool_name,
                ok=True,
                output=tool_out,
                error=None,
                elapsed_ms=(time.perf_counter() - t0) * 1000,
            )
        except TimeoutError:
            return ToolExecResult(
                call_id=tool_id,
                tool_name=tool_name,
                ok=False,
                output=None,
                error=f"TimeoutError: the tool_call time is more than {timeout}",
                elapsed_ms=(time.perf_counter() - t0) * 1000,
            )
        except Exception as e:
            return ToolExecResult(
                call_id=tool_id,
                tool_name=tool_name,
                ok=False,
                output=None,
                error=str(e) or type(e).__name__,
                elapsed_ms=(time.perf_counter() - t0) * 1000,
            )

    if timeout_sec <= 0:
        raise ValueError("timeout_sec cannot be negative.")

    if not tool_calls:
        return []

    res_list = await asyncio.gather(
        *[_run(tool_call=tc, timeout=timeout_sec) for tc in tool_calls],
        # return_exceptions=True,
    )

    return res_list


# ==========================================
# 2. 关卡 2：httpx 异步客户端与非阻塞 CPU 算子卸载
# ==========================================


class AsyncISPServiceClient:
    """【关卡 2 契约】：异步 RAG 客户端与非阻塞图像算子调度封装"""

    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self.http_client = http_client

    async def fetch_rag_batch(self, queries: List[str]) -> List[Dict[str, Any]]:
        """
        【关卡 2A 契约】：使用 `self.http_client` 并发向 `/rag/query` 发送批量检索请求。

        行为契约：
        1. 若 `queries` 为空，直接返回 `[]`；
        2. 对每个 `q` 发送 `POST /rag/query`（JSON 请求体 `{"query": q}`），所有查询必须**并发发出**；
        3. 返回列表顺序与输入 `queries` 严格一致：
           - HTTP 2xx 时返回解析后的 JSON 字典；
           - 若某条请求出现非 2xx 状态码或网络/解析异常，不得拖垮整批查询，
             该条降级返回 `{"query": q, "error": "..."}`。
        """

        # TODO 2A: 实现 httpx.AsyncClient 并发批量 RAG 请求与单点降级

        if not queries:
            return []

        resp_list = await asyncio.gather(
            *[self.http_client.post("/rag/query", json={"query": q}) for q in queries],
            return_exceptions=True,
        )

        output_list = []
        for q, resp in zip(queries, resp_list):
            if (not isinstance(resp, BaseException)) and resp.is_success:
                try:
                    output_list.append(resp.json())
                except:
                    output_list.append({"query": q, "error": f"resp.json() failed"})
            else:
                output_list.append(
                    {
                        "query": q,
                        "error": (
                            f"status_code is {resp.status_code}"
                            if not isinstance(resp, BaseException)
                            else (str(resp) or type(resp).__name__)
                        ),
                    }
                )

        return output_list

    async def run_cpu_operator_nonblocking(
        self, image_matrix: List[List[float]]
    ) -> float:
        """
        【关卡 2B 契约】：以不阻塞 asyncio 事件循环的方式执行同步 CPU 算子 `sync_heavy_halo_kernel`。

        行为契约：
        - 调用 `sync_heavy_halo_kernel(image_matrix)` 并返回其浮点结果；
        - 执行期间不得冻结当前 asyncio 事件循环（并发协程及心跳定时器必须可正常调度推进）。
        """
        # TODO 2B: 实现 CPU 密集算子的非阻塞异步卸载
        try:
            score = await asyncio.to_thread(sync_heavy_halo_kernel, image_matrix)
        except:
            score = -1  # means something wrong
        return score


# ==========================================
# 3. 关卡 3：FastAPI 异步编排路由与并发压测对照
# ==========================================


def create_async_isp_app(
    http_client: httpx.AsyncClient,
    tool_registry: Dict[str, AsyncToolFn],
    llm_summary_fn: AsyncSummaryFn,
) -> FastAPI:
    """
    【关卡 3A 契约】：构建全异步非阻塞的 FastAPI 诊断应用，暴露 `POST /diagnose` 接口。

    行为契约：
    - `POST /diagnose` 接收 `DiagnoseRequest`，返回 `DiagnoseResponse`；
    - 在单次请求内，必须**并发执行**以下三个独立分支（而非逐个 `await` 串行）：
      1. 批量 RAG 检索（`queries`）；
      2. 并发工具调用（`tool_calls`）；
      3. 非阻塞 CPU 算子评估（`image_matrix`）；
    - 三路并发结果齐备后，调用 `await llm_summary_fn(rag_results, tool_results, cpu_score)` 生成 `summary`；
    - 计算端到端 `elapsed_ms` 并组装返回 `DiagnoseResponse`。
    """
    # TODO 3A: 构建 FastAPI 应用与并发编排的 POST /diagnose 路由

    app = FastAPI()

    @app.post("/diagnose", response_model=DiagnoseResponse)
    async def _run(req: DiagnoseRequest) -> DiagnoseResponse:
        t0 = time.perf_counter()

        isp_service_client = AsyncISPServiceClient(http_client)

        rag_results, tool_results, cpu_score = await asyncio.gather(
            isp_service_client.fetch_rag_batch(req.queries),
            dispatch_tools_concurrently(req.tool_calls, tool_registry),
            isp_service_client.run_cpu_operator_nonblocking(req.image_matrix),
        )

        summary = await llm_summary_fn(rag_results, tool_results, cpu_score)

        return DiagnoseResponse(
            image_id=req.image_id,
            rag_results=rag_results,
            tool_results=tool_results,
            cpu_score=cpu_score,
            summary=summary,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
        )

    return app


async def benchmark_async_endpoint(
    app: FastAPI,
    sample_req: DiagnoseRequest,
    serial_fn: Callable[[DiagnoseRequest], Awaitable[DiagnoseResponse]],
    concurrency: int = 4,
) -> AsyncBenchmarkReport:
    """
    【关卡 3B 契约】：对比“串行基线 vs FastAPI 异步并发”耗时，并验证事件循环未阻塞。

    行为契约：
    1. 参数校验：若 `concurrency <= 0`，抛出 `ValueError`；
    2. 串行基线：顺序执行 `concurrency` 次 `await serial_fn(sample_req)`，
       计算单次平均耗时 `serial_avg_ms`（总耗时 / `concurrency`）；
    3. 异步并发组：通过 `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")`
       并发发出 `concurrency` 个 `POST /diagnose` 请求；
       - 同时在后台运行一个每 `0.01s` 计数一次的心跳探测协程，统计整个并发请求窗口内触发的心跳次数 `heartbeat_ticks`；
       - 校验所有并发请求均返回 HTTP 200；
       - 计算并发阶段单请求摊销平均耗时 `async_avg_ms`（并发阶段总挂钟耗时 / `concurrency`）
         与 `speedup_ratio`（`serial_avg_ms / async_avg_ms`）。
    """
    # TODO 3B: 实现串行 vs 异步并发基准对照与事件循环心跳检测

    heartbeat_ticks = 0
    cpu_stop = False

    async def _cpu_heartbeat() -> None:
        nonlocal heartbeat_ticks
        while not cpu_stop:
            await asyncio.sleep(0.01)
            heartbeat_ticks += 1

    if concurrency <= 0:
        raise ValueError("concurrency <= 0")

    t0 = time.perf_counter()
    for _ in range(concurrency):
        await serial_fn(sample_req)
    serial_avg_ms = (time.perf_counter() - t0) * 1000 / concurrency

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        hb_task = asyncio.create_task(_cpu_heartbeat())
        try:
            t1 = time.perf_counter()
            resp_list = await asyncio.gather(
                *[
                    client.post("/diagnose", json=sample_req.model_dump())
                    for _ in range(concurrency)
                ]
            )
            for resp in resp_list:
                if not resp.is_success:
                    raise ValueError()
            async_avg_ms = (time.perf_counter() - t1) * 1000 / concurrency
        finally:
            cpu_stop = True
            await hb_task

    return AsyncBenchmarkReport(
        serial_avg_ms=serial_avg_ms,
        async_avg_ms=async_avg_ms,
        speedup_ratio=serial_avg_ms / async_avg_ms,
        heartbeat_ticks=heartbeat_ticks,
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 26 实战】：FastAPI 异步化（AsyncOpenAI / httpx + 并发工具调度）")
    print("=" * 80)

    tool_registry = build_mock_async_tools()
    rag_http_client = create_mock_rag_http_client()

    try:
        # ------------------------------------------
        # 测试 1：关卡 1 并发工具调度与单点隔离
        # ------------------------------------------
        print("\n🔍 【测试 1：关卡 1 异步并发工具调度与隔离降级】")
        t_start = time.perf_counter()
        tool_calls = [
            ToolCallSpec(
                call_id="c1", tool_name="calc_halo_sdf", args={"roi": "portrait"}
            ),
            ToolCallSpec(
                call_id="c2", tool_name="calc_noise_envelope", args={"iso": 3200}
            ),
            ToolCallSpec(call_id="c3", tool_name="slow_hang_tool", args={"x": 1}),
            ToolCallSpec(call_id="c4", tool_name="broken_tool", args={"y": 2}),
            ToolCallSpec(call_id="c5", tool_name="unknown_tool", args={}),
        ]
        results = await dispatch_tools_concurrently(
            tool_calls, tool_registry, timeout_sec=0.18
        )
        batch_ms = (time.perf_counter() - t_start) * 1000.0
        print(f"   - 5 路混合工具并发总耗时: {batch_ms:.1f} ms")
        assert [r.call_id for r in results] == [
            "c1",
            "c2",
            "c3",
            "c4",
            "c5",
        ], "结果顺序错乱！"
        assert results[0].ok is True and results[1].ok is True, "正常工具应成功返回！"
        assert results[2].ok is False and results[2].error, "超时工具应结构化降级！"
        assert results[3].ok is False and results[3].error, "异常工具应结构化降级！"
        assert results[4].ok is False and results[4].error, "未知工具应结构化降级！"
        assert (
            batch_ms < 400.0
        ), f"未实现真正并发或超时未生效，耗时过高: {batch_ms:.1f} ms"
        print("✅ 关卡 1 通过！")

        # ------------------------------------------
        # 测试 2：关卡 2 httpx 并发 RAG 与非阻塞 CPU 算子
        # ------------------------------------------
        print("\n" + "=" * 80)
        print("🔍 【测试 2：关卡 2 httpx 并发 RAG 与非阻塞 CPU 算子卸载】")
        service_client = AsyncISPServiceClient(rag_http_client)

        t_rag = time.perf_counter()
        rag_batch = await service_client.fetch_rag_batch(
            ["SA8155 FGF Halo", "__FORCE_500__", "ORIN TMC ColorCast"]
        )
        rag_ms = (time.perf_counter() - t_rag) * 1000.0
        print(f"   - 3 路 RAG 并发耗时: {rag_ms:.1f} ms")
        assert len(rag_batch) == 3
        assert (
            "top_doc" in rag_batch[0]
            and "error" in rag_batch[1]
            and "top_doc" in rag_batch[2]
        )
        assert rag_ms < 130.0, f"RAG 请求似乎是串行执行: {rag_ms:.1f} ms"

        # 验证 CPU 算子卸载不会阻塞同循环心跳
        cpu_ticks = 0
        cpu_stop = False

        async def _cpu_heartbeat() -> None:
            nonlocal cpu_ticks
            while not cpu_stop:
                await asyncio.sleep(0.01)
                cpu_ticks += 1

        hb_task = asyncio.create_task(_cpu_heartbeat())
        try:
            score = await service_client.run_cpu_operator_nonblocking(
                [[10.0, 20.0], [180.0, 220.0]]
            )
        finally:
            cpu_stop = True
            await hb_task

        print(f"   - CPU 算子评分: {score} | 执行期间事件循环心跳次数: {cpu_ticks}")
        assert (
            score > 0.0 and cpu_ticks >= 3
        ), f"CPU 算子疑似阻塞了 asyncio 事件循环（心跳仅 {cpu_ticks} 次）！"
        print("✅ 关卡 2 通过！")

        # ------------------------------------------
        # 测试 3：关卡 3 FastAPI /diagnose 并发编排与压测
        # ------------------------------------------
        print("\n" + "=" * 80)
        print("🔍 【测试 3：关卡 3 FastAPI 异步编排与串行/并发对照】")
        app = create_async_isp_app(rag_http_client, tool_registry, mock_llm_summary_fn)
        sample_req = DiagnoseRequest(
            image_id="img_night_001",
            queries=["SA8155 FGF Halo", "SA8155 edge_weight"],
            tool_calls=[
                ToolCallSpec(
                    call_id="t1", tool_name="calc_halo_sdf", args={"roi": "face"}
                ),
                ToolCallSpec(
                    call_id="t2", tool_name="calc_noise_envelope", args={"iso": 1600}
                ),
            ],
            image_matrix=[[12.0, 45.0], [190.0, 240.0]],
        )

        async def _serial_baseline(req: DiagnoseRequest) -> DiagnoseResponse:
            t0 = time.perf_counter()
            rag_out: List[Dict[str, Any]] = []
            for q in req.queries:
                resp = await rag_http_client.post("/rag/query", json={"query": q})
                rag_out.append(resp.json())
            tool_out: List[ToolExecResult] = []
            for tc in req.tool_calls:
                ts = time.perf_counter()
                res = await tool_registry[tc.tool_name](tc.args)
                tool_out.append(
                    ToolExecResult(
                        call_id=tc.call_id,
                        tool_name=tc.tool_name,
                        ok=True,
                        output=res,
                        elapsed_ms=(time.perf_counter() - ts) * 1000.0,
                    )
                )
            cpu_val = sync_heavy_halo_kernel(req.image_matrix)
            summary = await mock_llm_summary_fn(rag_out, tool_out, cpu_val)
            return DiagnoseResponse(
                image_id=req.image_id,
                rag_results=rag_out,
                tool_results=tool_out,
                cpu_score=cpu_val,
                summary=summary,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        report = await benchmark_async_endpoint(
            app=app,
            sample_req=sample_req,
            serial_fn=_serial_baseline,
            concurrency=4,
        )
        print(
            f"   - 串行单请求均值: {report.serial_avg_ms:.2f} ms -> "
            f"异步并发摊销均值: {report.async_avg_ms:.2f} ms (加速比 {report.speedup_ratio:.2f}x)"
        )
        print(f"   - 并发压测期间事件循环心跳次数: {report.heartbeat_ticks}")
        assert (
            report.speedup_ratio >= 2.0
        ), f"并发加速比未达标: {report.speedup_ratio:.2f}x"
        assert (
            report.heartbeat_ticks >= 3
        ), f"并发压测期间事件循环被阻塞，心跳次数仅 {report.heartbeat_ticks}！"

        print("\n📡 【附加观察：AsyncOpenAI 并发请求探针】")
        await probe_async_openai_concurrent()

        print("\n" + "=" * 80)
        print("🎉 [PASSED]: Day 26 关卡全通！FastAPI 异步化与非阻塞并发调度验证完成！")
        print("=" * 80)
    finally:
        await rag_http_client.aclose()


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# async def dispatch_tools_concurrently(
#     tool_calls: List[ToolCallSpec],
#     tool_registry: Dict[str, AsyncToolFn],
#     timeout_sec: float = 2.0,
# ) -> List[ToolExecResult]:
#     if timeout_sec <= 0:
#         raise ValueError("timeout_sec must be positive.")
#     if not tool_calls:
#         return []
#
#     async def _run_one(spec: ToolCallSpec) -> ToolExecResult:
#         t0 = time.perf_counter()
#         fn = tool_registry.get(spec.tool_name)
#         if fn is None:
#             return ToolExecResult(
#                 call_id=spec.call_id,
#                 tool_name=spec.tool_name,
#                 ok=False,
#                 output=None,
#                 error=f"Unknown tool: {spec.tool_name}",
#                 elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#             )
#         try:
#             output = await asyncio.wait_for(fn(spec.args), timeout=timeout_sec)
#             return ToolExecResult(
#                 call_id=spec.call_id,
#                 tool_name=spec.tool_name,
#                 ok=True,
#                 output=output,
#                 error=None,
#                 elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#             )
#         except asyncio.TimeoutError:
#             return ToolExecResult(
#                 call_id=spec.call_id,
#                 tool_name=spec.tool_name,
#                 ok=False,
#                 output=None,
#                 error=f"Timeout after {timeout_sec}s",
#                 elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#             )
#         except Exception as exc:
#             return ToolExecResult(
#                 call_id=spec.call_id,
#                 tool_name=spec.tool_name,
#                 ok=False,
#                 output=None,
#                 error=f"{type(exc).__name__}: {exc}",
#                 elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#             )
#
#     return list(await asyncio.gather(*(_run_one(spec) for spec in tool_calls)))
#
#
# class AsyncISPServiceClient:
#     def __init__(self, http_client: httpx.AsyncClient) -> None:
#         self.http_client = http_client
#
#     async def fetch_rag_batch(self, queries: List[str]) -> List[Dict[str, Any]]:
#         if not queries:
#             return []
#
#         async def _fetch_one(query: str) -> Dict[str, Any]:
#             try:
#                 resp = await self.http_client.post("/rag/query", json={"query": query})
#                 resp.raise_for_status()
#                 return resp.json()
#             except Exception as exc:
#                 return {"query": query, "error": f"{type(exc).__name__}: {exc}"}
#
#         return list(await asyncio.gather(*(_fetch_one(q) for q in queries)))
#
#     async def run_cpu_operator_nonblocking(
#         self, image_matrix: List[List[float]]
#     ) -> float:
#         return await asyncio.to_thread(sync_heavy_halo_kernel, image_matrix)
#
#
# def create_async_isp_app(
#     http_client: httpx.AsyncClient,
#     tool_registry: Dict[str, AsyncToolFn],
#     llm_summary_fn: AsyncSummaryFn,
# ) -> FastAPI:
#     app = FastAPI(title="Async ISP Diagnose Service")
#     service_client = AsyncISPServiceClient(http_client)
#
#     @app.post("/diagnose", response_model=DiagnoseResponse)
#     async def diagnose(req: DiagnoseRequest) -> DiagnoseResponse:
#         t0 = time.perf_counter()
#         rag_results, tool_results, cpu_score = await asyncio.gather(
#             service_client.fetch_rag_batch(req.queries),
#             dispatch_tools_concurrently(req.tool_calls, tool_registry),
#             service_client.run_cpu_operator_nonblocking(req.image_matrix),
#         )
#         summary = await llm_summary_fn(rag_results, tool_results, cpu_score)
#         return DiagnoseResponse(
#             image_id=req.image_id,
#             rag_results=rag_results,
#             tool_results=tool_results,
#             cpu_score=cpu_score,
#             summary=summary,
#             elapsed_ms=(time.perf_counter() - t0) * 1000.0,
#         )
#
#     return app
#
#
# async def benchmark_async_endpoint(
#     app: FastAPI,
#     sample_req: DiagnoseRequest,
#     serial_fn: Callable[[DiagnoseRequest], Awaitable[DiagnoseResponse]],
#     concurrency: int = 4,
# ) -> AsyncBenchmarkReport:
#     if concurrency <= 0:
#         raise ValueError("concurrency must be positive.")
#
#     t_serial = time.perf_counter()
#     for _ in range(concurrency):
#         await serial_fn(sample_req)
#     serial_avg_ms = (time.perf_counter() - t_serial) * 1000.0 / concurrency
#
#     ticks = 0
#     stop = False
#
#     async def _heartbeat() -> None:
#         nonlocal ticks
#         while not stop:
#             await asyncio.sleep(0.01)
#             ticks += 1
#
#     transport = httpx.ASGITransport(app=app)
#     payload = sample_req.model_dump()
#     async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
#         hb_task = asyncio.create_task(_heartbeat())
#         t_async = time.perf_counter()
#         try:
#             responses = await asyncio.gather(
#                 *(client.post("/diagnose", json=payload) for _ in range(concurrency))
#             )
#         finally:
#             stop = True
#             await hb_task
#         async_avg_ms = (time.perf_counter() - t_async) * 1000.0 / concurrency
#
#     for resp in responses:
#         assert resp.status_code == 200, f"Unexpected HTTP status: {resp.status_code}"
#
#     safe_async_ms = max(async_avg_ms, 1e-6)
#     return AsyncBenchmarkReport(
#         serial_avg_ms=serial_avg_ms,
#         async_avg_ms=async_avg_ms,
#         speedup_ratio=serial_avg_ms / safe_async_ms,
#         heartbeat_ticks=ticks,
#     )
# endregion
