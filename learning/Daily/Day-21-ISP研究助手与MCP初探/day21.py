"""
Day 21: 第 3 周里程碑收官 - ISP 研究助手 + 最小可运行 MCP Server
===================================================================
本脚本为 Day 21 的闯关代码骨架（零剧透纯契约版）。
请根据各关卡的函数签名、I/O 契约与验收标准，独立完成架构设计与代码实现：
1. 关卡 1：在 isp_mcp_server.py 中实现 MCP 工具 search_isp_knowledge
2. 关卡 2：在本文件中实现异步 MCP 客户端发现与调用（discover_and_call_mcp_tool）
3. 关卡 3：在本文件中实现「ISP 研究助手」闭环（run_isp_research_assistant）

【闯关打靶规则】：
- 骨架仅提供业务目标与 I/O 契约，不剧透具体实现步骤；
- 实现完成后删除对应的 raise NotImplementedError 行，运行脚本逐关验收；
- 如遇卡壳超过 20 分钟，可展开文末折叠区 `# region 🙈 官方参考实现` 对照思路。
"""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple
from pydantic import BaseModel, Field
from mcp import ClientSession, StdioServerParameters  # noqa: F401
from mcp.client.stdio import stdio_client  # noqa: F401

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
# 0. 数据契约与离线模拟研究助手 LLM（开箱即用）
# ==========================================


class MCPToolSpec(BaseModel):
    """从 MCP Server 动态发现的工具描述契约"""

    name: str
    description: str = ""
    input_schema: Dict[str, Any] = Field(default_factory=dict)


class AssistantRunResult(BaseModel):
    """ISP 研究助手单次问答结果契约"""

    final_answer: str
    discovered_tools: List[str] = Field(default_factory=list)
    called_tools: List[str] = Field(default_factory=list)
    steps_used: int = 0


class MockLLMResponse(BaseModel):
    content: str = ""
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)


