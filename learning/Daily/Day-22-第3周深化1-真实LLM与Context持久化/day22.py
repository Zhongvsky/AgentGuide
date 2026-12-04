"""
Day 22: 第 3 周深化① - 真实 LLM + tool_calls 归一化 + Context 持久化闭环
===================================================================
本脚本为 Day 22 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成架构设计与代码实现：
1. 关卡 1：实现 normalize_assistant_message 与 truncate_tool_output
2. 关卡 2：实现 prune_messages_preserving_tool_groups
3. 关卡 3：实现 run_persistent_isp_agent（真实 OpenAI 模型 + SQLite 多轮续聊）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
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
# 0. 环境配置、SQLite SessionStore 与 ISP 工具（开箱即用）
# ==========================================


def get_llm_config() -> Dict[str, str]:
    """返回统一的本地/兼容模型端点配置"""
    return {
        "base_url": os.getenv("OPENAI_BASE_URL", "http://127.0.0.1:3425/v1"),
        "api_key": os.getenv("OPENAI_API_KEY", "EMPTY"),
        "model": os.getenv("MODEL_NAME", "auto/hy4flash-free"),
    }


class SessionStore:
    """轻量 SQLite 会话持久化存储（开箱即用，无需手写）"""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    messages_json TEXT NOT NULL
                )
                """)
            conn.commit()
        finally:
            conn.close()

    def load(self, session_id: str) -> Optional[List[Dict[str, Any]]]:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT messages_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return json.loads(row[0]) if row else None
        finally:
            conn.close()

    def save(self, session_id: str, messages: List[Dict[str, Any]]) -> None:
        payload = json.dumps(messages, ensure_ascii=False)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO sessions (session_id, messages_json)
                VALUES (?, ?)
                ON CONFLICT(session_id) DO UPDATE SET messages_json = excluded.messages_json
                """,
                (session_id, payload),
            )
            conn.commit()
        finally:
            conn.close()


class AgentTurnResult(BaseModel):
    """单轮对话结果契约"""

    session_id: str
    final_answer: str
    called_tools: List[str]
    history_length: int


def search_isp_spec(module: str, defect: str) -> str:
    """查询指定 ISP 模块与缺陷的排查规范"""
    db = {
        ("FGF", "Halo"): {
            "doc_id": "ISP-FGF-001",
            "cause": "guide_radius 过大(>6)且 edge_weight 过低(<0.2)导致强边缘亮暗像素过度混合。",
            "recommended": {"guide_radius": [2, 6], "edge_weight": [0.35, 0.6]},
            "extra_log": "DBG_TRACE:" + ("X" * 600),
        },
        ("TMC", "ColorCast"): {
            "doc_id": "ISP-TMC-002",
            "cause": "高光压缩未做色度补偿导致偏紫偏品红。",
            "recommended": {
                "highlight_rolloff": [0.7, 0.85],
                "chroma_preserve_ratio": [0.6, 0.9],
            },
        },
    }
    entry = db.get((module.strip().upper(), defect.strip()))
    if not entry:
        return json.dumps(
            {"ok": False, "error": f"未找到 {module}/{defect} 规范"}, ensure_ascii=False
        )
    return json.dumps({"ok": True, "data": entry}, ensure_ascii=False)


def lookup_chip_baseline(chip: str) -> str:
    """查询芯片平台的默认 ISP 基线参数"""
    baselines = {
        "SA8155": {"chip": "SA8155", "fgf_guide_radius": 4, "fgf_edge_weight": 0.45},
        "ORIN": {"chip": "ORIN", "fgf_guide_radius": 5, "fgf_edge_weight": 0.40},
    }
    entry = baselines.get(chip.strip().upper())
    if not entry:
        return json.dumps(
            {"ok": False, "error": f"未知芯片平台: {chip}"}, ensure_ascii=False
        )
    return json.dumps({"ok": True, "baseline": entry}, ensure_ascii=False)


ISP_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_isp_spec",
            "description": "查询指定 ISP 模块与画质缺陷的排查规范与推荐参数区间",
            "parameters": {
                "type": "object",
                "properties": {
                    "module": {
                        "type": "string",
                        "description": "ISP 模块名，如 FGF、TMC",
                    },
                    "defect": {
                        "type": "string",
                        "description": "缺陷名，如 Halo、ColorCast",
                    },
                },
                "required": ["module", "defect"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_chip_baseline",
            "description": "查询指定芯片平台的默认 ISP 基线参数（如 SA8155、ORIN）",
            "parameters": {
                "type": "object",
                "properties": {
                    "chip": {"type": "string", "description": "芯片型号，如 SA8155"},
                },
                "required": ["chip"],
            },
        },
    },
]

TOOL_DISPATCH: Dict[str, Callable[..., str]] = {
    "search_isp_spec": search_isp_spec,
    "lookup_chip_baseline": lookup_chip_baseline,
}


# ==========================================
# 1. 关卡 1：SDK tool_calls 归一化与大输出截断
# ==========================================


def normalize_assistant_message(msg: Any) -> Dict[str, Any]:
    """
    【关卡 1A 契约】：将 OpenAI SDK 返回的 message 对象转换为纯 JSON 可序列化的 dict。

    输入契约：
    - msg: OpenAI chat.completions 返回的 choices[0].message 对象（含 .content 和可选的 .tool_calls）。

    输出契约：
    - 返回标准 dict：{"role": "assistant", "content": msg.content or ""}；
    - 若 msg.tool_calls 非空，则必须包含 "tool_calls" 键，其值为纯 dict 列表，每项形如：
      {"id": ..., "type": ..., "function": {"name": ..., "arguments": ...}}；
    - 返回结果必须能直接通过 json.dumps(...) 序列化。
    """
    # TODO 1A: 实现 OpenAI SDK assistant message 到纯 dict 的归一化转换

    if msg.tool_calls:
        tool_calls = []
        for tool_call in msg.tool_calls:
            tool_calls.append(
                {
                    "id": tool_call.id,
                    "type": tool_call.type,
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
            )
        return {
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": tool_calls,
        }
    else:
        return {"role": "assistant", "content": msg.content or ""}


def truncate_tool_output(
    raw_output: str, head_chars: int = 180, tail_chars: int = 80
) -> str:
    """
    【关卡 1B 契约】：对超长工具输出执行首尾保留截断，防止撑爆上下文窗口。

    输入/输出契约：
    - 若 len(raw_output) <= head_chars + tail_chars，原样返回 raw_output；
    - 否则保留前 head_chars 个字符与后 tail_chars 个字符，中间以明确省略标记拼接；
    - 注意防御 tail_chars == 0 或 head_chars == 0 的切片边界（避免 Python 负零切片 [-0:] 整串复制陷阱）。
    """
    # TODO 1B: 实现首尾保留截断逻辑
    if len(raw_output) <= head_chars + tail_chars:
        return raw_output
    else:
        head = raw_output[:head_chars] if head_chars > 0 else ""
        mid = f"...Omitted Due to Limiting of {head_chars + tail_chars} Chars..."
        tail = raw_output[-tail_chars:] if tail_chars > 0 else ""
        return head + "\n" + mid + "\n" + tail


# ==========================================
# 2. 关卡 2：原子组保护上下文裁剪
# ==========================================


def prune_messages_preserving_tool_groups(
    messages: List[Dict[str, Any]],
    max_non_system: int = 6,
) -> List[Dict[str, Any]]:
    """
    【关卡 2 契约】：按窗口上限裁剪历史消息，且绝不拆散 (assistant[tool_calls] + 对应 tool 结果) 原子组。

    输入/输出契约：
    - messages: 完整消息列表（首条通常为 role="system"）。
    - max_non_system: 除首条 system 消息外，保留的非 system 消息条数上限（允许为完整原子组略作对齐，但绝不能留下孤立的 role="tool"）。
    - 返回裁剪后的新消息列表（不原地篡改传入的 messages）：
      1. 若首条是 system，必须保留在返回列表第 0 位；
      2. 任意保留下来的 role="tool" 消息，其前驱对应的 assistant(tool_calls) 必须也在返回列表中；
      3. 保持原有时间先后顺序。
    """
    # TODO 2: 实现不拆散 tool_calls 原子组的上下文安全裁剪

    msgs = messages.copy()
    msgs_pruned = []

    system_msg = {}
    if msgs and msgs[0]["role"] == "system":
        system_msg = msgs[0]
        msgs = msgs[1:]

    msgs_itom = []

    idx = 0
    while idx < len(msgs):
        msg: Dict = msgs[idx]
        atom: List = []

        if msg["role"] == "user" or (
            msg["role"] == "assistant" and msg.get("tool_calls", None) == None
        ):
            atom.append(msg)
            msgs_itom.append(atom)
            idx += 1
        else:  # msg["role"] == "assistant" and msg.get("tool_calls", None) != None
            atom = msgs[idx : idx + 1 + len(msg["tool_calls"])]
            msgs_itom.append(atom)
            idx += 1 + len(msg["tool_calls"])

    # for atom in (msgs_itom[-max_non_system:] if max_non_system > 0 else msgs_itom):
    cur_len = 0
    for atom in msgs_itom[::-1]:
        if cur_len >= max_non_system:
            break
        for msg in atom[::-1]:
            msgs_pruned.append(msg)
        cur_len += len(atom)

    msgs_pruned = msgs_pruned[::-1]

    return [system_msg] + msgs_pruned if system_msg else msgs_pruned


# ==========================================
# 3. 关卡 3：真实 LLM + SQLite 多轮续聊闭环
# ==========================================


def run_persistent_isp_agent(
    client: OpenAI,
    model: str,
    store: SessionStore,
    session_id: str,
    user_query: str,
    max_steps: int = 5,
    max_non_system: int = 8,
) -> AgentTurnResult:
    """
    【关卡 3 契约】：结合真实 OpenAI 客户端、上下文裁剪与 SQLite 持久化，完成单轮交互并保存状态。

    行为契约：
    1. 从 store.load(session_id) 恢复历史消息；若不存在，则初始化包含 system 提示词的列表；
    2. 追加本轮 user_query，并在进入模型请求前调用 prune_messages_preserving_tool_groups 控制窗口大小；
    3. 在 max_steps 轮内循环调用 client.chat.completions.create(model=model, messages=..., tools=ISP_TOOLS_SCHEMA, temperature=0.0)：
       - 使用 normalize_assistant_message 转换返回消息并追加进历史；
       - 若无 tool_calls：将更新后的完整历史写入 store.save(session_id, messages)，返回 AgentTurnResult；
       - 若有 tool_calls：分发执行 TOOL_DISPATCH 中对应工具，对输出调用 truncate_tool_output 后以 role="tool" 追加进历史并继续下一轮；
    4. 若耗尽 max_steps 仍未结束，同样需持久化当前历史并返回带兜底提示的 AgentTurnResult。
    """
    # TODO 3: 实现真实 LLM + Context 裁剪 + SQLite 持久化的多轮续聊闭环

    msgs = []
    msgs_history: List[Dict] = store.load(session_id)
    if not msgs_history:
        msgs_history = [
            {"role": "system", "content": "You are a helpful isp assistant."}
        ]

    msgs += msgs_history
    msgs.append({"role": "user", "content": user_query})

    msgs = prune_messages_preserving_tool_groups(msgs, max_non_system)

    called_tools = []
    for step in range(max_steps):
        response = client.chat.completions.create(
            model=model, messages=msgs, tools=ISP_TOOLS_SCHEMA, temperature=0.0
        )
        msg_assist = normalize_assistant_message(response.choices[0].message)
        msgs.append(msg_assist)

        if not msg_assist.get("tool_calls", None):
            store.save(session_id, msgs)
            return AgentTurnResult(
                session_id=session_id,
                final_answer=msg_assist["content"],
                called_tools=called_tools,
                history_length=len(msgs),
            )
        else:
            tool_calls = msg_assist["tool_calls"]
            for tc in tool_calls:
                tool_call_id = tc["id"]
                tool_name = tc["function"]["name"]
                tool_args = tc["function"]["arguments"]

                try:
                    tool = TOOL_DISPATCH[tool_name]
                    args = json.loads(tool_args)
                    tool_res = tool(**(args))
                    tool_res = truncate_tool_output(tool_res)

                    called_tools.append(tool_name)
                except Exception as e:
                    tool_res = json.dumps({"ok": False, "error": f"{str(e)}"})

                msgs.append(
                    {"role": "tool", "tool_call_id": tool_call_id, "content": tool_res}
                )

    store.save(session_id, msgs)

    return AgentTurnResult(
        session_id=session_id,
        final_answer=f"Not get final answer within {max_steps} steps",
        called_tools=called_tools,
        history_length=len(msgs),
    )


# ==========================================
# 4. 验收测试主循环（开箱即用）
# ==========================================


class _FakeFunc:
    def __init__(self, name: str, arguments: str) -> None:
        self.name = name
        self.arguments = arguments


class _FakeToolCall:
    def __init__(self, cid: str, name: str, arguments: str) -> None:
        self.id = cid
        self.type = "function"
        self.function = _FakeFunc(name, arguments)


class _FakeSDKMsg:
    def __init__(self, content: Any, tool_calls: Any = None) -> None:
        self.content = content
        self.tool_calls = tool_calls


def main() -> None:
    print("=" * 80)
    print("【Day 22 实战】：第 3 周深化① - 真实 LLM + Context 裁剪与持久化闭环")
    print("=" * 80)

    # ------------------------------------------
    # 测试 1：SDK 归一化与首尾截断
    # ------------------------------------------
    print("\n🔍 【测试 1：SDK tool_calls 归一化 & 大输出截断】")
    fake_msg = _FakeSDKMsg(
        content=None,
        tool_calls=[
            _FakeToolCall(
                "call_1", "search_isp_spec", '{"module":"FGF","defect":"Halo"}'
            )
        ],
    )
    norm = normalize_assistant_message(fake_msg)
    serialized = json.dumps(norm, ensure_ascii=False)
    assert norm["role"] == "assistant" and norm["content"] == ""
    assert norm["tool_calls"][0]["function"]["name"] == "search_isp_spec"
    assert "call_1" in serialized

    long_str = "A" * 200 + "B" * 200 + "C" * 100
    trunc = truncate_tool_output(long_str, head_chars=50, tail_chars=30)
    assert (
        trunc.startswith("A" * 50)
        and trunc.endswith("C" * 30)
        and len(trunc) < len(long_str)
    )
    trunc_zero_tail = truncate_tool_output(long_str, head_chars=50, tail_chars=0)
    assert trunc_zero_tail.startswith("A" * 50) and not trunc_zero_tail.endswith(
        "C" * 30
    )
    print("✅ 关卡 1 通过：SDK 归一化可序列化，首尾截断与零尾部边界全通过")

    # ------------------------------------------
    # 测试 2：原子组保护上下文裁剪
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 2：原子组保护上下文裁剪】")
    sample_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "f", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "res1"},
        {"role": "assistant", "content": "a2"},
    ]
    pruned = prune_messages_preserving_tool_groups(sample_msgs, max_non_system=3)
    assert pruned[0]["role"] == "system"
    for i, m in enumerate(pruned):
        if m["role"] == "tool":
            assert any(
                prev.get("role") == "assistant" and prev.get("tool_calls")
                for prev in pruned[:i]
            ), "裁剪后出现了孤立的 role='tool' 消息！"
    assert len(sample_msgs) == 7, "不能原地修改原始 messages！"
    print(
        f"✅ 关卡 2 通过：原始 7 条安全裁剪为 {len(pruned)} 条，原子组完整无孤立 tool 消息"
    )

    # ------------------------------------------
    # 测试 3：真实 LLM + SQLite 两轮续聊闭环
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：真实 LLM + SQLite 两轮续聊闭环】")
    cfg = get_llm_config()
    print(f"📡 连接模型端点: {cfg['base_url']} (model={cfg['model']})")
    client = OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"])

    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = str(Path(tmpdir) / "day22_sessions.db")
        store = SessionStore(db_file)
        sid = "isp-session-001"

        turn1 = run_persistent_isp_agent(
            client=client,
            model=cfg["model"],
            store=store,
            session_id=sid,
            user_query="请帮我查一下 FGF 模块 Halo 缺陷的排查规范，顺便查一下 SA8155 平台的默认基线参数。",
        )
        print(
            f"   - Turn 1 工具调用: {turn1.called_tools} | 历史长度: {turn1.history_length}"
        )
        print(f"   - Turn 1 回答摘要: {turn1.final_answer[:120]}...")
        assert len(turn1.called_tools) >= 1, "第 1 轮应至少触发 1 次工具调用！"
        assert store.load(sid) is not None, "第 1 轮结束后未写入 SQLite！"

        turn2 = run_persistent_isp_agent(
            client=client,
            model=cfg["model"],
            store=store,
            session_id=sid,
            user_query="刚才查出来的推荐区间里，把 guide_radius 设成 4 符合 SA8155 基线吗？简短回答。",
        )
        print(f"   - Turn 2 历史长度: {turn2.history_length}")
        print(f"   - Turn 2 回答: {turn2.final_answer[:160]}...")
        assert turn2.final_answer.strip() != ""

    print("\n" + "=" * 80)
    print("🎉 [PASSED]: Day 22 关卡全通！真实 LLM + Context 裁剪与持久化闭环达成！")
    print("=" * 80)


if __name__ == "__main__":
    main()


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# def normalize_assistant_message(msg: Any) -> Dict[str, Any]:
#     out: Dict[str, Any] = {
#         "role": "assistant",
#         "content": msg.content or "",
#     }
#     if getattr(msg, "tool_calls", None):
#         out["tool_calls"] = [
#             {
#                 "id": tc.id,
#                 "type": tc.type,
#                 "function": {
#                     "name": tc.function.name,
#                     "arguments": tc.function.arguments,
#                 },
#             }
#             for tc in msg.tool_calls
#         ]
#     return out
#
#
# def truncate_tool_output(raw_output: str, head_chars: int = 180, tail_chars: int = 80) -> str:
#     if len(raw_output) <= head_chars + tail_chars:
#         return raw_output
#     head = raw_output[:head_chars] if head_chars > 0 else ""
#     tail = raw_output[-tail_chars:] if tail_chars > 0 else ""
#     omitted = len(raw_output) - len(head) - len(tail)
#     return f"{head}\n... [truncated {omitted} chars] ...\n{tail}"
#
#
# def prune_messages_preserving_tool_groups(
#     messages: List[Dict[str, Any]],
#     max_non_system: int = 6,
# ) -> List[Dict[str, Any]]:
#     if not messages:
#         return []
#     sys_msgs = [messages[0]] if messages[0].get("role") == "system" else []
#     rest = messages[len(sys_msgs) :]
#
#     groups: List[List[Dict[str, Any]]] = []
#     i = 0
#     while i < len(rest):
#         m = rest[i]
#         if m.get("role") == "assistant" and m.get("tool_calls"):
#             grp = [m]
#             i += 1
#             while i < len(rest) and rest[i].get("role") == "tool":
#                 grp.append(rest[i])
#                 i += 1
#             groups.append(grp)
#         else:
#             groups.append([m])
#             i += 1
#
#     kept_groups: List[List[Dict[str, Any]]] = []
#     count = 0
#     for grp in reversed(groups):
#         if kept_groups and count + len(grp) > max_non_system:
#             break
#         kept_groups.append(grp)
#         count += len(grp)
#     kept_groups.reverse()
#
#     flattened = [m for grp in kept_groups for m in grp]
#     return sys_msgs + flattened
#
#
# def run_persistent_isp_agent(
#     client: OpenAI,
#     model: str,
#     store: SessionStore,
#     session_id: str,
#     user_query: str,
#     max_steps: int = 5,
#     max_non_system: int = 8,
# ) -> AgentTurnResult:
#     history = store.load(session_id)
#     if not history:
#         history = [
#             {
#                 "role": "system",
#                 "content": "你是计算摄影 ISP 排障专家，请优先调用工具核实规范与芯片基线后给出严谨回答。",
#             }
#         ]
#     history = list(history)
#     history.append({"role": "user", "content": user_query})
#     history = prune_messages_preserving_tool_groups(history, max_non_system=max_non_system)
#
#     called_tools: List[str] = []
#     final_answer = f"在 {max_steps} 步内未完成回答。"
#     for _ in range(max_steps):
#         resp = client.chat.completions.create(
#             model=model,
#             messages=history,
#             tools=ISP_TOOLS_SCHEMA,
#             temperature=0.0,
#         )
#         msg = resp.choices[0].message
#         norm_msg = normalize_assistant_message(msg)
#         history.append(norm_msg)
#
#         if not norm_msg.get("tool_calls"):
#             final_answer = norm_msg["content"]
#             break
#
#         for tc in norm_msg["tool_calls"]:
#             fn_name = tc["function"]["name"]
#             fn_args = json.loads(tc["function"]["arguments"] or "{}")
#             called_tools.append(fn_name)
#             fn = TOOL_DISPATCH.get(fn_name)
#             raw_res = fn(**fn_args) if fn else json.dumps({"ok": False, "error": f"未知工具: {fn_name}"})
#             history.append(
#                 {
#                     "role": "tool",
#                     "tool_call_id": tc["id"],
#                     "content": truncate_tool_output(raw_res),
#                 }
#             )
#
#     store.save(session_id, history)
#     return AgentTurnResult(
#         session_id=session_id,
#         final_answer=final_answer,
#         called_tools=called_tools,
#         history_length=len(history),
#     )
# endregion
