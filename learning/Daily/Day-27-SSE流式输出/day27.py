"""
Day 27: SSE 流式输出（FastAPI StreamingResponse + Agent 步骤实时推送）
=======================================================================
本脚本为 Day 27 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成代码实现：
1. 关卡 1：实现 format_sse_event 与 parse_sse_stream（SSE 帧编码与 TCP 分片增量解码）
2. 关卡 2：实现 stream_agent_diagnosis_events（异步诊断步骤与 Token 增量事件生成器）
3. 关卡 3：实现 create_sse_isp_app 与 consume_sse_diagnosis_client（StreamingResponse 路由与真流式 TTFE 验收）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import json
import os
import socket
import sys
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, AsyncIterator, Callable, Dict, List, Optional

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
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
# 0. 环境配置、Pydantic 契约与流式模拟脚手架（开箱即用）
# ==========================================


def get_llm_config() -> Dict[str, str]:
    """返回统一的本地/兼容模型端点配置"""
    return {
        "base_url": os.getenv("OPENAI_BASE_URL", "http://127.0.0.1:3425/v1"),
        "api_key": os.getenv("OPENAI_API_KEY", "EMPTY"),
        "model": os.getenv("MODEL_NAME", "auto/hy4flash-free"),
    }


class SSEEvent(BaseModel):
    """标准 SSE 事件帧结构"""

    event: Optional[str] = None
    data: str
    id: Optional[str] = None


class StreamDiagnoseRequest(BaseModel):
    """FastAPI POST /diagnose/stream 请求体"""

    image_id: str
    query: str
    tool_name: str = "calc_halo_sdf"
    inject_tool_error: bool = False


class StreamClientMetrics(BaseModel):
    """客户端消费 SSE 流后的时序与事件观测指标"""

    status_code: int
    content_type: str
    cache_control: str
    ttfe_ms: float
    total_ms: float
    events: List[SSEEvent]
    assembled_tokens: str


AsyncRagStepFn = Callable[[str], AsyncIterator[Dict[str, Any]]] | Callable[[str], Any]
AsyncToolStepFn = Callable[[str, bool], Any]
AsyncTokenStreamFn = Callable[[Dict[str, Any], Dict[str, Any]], AsyncIterator[str]]


async def mock_rag_step(query: str) -> Dict[str, Any]:
    """模拟异步 RAG 知识检索步骤（~60ms）"""
    await asyncio.sleep(0.06)
    return {
        "query": query,
        "top_doc": f"[ISP Spec] {query} -> 建议检查 edge_weight 与 guide_radius 耦合阈值。",
        "score": 0.93,
    }


async def mock_tool_step(tool_name: str, inject_error: bool = False) -> Dict[str, Any]:
    """模拟异步图像算子步骤（~70ms，可注入故障）"""
    await asyncio.sleep(0.07)
    if inject_error:
        raise RuntimeError(f"算子 {tool_name} 缺少标定表参数")
    return {"tool": tool_name, "halo_p95": 0.86, "status": "ok"}


async def mock_token_stream(
    rag_res: Dict[str, Any], tool_res: Dict[str, Any]
) -> AsyncIterator[str]:
    """模拟异步大模型逐段吐出 Token（每块 ~30ms）"""
    chunks = [
        "【诊断】",
        f"结合规范命中(score={rag_res.get('score', 0)})",
        f"与算子结果(p95={tool_res.get('halo_p95', 'N/A')})，",
        "建议下调 guide_radius 并复测。",
    ]
    for ch in chunks:
        await asyncio.sleep(0.03)
        yield ch


async def chunk_text_randomly(
    frames: List[str], chunk_size: int = 7
) -> AsyncIterator[bytes]:
    """将完整 SSE 文本拼接后按固定碎字节切片输出，模拟真实网络 TCP 分片/粘包"""
    raw = "".join(frames).encode("utf-8")
    for idx in range(0, len(raw), chunk_size):
        await asyncio.sleep(0.002)
        yield raw[idx : idx + chunk_size]


@asynccontextmanager
async def run_ephemeral_sse_server(app: FastAPI) -> AsyncIterator[str]:
    """
    在本地随机空闲端口拉起真实 uvicorn ASGI 服务并完成连接预热（开箱即用）。
    说明：httpx.ASGITransport 会把流式响应攒满内存后再返回，无法测出真实 TTFE；
    必须通过真实 TCP + uvicorn 才能观测到边算边推的首事件到达时间。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    task = asyncio.create_task(server.serve())
    base_url = f"http://127.0.0.1:{port}"
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        # 预热首轮 socket 与 FastAPI 路由表，避免冷启动干扰 TTFE 观测
        async with httpx.AsyncClient(base_url=base_url) as warmup_client:
            await warmup_client.get("/__warmup__")
        yield base_url
    finally:
        server.should_exit = True
        await task