class ScriptedResearchLLM:
    """
    离线模拟研究助手模型：
    - 第 1 轮：确认已收到 MCP 工具声明后，主动发起 search_isp_knowledge 工具调用；
    - 第 2 轮：读取跨进程 MCP Server 返回的检索结果，生成结构化研究答复。
    """

    def __init__(self) -> None:
        self.call_count = 0

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
    ) -> MockLLMResponse:
        self.call_count += 1
        tool_names = [t.get("function", {}).get("name") for t in tools]
        if self.call_count == 1:
            assert (
                "search_isp_knowledge" in tool_names
            ), f"未向模型传入 MCP 发现的 search_isp_knowledge 工具！当前 tools={tool_names}"
            return MockLLMResponse(
                tool_calls=[
                    {
                        "id": "mcp_call_001",
                        "type": "function",
                        "function": {
                            "name": "search_isp_knowledge",
                            "arguments": json.dumps(
                                {
                                    "query": "Halo guide_radius",
                                    "module": "FGF",
                                    "top_k": 2,
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ]
            )

        last_tool_msg = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "tool"),
            "",
        )
        return MockLLMResponse(
            content=(
                "【ISP 研究助手结论】根据 MCP 知识库检索结果：\n"
                f"{last_tool_msg}\n"
                "建议排查 FGF 模块的 guide_radius（收敛至 2~6）与 edge_weight。"
            )
        )


# ==========================================
# 1. 关卡 2：异步 MCP 客户端发现与调用桥接器
# ==========================================


async def discover_and_call_mcp_tool(
    server_script: str,
    tool_name: str,
    arguments: Dict[str, Any],
) -> Tuple[List[MCPToolSpec], str]:
    """
    【关卡 2 契约】：通过 stdio 协议启动并连接本地 MCP Server，完成工具发现与单次工具调用。

    输入契约：
    - server_script: MCP Server 脚本路径（使用当前 sys.executable 作为启动命令）。
    - tool_name: 目标调用的 MCP 工具名称。
    - arguments: 传递给目标工具的参数字典。

    输出契约：
    - 返回二元组 (discovered_tools, tool_output_text)：
      1. discovered_tools: List[MCPToolSpec]，包含从 Server list_tools() 拿到的全部工具名称、描述与 inputSchema；
      2. tool_output_text: str，调用 call_tool(tool_name, arguments) 后提取出的文本结果。
    """
    # TODO 2: 使用 StdioServerParameters + stdio_client + ClientSession 完成握手、list_tools 与 call_tool

    server_params = StdioServerParameters(command=sys.executable, args=[server_script])
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # 3. 协议握手（必须最先调用）
            await session.initialize()

            # 4. 发现工具（返回对象含 .tools 列表，每项有 .name / .description / .inputSchema）
            tools_result = await session.list_tools()

            # 5. 调用工具（返回对象含 .content 列表，文本块有 .text 属性）
            call_result = await session.call_tool(tool_name, arguments=arguments)

            discovered_tools = []
            tool_output_text = ""
            for tool in tools_result.tools:
                discovered_tools.append(
                    MCPToolSpec(
                        name=tool.name,
                        description=tool.description or "",
                        input_schema=tool.input_schema,
                    )
                )

            for block in call_result.content:
                tool_output_text += getattr(block, "text", "")

            return (discovered_tools, tool_output_text)


# ==========================================
# 2. 关卡 3：ISP 研究助手（MCP 工具接入闭环）
# ==========================================


async def run_isp_research_assistant(
    llm: Any,
    user_query: str,
    server_script: str,
    max_steps: int = 4,
) -> AssistantRunResult:
    """
    【关卡 3 契约】：搭建基于 MCP 协议的 ISP 研究助手主闭环。

    行为与状态机契约：
    1. 连接 server_script 对应的 MCP Server，执行初始化握手与 list_tools()；
    2. 将 MCP 工具列表转换为 OpenAI Function Calling 的 tools 声明格式：
       [{"type": "function", "function": {"name": ..., "description": ..., "parameters": ...}}]
    3. 初始化 messages（system + user），在 max_steps 步数上限内循环调用 llm.chat(messages, tools)：
       - 若无 tool_calls：返回 AssistantRunResult（含 final_answer, discovered_tools, called_tools, steps_used）；
       - 若有 tool_calls：通过当前活跃的 MCP ClientSession 调用对应工具，
         将 tool 结果以 role="tool"（含 tool_call_id）追加回 messages 并继续下一轮。
    """
    # TODO 3: 实现 ISP 研究助手的 MCP 会话复用与多轮调度闭环

    _tools = []
    discovered_tools = []
    server_params = StdioServerParameters(command=sys.executable, args=[server_script])
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # 3. 协议握手（必须最先调用）
            await session.initialize()

            # 4. 发现工具（返回对象含 .tools 列表，每项有 .name / .description / .inputSchema）
            tools_result = await session.list_tools()

            for tool in tools_result.tools:
                _tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tool.name,  # MCP Tool.name
                            "description": tool.description
                            or "",  # MCP Tool.description
                            "parameters": tool.input_schema,  # MCP Tool.inputSchema（直接就是 JSON Schema）
                        },
                    }
                )
                discovered_tools.append(tool.name)

            messages = [
                {"role": "system", "content": "你是一名 ISP 研究助手"},
                {"role": "user", "content": user_query},
            ]

            final_answer = f"Not get the final_answer within {max_steps} steps"
            called_tools = []
            for step in range(max_steps):

                response = llm.chat(messages, _tools)

                if not response.tool_calls:
                    final_answer = response.content
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": response.content,
                        "tool_calls": response.tool_calls,
                    }
                )
                for tool_call in response.tool_calls:
                    call_result = await session.call_tool(
                        tool_call["function"]["name"],
                        arguments=json.loads(tool_call["function"]["arguments"]),
                    )
                    called_tools.append(tool_call["function"]["name"])
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": call_result.content,
                        }
                    )
            return AssistantRunResult(
                final_answer=final_answer,
                discovered_tools=discovered_tools,
                called_tools=called_tools,
                steps_used=step + 1,
            )


# ==========================================
# 3. 验收测试主循环（开箱即用）
# ==========================================


async def main() -> None:
    print("=" * 80)
    print("【Day 21 实战】：ISP 研究助手 + 最小可运行 MCP Server（第 3 周里程碑）")
    print("=" * 80)

    server_path = str(Path(__file__).with_name("isp_mcp_server.py"))

    # ------------------------------------------
    # 测试 1 & 2：MCP Server 封装 + stdio 工具发现与调用
    # ------------------------------------------
    print("\n🔍 【测试 1 & 2：MCP Server 协议握手、工具发现与调用】")
    tools, raw_output = await discover_and_call_mcp_tool(
        server_script=server_path,
        tool_name="search_isp_knowledge",
        arguments={"query": "Halo", "module": "FGF", "top_k": 2},
    )
    tool_names = [t.name for t in tools]
    assert "search_isp_knowledge" in tool_names, f"未发现目标工具，当前: {tool_names}"
    target_spec = next(t for t in tools if t.name == "search_isp_knowledge")
    assert "query" in target_spec.input_schema.get(
        "properties", {}
    ), f"input_schema 缺少 query 字段: {target_spec.input_schema}"

    parsed_output = json.loads(raw_output)
    assert parsed_output["ok"] is True and parsed_output["count"] >= 1
    assert parsed_output["results"][0]["module"] == "FGF"
    print(
        f"✅ 关卡 1 & 2 通过：跨进程发现工具 {tool_names}，命中 {parsed_output['count']} 条 FGF 知识"
    )

    # ------------------------------------------
    # 测试 3：ISP 研究助手端到端闭环
    # ------------------------------------------
    print("\n" + "=" * 80)
    print("🔍 【测试 3：ISP 研究助手 + MCP 端到端闭环】")
    llm = ScriptedResearchLLM()
    res = await run_isp_research_assistant(
        llm=llm,
        user_query="为什么 FGF 模块容易在强边缘产生 Halo 光晕？怎么调参？",
        server_script=server_path,
        max_steps=4,
    )
    assert "search_isp_knowledge" in res.discovered_tools
    assert "search_isp_knowledge" in res.called_tools
    assert res.steps_used == 2
    assert "FGF" in res.final_answer and "guide_radius" in res.final_answer
    print(
        f"✅ 关卡 3 通过：研究助手 {res.steps_used} 步完成跨进程 MCP 调用并输出研究结论"
    )

    print("\n" + "=" * 80)
    print(
        "🎉 [PASSED]: Day 21 关卡全通！第 3 周里程碑（ISP 研究助手 + MCP Server）圆满收官！"
    )
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(main())


