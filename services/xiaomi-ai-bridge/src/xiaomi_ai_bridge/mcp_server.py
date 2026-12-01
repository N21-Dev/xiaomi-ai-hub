"""把家庭中枢的 AI 助手能力暴露为 MCP 服务器。

设计要点：

1. **不重写工具逻辑**。所有工具定义和执行都转发给 `Bridge`——
   与音箱、面板、模型网关走的是同一套代码。以后新增工具（只要挂在
   Bridge 的工具列表里）会自动出现在 MCP 中，无需改这里。

2. **保留参数约束**。MCP SDK 从函数签名推导 JSON Schema，所以按上游
   schema 的原始类型生成签名（`device: str = None` 而不是 `device=None`），
   这样 enum 与必填性不会在转换中丢失。

3. **冷启动**。Bridge 构造时会构建 MIoT 目录与各数据源，但**不连接音箱、
   不启动轮询**。MCP 服务器只在首次调用工具时构建一次。

4. **按需启用**。健康/天气/搜索受 `*_TOOLS_ENABLED` 开关控制，
   需在容器环境里开启（见 .env.integrations）。

启动：
    python -m xiaomi_ai_bridge.mcp_server

环境变量：
    MCP_TRANSPORT       stdio | streamable-http（默认 stdio）
    MCP_HTTP_HOST       默认 0.0.0.0
    MCP_HTTP_PORT       默认 8765
    MCP_TOOL_TIMEOUT    单次工具调用超时秒数，默认 60
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from .bridge import Bridge
from .config import Settings
from .state import RuntimeStatus

LOGGER = logging.getLogger(__name__)

SERVER_NAME = "xiaomi-home-hub"

# JSON Schema type -> Python 注解。用字面量类型才能让 SDK 保留 enum / 必填性。
_PY_TYPE = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
}


class AssistantToolProvider:
    """复用 Bridge 的工具注册与分发。"""

    def __init__(self, bridge: Bridge) -> None:
        self.bridge = bridge
        self._specs: list[dict[str, Any]] = []
        self.reload()

    def reload(self) -> None:
        bridge = self.bridge
        weather = getattr(bridge, "weather", None)
        websearch = getattr(bridge, "websearch", None)
        self._specs = [
            *bridge.home.tool_definitions(),
            *bridge.hub.tool_definitions(),
            *bridge.health_source.tool_definitions(),
            *bridge.infrared.tool_definitions(),
            *(weather.tool_definitions() if weather is not None else []),
            *(websearch.tool_definitions() if websearch is not None else []),
            *bridge.automation_tool_definitions(),
        ]
        LOGGER.info(
            "已加载 %d 个工具: %s",
            len(self._specs),
            [s["function"]["name"] for s in self._specs],
        )

    @property
    def specs(self) -> list[dict[str, Any]]:
        return self._specs

    async def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        bridge = self.bridge
        from .automation import AUTOMATION_TOOL_NAME
        from .health_source import HEALTH_TOOL_NAME
        from .hub_data import HUB_TOOL_NAME
        from .miot_tools import TOOL_NAME
        from .weather_source import LOCATION_TOOL_NAME, WEATHER_TOOL_NAME
        from .web_search import WEB_SEARCH_TOOL_NAME

        weather = getattr(bridge, "weather", None)
        websearch = getattr(bridge, "websearch", None)

        if name == AUTOMATION_TOOL_NAME:
            return await bridge.execute_automation_tool(arguments)
        if name == HEALTH_TOOL_NAME:
            return await bridge.health_source.execute(name, arguments)
        if name == HUB_TOOL_NAME:
            return await bridge.hub.execute(name, arguments)
        if name == TOOL_NAME:
            return await bridge.home.execute(name, arguments)
        if name in {LOCATION_TOOL_NAME, WEATHER_TOOL_NAME}:
            if weather is None:
                return {"ok": False, "error": "定位和天气工具未注册"}
            return await weather.execute(name, arguments)
        if name == WEB_SEARCH_TOOL_NAME:
            if websearch is None:
                return {"ok": False, "error": "网页搜索工具未注册"}
            return await websearch.execute(name, arguments)
        infrared = bridge.infrared
        if name in {d["function"]["name"] for d in infrared.tool_definitions()}:
            return await infrared.execute_tool(name, arguments)
        return {"ok": False, "error": f"工具未注册: {name}"}


def _make_handler(provider: AssistantToolProvider, name: str, parameters: dict[str, Any]):
    """按上游 JSON Schema 生成签名匹配的异步函数。

    必填参数用 `x: T`，可选参数用 `x: T | None = None`，
    这样 MCP SDK 推导出的工具 schema 与上游保持一致（含 enum）。
    """
    properties = parameters.get("properties") or {}
    required = set(parameters.get("required") or [])
    lines: list[str] = []
    for key, spec in properties.items():
        py_type = _PY_TYPE.get(str(spec.get("type") or "string"), "str")
        if key in required:
            lines.append(f"{key}: {py_type}")
        else:
            lines.append(f"{key}: {py_type} | None = None")

    sig = ", ".join(lines)
    call_args = ", ".join(f'"{k}": {k}' for k in properties)

    namespace: dict[str, Any] = {
        "_provider": provider,
        "_name": name,
        "_json": json,
        "_asyncio": asyncio,
        "_os": os,
    }
    body = (
        f"async def _handler({sig}):\n"
        f"    args = {{{call_args}}}\n"
        "    args = {k: v for k, v in args.items() if v is not None}\n"
        "    try:\n"
        "        result = await _asyncio.wait_for(\n"
        "            _provider.execute(_name, args),\n"
        '            timeout=float(_os.getenv("MCP_TOOL_TIMEOUT", "60")),\n'
        "        )\n"
        "    except _asyncio.TimeoutError:\n"
        '        result = {"ok": False, "error": f"工具 {_name} 超时"}\n'
        "    except Exception as exc:\n"
        '        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}\n'
        "    return _json.dumps(result, ensure_ascii=False, default=str)\n"
    )
    exec(compile(body, f"<mcp_tool_{name}>", "exec"), namespace)
    return namespace["_handler"]


def build_server(bridge: Bridge, *, debug: bool = False) -> MCPServer:
    provider = AssistantToolProvider(bridge)
    server = MCPServer(
        name=SERVER_NAME,
        title="家庭中枢",
        description=(
            "小米家庭中枢的 AI 助手能力：控制米家设备、查询健康数据、天气、"
            "中枢传感器状态与自动化任务。与音箱和面板共用同一套工具实现。"
        ),
        instructions=(
            "需要操作家电或查询家庭数据时使用本服务器的工具。"
            "控制类工具返回 outcome：confirmed 才表示生效，unconfirmed 表示已发送但未确认，"
            "不要自动重复写入。数据缺失时如实说明，不要编造读数。"
        ),
        debug=debug,
    )

    for spec in provider.specs:
        fn = spec["function"]
        name = fn["name"]
        description = fn.get("description") or ""
        parameters = fn.get("parameters") or {"type": "object", "properties": {}}
        handler = _make_handler(provider, name, parameters)
        handler.__name__ = name
        handler.__doc__ = description
        tool = server._tool_manager.add_tool(handler, name=name, description=description)
        # 用上游 schema 覆盖 SDK 推导结果，保证 enum / description / 必填性完全一致。
        tool.parameters = parameters
        LOGGER.info("注册 MCP 工具 %s（%d 个参数）", name, len(parameters.get("properties") or {}))

    @server.tool(
        name="refresh_tools",
        description="重新读取设备与数据源，刷新可用工具列表。设备增删后调用。",
    )
    async def refresh_tools() -> str:
        provider.reload()
        return json.dumps(
            {"ok": True, "tools": [s["function"]["name"] for s in provider.specs]},
            ensure_ascii=False,
        )

    return server


async def _amain() -> None:
    settings = Settings.from_env()
    status = RuntimeStatus(ai_configured=settings.ai_configured)
    bridge = Bridge(settings, status)
    server = build_server(bridge)

    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()
    if transport in {"http", "streamable-http", "streamable_http"}:
        host = os.getenv("MCP_HTTP_HOST", "0.0.0.0")
        port = int(os.getenv("MCP_HTTP_PORT", "8765"))
        LOGGER.info("MCP 服务器启动（streamable-http）%s:%s/mcp", host, port)
        await server.run_streamable_http_async(host=host, port=port)
    else:
        LOGGER.info("MCP 服务器启动（stdio）")
        await server.run_stdio_async()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