async def probe_async_openai_stream() -> None:
    """向本地兼容模型端点发起真实 stream=True 请求，对比 TTFT 与总耗时（开箱即用）"""
    cfg = get_llm_config()
    client = AsyncOpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"], timeout=12.0)
    try:
        t0 = time.perf_counter()
        ttft_ms: Optional[float] = None
        parts: List[str] = []

        stream = await client.chat.completions.create(
            model=cfg["model"],
            messages=[
                {"role": "user", "content": "用两句话概括 ISP 边缘 Halo 的常见成因。"}
            ],
            max_tokens=512,
            temperature=0.0,
            stream=True,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                parts.append(delta)

        total_ms = (time.perf_counter() - t0) * 1000.0
        text = "".join(parts).strip()
        print(
            f"   - 真实端点 TTFT: {ttft_ms:.1f} ms | 总耗时: {total_ms:.1f} ms"
            if ttft_ms is not None
            else f"   - 真实端点总耗时: {total_ms:.1f} ms (未收到文本 delta)"
        )
        if text:
            print(f"   - 流式内容预览: {text[:70]}...")
    except Exception as exc:
        print(f"   - [提示] 本地模型端点不可达或请求超时，已跳过真实流式探针: {exc}")
    finally:
        try:
            await client.close()
        except Exception:
            pass


# ==========================================
# 1. 关卡 1：SSE 帧编码与 TCP 分片增量解码
# ==========================================


def format_sse_event(
    data: Any,
    event: Optional[str] = None,
    event_id: Optional[str] = None,
) -> str:
    """
    【关卡 1A 契约】：将结构化载荷编码为符合 SSE 协议的字符串帧。

    输入契约：
    - data: 待发送的数据载荷（str 直接发送；dict/list/BaseModel 等序列化为紧凑 JSON；None 视为空串 ""）。
    - event: 可选事件名（若提供且非空，输出 `event: <name>` 行；不得包含换行符，否则抛出 ValueError）。
    - event_id: 可选事件 ID（若提供且非空，输出 `id: <id>` 行；不得包含换行符，否则抛出 ValueError）。

    输出契约：
    1. 若 `data` 文本包含多行（如 `"a\\nb"`），必须拆分为多条 `data: <line>` 行；
       若 `data` 为空串 `""`，至少输出一行 `data: `；
    2. 字段顺序建议：`id`（如有） -> `event`（如有） -> `data` 行（一行或多行）；
    3. 每帧必须以双换行 `\\n\\n` 严格结尾。
    """
    # TODO 1A: 实现标准 SSE 事件帧格式化

    sse_event = ""

    if (event and "\n" in event) or (event_id and "\n" in event_id):
        raise ValueError

    if event_id:
        sse_event += f"id: {event_id}\n"
    if event:
        sse_event += f"event: {event}\n"

    if isinstance(data, str):
        pass
    elif isinstance(data, BaseModel):
        data = data.model_dump_json()
    elif isinstance(data, (dict, list)):
        data = json.dumps(data, ensure_ascii=False)

    if data is None or data == "":
        sse_event += f"data: \n"
    else:
        data = data.replace("\r\n", "\n")
        datalines = data.split("\n")
        for line in datalines:
            sse_event += f"data: {line}\n"
    sse_event += "\n"

    return sse_event


async def parse_sse_stream(
    byte_chunks: AsyncIterator[bytes],
) -> AsyncGenerator[SSEEvent, None]:
    """
    【关卡 1B 契约】：从异步字节流（可能存在 TCP 半包/粘包分片）中增量解析出完整 SSEEvent。

    行为契约：
    1. 正确处理 UTF-8 跨分片解码与 `\\r\\n` / `\\n` 换行兼容；
    2. 仅当遇到完整空行分隔符（`\\n\\n` 或 `\\r\\n\\r\\n`）时，才产出一个事件；
    3. 忽略以 `:` 开头的注释行（例如 `: keepalive` 心跳行）；若某帧全为注释或无 `data:` 行则跳过；
    4. 多条 `data:` 行需用 `\\n` 拼接还原完整载荷；
    5. 遵循 SSE 规范：解析字段值时，仅剥离冒号后紧邻的**最多一个**空格（例如 `data:  hi` -> `" hi"`）。
    """
    # TODO 1B: 实现支持碎字节重组的 SSE 异步增量解析器

    frame = b""
    frozen = ""
    async for chunk in byte_chunks:
        for c in chunk:
            frame += bytes([c])
            if frame.endswith(b"\n\n") or frame.endswith(b"\r\n\r\n"):
                frozen = frame.decode().replace("\r\n", "\n")
                frame = b""
                if frozen.startswith(":"):
                    continue
                else:
                    sse_event = SSEEvent(event=None, data="", id=None)
                    datalines = frozen.split("\n")
                    data = []
                    for line in datalines:
                        if line.startswith("id:"):
                            sse_event.id = line.split(":", 1)[1].removeprefix(" ")
                        elif line.startswith("event:"):
                            sse_event.event = line.split(":", 1)[1].removeprefix(" ")
                        elif line.startswith("data:"):
                            data.append(line.split(":", 1)[1].removeprefix(" "))

                    if data:
                        sse_event.data = ("\n").join(data)
                        yield sse_event


# ==========================================
# 2. 关卡 2：异步诊断步骤与 Token 增量事件生成器
# ==========================================


async def stream_agent_diagnosis_events(
    req: StreamDiagnoseRequest,
    rag_fn: Callable[[str], Any],
    tool_fn: Callable[[str, bool], Any],
    token_stream_fn: AsyncTokenStreamFn,
) -> AsyncGenerator[SSEEvent, None]:
    """
    【关卡 2 契约】：按阶段实时产出 Agent 诊断过程事件，支持异常流内隔离与渐进反馈。

    行为与事件契约（每条事件的 `data` 为 JSON 字符串，`id` 建议为递增字符串 `"1"`, `"2"`, ...）：
    1. 启动阶段：立即产出 `event="stage_start"`，载荷含 `{"image_id": req.image_id, "stage": "diagnosis"}`；
    2. 检索与工具阶段（按顺序或并发均可，但必须在各自完成后立即吐出事件，不能等全部结束一起吐）：
       - 调用 `await rag_fn(req.query)` 完成后产出 `event="rag_done"`，载荷含检索结果；
       - 调用 `await tool_fn(req.tool_name, req.inject_tool_error)`：
         * 若成功：产出 `event="tool_done"`，载荷含工具结果；
         * 若抛出异常：流内捕获异常并立即产出 `event="error"`，载荷含 `{"stage": "tool", "message": "..."}`，随后**优雅结束生成器**（不再继续 Token 生成）；
    3. 流式生成阶段：迭代 `async for tok in token_stream_fn(rag_res, tool_res)`，
       每拿到一个增量文本片段就立即产出 `event="token"`，载荷为 `{"delta": tok}`；
    4. 收尾阶段：产出 `event="final"`，载荷含 `{"image_id": req.image_id, "summary": "<拼接全文>", "status": "completed"}`；
    5. 若流程中任何未预期阶段发生异常（非工具注入已处理外），同样需产出 `event="error"` 后结束，不得让流静默中断。
    """
    # TODO 2: 实现 Agent 诊断异步事件流生成器

    yield SSEEvent(
        id="1",
        event="stage_start",
        data=json.dumps(
            {"image_id": req.image_id, "stage": "diagnosis"}, ensure_ascii=False
        ),
    )

    try:
        rag_out = await rag_fn(req.query)
        yield SSEEvent(
            id="2",
            event="rag_done",
            data=json.dumps(rag_out, ensure_ascii=False),
        )
    except Exception as e:
        yield SSEEvent(
            id="2",
            event="error",
            data=json.dumps(
                {"stage": "rag", "message": str(e)},
                ensure_ascii=False,
            ),
        )
        return

    try:
        tool_out = await tool_fn(req.tool_name, req.inject_tool_error)
        yield SSEEvent(
            id="3",
            event="tool_done",
            data=json.dumps(tool_out, ensure_ascii=False),
        )
    except Exception as e:
        yield SSEEvent(
            id="3",
            event="error",
            data=json.dumps(
                {"stage": "tool", "message": str(e)},
                ensure_ascii=False,
            ),
        )
        return

    id = 4
    summary = ""
    try:
        async for tok in token_stream_fn(rag_out, tool_out):
            summary += tok
            yield SSEEvent(
                id=str(id),
                event="token",
                data=json.dumps(
                    {"delta": tok},
                    ensure_ascii=False,
                ),
            )
            id += 1
        yield SSEEvent(
            id=str(id),
            event="final",
            data=json.dumps(
                {
                    "image_id": req.image_id,
                    "summary": summary,
                    "status": "completed",
                },
                ensure_ascii=False,
            ),
        )
    except Exception as e:
        yield SSEEvent(
            id=str(id),
            event="error",
            data=json.dumps(
                {"stage": "token", "message": str(e)},
                ensure_ascii=False,
            ),
        )
        return


# ==========================================
# 3. 关卡 3：FastAPI StreamingResponse 路由与真流式 TTFE 验收
# ==========================================


def create_sse_isp_app(
    rag_fn: Callable[[str], Any],
    tool_fn: Callable[[str, bool], Any],
    token_stream_fn: AsyncTokenStreamFn,
) -> FastAPI:
    """
    【关卡 3A 契约】：构建暴露 `POST /diagnose/stream` 的 FastAPI 流式应用。

    行为契约：
    1. `POST /diagnose/stream` 接收 `StreamDiagnoseRequest`，返回 `StreamingResponse`；
    2. 响应媒体类型必须为 `text/event-stream`，且响应头必须包含：
       - `"Cache-Control": "no-cache"`
       - `"X-Accel-Buffering": "no"`（防止 Nginx 等反代缓冲攒批）
    3. 内部将 `stream_agent_diagnosis_events` 产出的每个 `SSEEvent` 通过 `format_sse_event` 编码后逐帧异步 `yield` 输出。
    """
    # TODO 3A: 构建 FastAPI SSE 流式路由与防缓冲响应头

    app = FastAPI()

    @app.post("/diagnose/stream")
    async def post(req: StreamDiagnoseRequest):
        async def event_generator():
            async for sse_event in stream_agent_diagnosis_events(
                req, rag_fn, tool_fn, token_stream_fn
            ):
                yield format_sse_event(
                    event_id=sse_event.id, event=sse_event.event, data=sse_event.data
                )

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


async def consume_sse_diagnosis_client(
    base_url: str,
    req: StreamDiagnoseRequest,
) -> StreamClientMetrics:
    """
    【关卡 3B 契约】：使用异步流式客户端消费 `/diagnose/stream`，记录首事件到达时间与完整流时序。

    行为契约：
    1. 通过 `httpx.AsyncClient(base_url=base_url)`
       以 `client.stream("POST", "/diagnose/stream", json=req.model_dump())` 发起真实 HTTP 流式请求；
    2. 校验状态码为 `200`，读取响应头 `content-type` 与 `cache-control`；
    3. 在构造好 `httpx.AsyncClient` 后、调用 `client.stream("POST", ...)` 时开始计时（不含客户端实例化开销），
       在消费 `response.aiter_bytes()` 并通过 `parse_sse_stream` 逐条接收 `SSEEvent` 的过程中：
       - 记录收到**第 1 个完整事件**的时刻作为 `ttfe_ms`（Time To First Event，相对发起流请求）；
       - 全部事件流结束时记录总耗时 `total_ms`；
       - 将所有 `event == "token"` 事件的 `delta` 字段拼接为 `assembled_tokens`。
    4. 组装返回 `StreamClientMetrics`。
    """
    # TODO 3B: 实现 httpx 流式消费与 TTFE / 总耗时指标采集
    async with httpx.AsyncClient(base_url=base_url) as client:
        t0 = time.perf_counter()
        async with client.stream(
            "POST", "/diagnose/stream", json=req.model_dump()
        ) as response:
            if response.status_code != 200:
                raise RuntimeError(f"HTTP 请求失败: status={response.status_code}")
            else:
                ctype = response.headers.get("content-type", "")
                ccontrol = response.headers.get("cache-control", "")
                res = StreamClientMetrics(
                    status_code=200,
                    content_type=ctype,
                    cache_control=ccontrol,
                    ttfe_ms=0,
                    total_ms=0,
                    events=[],
                    assembled_tokens="",
                )
                async for sse_ev in parse_sse_stream(response.aiter_bytes()):
                    if not res.events:
                        res.ttfe_ms = (time.perf_counter() - t0) * 1000
                    res.events.append(sse_ev)
                    if sse_ev.event == "token":
                        res.assembled_tokens += json.loads(sse_ev.data)["delta"]

                res.total_ms = (time.perf_counter() - t0) * 1000
                return res


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 27 实战】：SSE 流式输出（FastAPI StreamingResponse + 步骤实时推送）")
    print("=" * 80)

    # ------------------------------------------
    # 测试 1：关卡 1 SSE 帧编解码与碎字节重组
    # ------------------------------------------
    print("\n🔍 【测试 1：关卡 1 SSE 帧编码与 TCP 碎字节分片解析】")
    frame_1 = format_sse_event(
        {"stage": "rag", "ok": True}, event="rag_done", event_id="1"
    )
    frame_2 = format_sse_event("line1\n  line2", event="note", event_id="2")
    heartbeat = ": keepalive\n\n"
    assert frame_1.endswith("\n\n") and frame_2.endswith(
        "\n\n"
    ), "SSE 帧必须以 \\n\\n 结尾！"
    assert "data: line1\ndata:   line2" in frame_2, "多行文本每行都必须带 data: 前缀！"

    parsed: List[SSEEvent] = []
    async for ev in parse_sse_stream(
        chunk_text_randomly([frame_1, heartbeat, frame_2], chunk_size=7)
    ):
        parsed.append(ev)

    print(
        f"   - 碎字节流还原事件数: {len(parsed)} | 事件序列: {[e.event for e in parsed]}"
    )
    assert len(parsed) == 2, f"应还原 2 条事件（跳过心跳注释），实际 {len(parsed)} 条！"
    assert parsed[0].id == "1" and parsed[0].event == "rag_done"
    assert json.loads(parsed[0].data)["stage"] == "rag"
    assert (
        parsed[1].event == "note" and parsed[1].data == "line1\n  line2"
    ), f"多行/空格剥离异常: {parsed[1].data!r}"
    print("✅ 关卡 1 通过！")

    # ------------------------------------------
    # 测试 2：关卡 2 Agent 步骤流式生成器（正常流 + 故障流）
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：关卡 2 Agent 诊断事件流生成器（正常 & 故障隔离）】")
    ok_req = StreamDiagnoseRequest(image_id="img_01", query="SA8155 FGF Halo")
    ok_events: List[SSEEvent] = []
    async for ev in stream_agent_diagnosis_events(
        ok_req, mock_rag_step, mock_tool_step, mock_token_stream
    ):
        ok_events.append(ev)

    ev_names = [e.event for e in ok_events]
    print(f"   - 正常流事件序列: {ev_names}")
    assert ev_names[0] == "stage_start", "首事件必须为 stage_start！"
    assert "rag_done" in ev_names and "tool_done" in ev_names
    assert ev_names.count("token") >= 4, "应逐块推送 token 增量事件！"
    assert ev_names[-1] == "final", "正常流末事件必须为 final！"
    final_payload = json.loads(ok_events[-1].data)
    assert final_payload.get(
        "status"
    ) == "completed" and "guide_radius" in final_payload.get("summary", "")

    err_req = StreamDiagnoseRequest(
        image_id="img_err", query="SA8155 FGF Halo", inject_tool_error=True
    )
    err_events: List[SSEEvent] = []
    async for ev in stream_agent_diagnosis_events(
        err_req, mock_rag_step, mock_tool_step, mock_token_stream
    ):
        err_events.append(ev)
    err_names = [e.event for e in err_events]
    print(f"   - 故障流事件序列: {err_names}")
    assert (
        err_names[-1] == "error" and "token" not in err_names
    ), "工具失败时应发出 error 事件并优雅终止，不得继续生成 token！"
    print("✅ 关卡 2 通过！")

    # ------------------------------------------
    # 测试 3：关卡 3 FastAPI SSE 路由与真流式 TTFE 验收
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：关卡 3 FastAPI StreamingResponse 与 TTFE 实时性验收】")
    app = create_sse_isp_app(mock_rag_step, mock_tool_step, mock_token_stream)
    async with run_ephemeral_sse_server(app) as base_url:
        metrics = await consume_sse_diagnosis_client(base_url, ok_req)
    print(
        f"   - HTTP {metrics.status_code} | Content-Type: {metrics.content_type} | "
        f"TTFE: {metrics.ttfe_ms:.1f} ms | 总耗时: {metrics.total_ms:.1f} ms"
    )
    print(f"   - 客户端拼接文本: {metrics.assembled_tokens}")
    assert metrics.status_code == 200
    assert "text/event-stream" in metrics.content_type
    assert "no-cache" in metrics.cache_control
    assert (
        metrics.ttfe_ms < metrics.total_ms * 0.5
    ), f"疑似攒批假流式！TTFE ({metrics.ttfe_ms:.1f}ms) 未显著早于总耗时 ({metrics.total_ms:.1f}ms)"
    assert "guide_radius" in metrics.assembled_tokens
    print("✅ 关卡 3 通过！")

    print("\n📡 【附加观察：AsyncOpenAI 真实流式输出探针】")
    await probe_async_openai_stream()

    print("\n" + "=" * 80)
    print(
        "🎉 [PASSED]: Day 27 关卡全通！FastAPI SSE 流式输出与 Agent 实时步骤推送验证完成！"
    )
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def format_sse_event(
#     data: Any,
#     event: Optional[str] = None,
#     event_id: Optional[str] = None,
# ) -> str:
#     if event is not None and ("\n" in event or "\r" in event):
#         raise ValueError("SSE event name cannot contain newlines.")
#     if event_id is not None and ("\n" in event or "\r" in event):
#         raise ValueError("SSE event id cannot contain newlines.")
#
#     if data is None:
#         text = ""
#     elif isinstance(data, str):
#         text = data
#     elif isinstance(data, BaseModel):
#         text = data.model_dump_json()
#     else:
#         text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
#
#     lines: List[str] = []
#     if event_id:
#         lines.append(f"id: {event_id}")
#     if event:
#         lines.append(f"event: {event}")
#
#     data_lines = text.split("\n") if text else [""]
#     for line in data_lines:
#         lines.append(f"data: {line}")
#     return "\n".join(lines) + "\n\n"
#
#
# async def parse_sse_stream(
#     byte_chunks: AsyncIterator[bytes],
# ) -> AsyncGenerator[SSEEvent, None]:
#     import codecs
#
#     decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
#     buffer = ""
#
#     def _parse_block(block: str) -> Optional[SSEEvent]:
#         ev_name: Optional[str] = None
#         ev_id: Optional[str] = None
#         data_parts: List[str] = []
#         for raw_line in block.split("\n"):
#             if not raw_line or raw_line.startswith(":"):
#                 continue
#             if ":" in raw_line:
#                 field, value = raw_line.split(":", 1)
#                 if value.startswith(" "):
#                     value = value[1:]
#             else:
#                 field, value = raw_line, ""
#             if field == "event":
#                 ev_name = value
#             elif field == "id":
#                 ev_id = value
#             elif field == "data":
#                 data_parts.append(value)
#         if not data_parts:
#             return None
#         return SSEEvent(event=ev_name, data="\n".join(data_parts), id=ev_id)
#
#     async for chunk in byte_chunks:
#         buffer = (buffer + decoder.decode(chunk, final=False)).replace("\r\n", "\n")
#         while "\n\n" in buffer:
#             block, buffer = buffer.split("\n\n", 1)
#             parsed = _parse_block(block)
#             if parsed is not None:
#                 yield parsed
#
#     tail = decoder.decode(b"", final=True).replace("\r\n", "\n")
#     if tail:
#         buffer += tail
#     if buffer.strip():
#         parsed = _parse_block(buffer.rstrip("\n"))
#         if parsed is not None:
#             yield parsed
#
#
# async def stream_agent_diagnosis_events(
#     req: StreamDiagnoseRequest,
#     rag_fn: Callable[[str], Any],
#     tool_fn: Callable[[str, bool], Any],
#     token_stream_fn: AsyncTokenStreamFn,
# ) -> AsyncGenerator[SSEEvent, None]:
#     seq = 0
#
#     def _make(event: str, payload: Dict[str, Any]) -> SSEEvent:
#         nonlocal seq
#         seq += 1
#         return SSEEvent(
#             id=str(seq),
#             event=event,
#             data=json.dumps(payload, ensure_ascii=False),
#         )
#
#     yield _make("stage_start", {"image_id": req.image_id, "stage": "diagnosis"})
#     try:
#         rag_res = await rag_fn(req.query)
#         yield _make("rag_done", rag_res)
#
#         try:
#             tool_res = await tool_fn(req.tool_name, req.inject_tool_error)
#         except Exception as exc:
#             yield _make(
#                 "error",
#                 {"stage": "tool", "message": str(exc) or type(exc).__name__},
#             )
#             return
#         yield _make("tool_done", tool_res)
#
#         tokens: List[str] = []
#         async for tok in token_stream_fn(rag_res, tool_res):
#             tokens.append(tok)
#             yield _make("token", {"delta": tok})
#
#         yield _make(
#             "final",
#             {
#                 "image_id": req.image_id,
#                 "summary": "".join(tokens),
#                 "status": "completed",
#             },
#         )
#     except Exception as exc:
#         yield _make(
#             "error",
#             {"stage": "pipeline", "message": str(exc) or type(exc).__name__},
#         )
#
#
# def create_sse_isp_app(
#     rag_fn: Callable[[str], Any],
#     tool_fn: Callable[[str, bool], Any],
#     token_stream_fn: AsyncTokenStreamFn,
# ) -> FastAPI:
#     app = FastAPI()
#
#     @app.post("/diagnose/stream")
#     async def diagnose_stream(req: StreamDiagnoseRequest) -> StreamingResponse:
#         async def _event_bytes() -> AsyncGenerator[bytes, None]:
#             async for ev in stream_agent_diagnosis_events(
#                 req, rag_fn, tool_fn, token_stream_fn
#             ):
#                 yield format_sse_event(
#                     ev.data, event=ev.event, event_id=ev.id
#                 ).encode("utf-8")
#
#         return StreamingResponse(
#             _event_bytes(),
#             media_type="text/event-stream",
#             headers={
#                 "Cache-Control": "no-cache",
#                 "X-Accel-Buffering": "no",
#             },
#         )
#
#     return app
#
#
# async def consume_sse_diagnosis_client(
#     base_url: str,
#     req: StreamDiagnoseRequest,
# ) -> StreamClientMetrics:
#     events: List[SSEEvent] = []
#     tokens: List[str] = []
#     ttfe_ms: Optional[float] = None
#
#     async with httpx.AsyncClient(base_url=base_url) as client:
#         t0 = time.perf_counter()
#         async with client.stream(
#             "POST", "/diagnose/stream", json=req.model_dump()
#         ) as resp:
#             if resp.status_code != 200:
#                 raise RuntimeError(f"Expected HTTP 200, got {resp.status_code}")
#             content_type = resp.headers.get("content-type", "")
#             cache_control = resp.headers.get("cache-control", "")
#             async for ev in parse_sse_stream(resp.aiter_bytes()):
#                 if ttfe_ms is None:
#                     ttfe_ms = (time.perf_counter() - t0) * 1000.0
#                 events.append(ev)
#                 if ev.event == "token":
#                     payload = json.loads(ev.data)
#                     tokens.append(payload.get("delta", ""))
#
#     total_ms = (time.perf_counter() - t0) * 1000.0
#     return StreamClientMetrics(
#         status_code=200,
#         content_type=content_type,
#         cache_control=cache_control,
#         ttfe_ms=ttfe_ms if ttfe_ms is not None else total_ms,
#         total_ms=total_ms,
#         events=events,
#         assembled_tokens="".join(tokens),
#     )
# endregion