# region 🙈 官方参考实现（建议卡壳20分钟或写完后再展开对照）
# async def discover_and_call_mcp_tool(
#     server_script: str,
#     tool_name: str,
#     arguments: Dict[str, Any],
# ) -> Tuple[List[MCPToolSpec], str]:
#     server_params = StdioServerParameters(
#         command=sys.executable,
#         args=[server_script],
#     )
#     async with stdio_client(server_params) as (read_stream, write_stream):
#         async with ClientSession(read_stream, write_stream) as session:
#             await session.initialize()
#             list_resp = await session.list_tools()
#             discovered = [
#                 MCPToolSpec(
#                     name=t.name,
#                     description=t.description or "",
#                     input_schema=t.inputSchema or {},
#                 )
#                 for t in list_resp.tools
#             ]
#             call_resp = await session.call_tool(tool_name, arguments=arguments)
#             texts = [
#                 getattr(c, "text", str(c))
#                 for c in call_resp.content
#                 if getattr(c, "text", None) is not None
#             ]
#             return discovered, "\n".join(texts)
#
#
# async def run_isp_research_assistant(
#     llm: Any,
#     user_query: str,
#     server_script: str,
#     max_steps: int = 4,
# ) -> AssistantRunResult:
#     server_params = StdioServerParameters(
#         command=sys.executable,
#         args=[server_script],
#     )
#     async with stdio_client(server_params) as (read_stream, write_stream):
#         async with ClientSession(read_stream, write_stream) as session:
#             await session.initialize()
#             list_resp = await session.list_tools()
#             discovered_names = [t.name for t in list_resp.tools]
#             openai_tools = [
#                 {
#                     "type": "function",
#                     "function": {
#                         "name": t.name,
#                         "description": t.description or "",
#                         "parameters": t.inputSchema or {"type": "object", "properties": {}},
#                     },
#                 }
#                 for t in list_resp.tools
#             ]
#
#             messages: List[Dict[str, Any]] = [
#                 {"role": "system", "content": "你是专业的 ISP 算法研究助手，善用 MCP 工具检索依据。"},
#                 {"role": "user", "content": user_query},
#             ]
#             called_tools: List[str] = []
#             steps_used = 0
#
#             while steps_used < max_steps:
#                 steps_used += 1
#                 resp = llm.chat(messages, openai_tools)
#                 if not resp.tool_calls:
#                     return AssistantRunResult(
#                         final_answer=resp.content,
#                         discovered_tools=discovered_names,
#                         called_tools=called_tools,
#                         steps_used=steps_used,
#                     )
#
#                 messages.append(
#                     {
#                         "role": "assistant",
#                         "content": resp.content,
#                         "tool_calls": resp.tool_calls,
#                     }
#                 )
#                 for tc in resp.tool_calls:
#                     fn = tc["function"]
#                     t_name = fn["name"]
#                     t_args = json.loads(fn.get("arguments", "{}"))
#                     called_tools.append(t_name)
#                     call_resp = await session.call_tool(t_name, arguments=t_args)
#                     output_text = "\n".join(
#                         getattr(c, "text", str(c))
#                         for c in call_resp.content
#                         if getattr(c, "text", None) is not None
#                     )
#                     messages.append(
#                         {
#                             "role": "tool",
#                             "tool_call_id": tc["id"],
#                             "content": output_text,
#                         }
#                     )
#
#             return AssistantRunResult(
#                 final_answer="达到最大步数限制，未能完成研究总结。",
#                 discovered_tools=discovered_names,
#                 called_tools=called_tools,
#                 steps_used=steps_used,
#             )
# endregion
