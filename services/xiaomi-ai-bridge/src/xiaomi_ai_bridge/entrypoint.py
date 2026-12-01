"""容器入口：同时运行主服务与 MCP 服务器。

主进程（bridge）退出时整个容器退出；MCP 服务器是附属进程，
它崩溃不影响语音与面板，只会在日志里报错并等待下次重启。

用信号转发保证 `docker stop` 能让两个进程都正常收尾。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

BRIDGE_CMD = [sys.executable, "-m", "xiaomi_ai_bridge"]
MCP_CMD = [sys.executable, "-m", "xiaomi_ai_bridge.mcp_server"]

_children: list[subprocess.Popen] = []
_stopping = False


def _forward(signum: int, _frame) -> None:
    global _stopping
    _stopping = True
    for proc in _children:
        if proc.poll() is None:
            try:
                proc.send_signal(signum)
            except ProcessLookupError:
                pass


def main() -> int:
    signal.signal(signal.SIGTERM, _forward)
    signal.signal(signal.SIGINT, _forward)

    bridge = subprocess.Popen(BRIDGE_CMD)
    _children.append(bridge)

    mcp = subprocess.Popen(MCP_CMD)
    _children.append(mcp)

    exit_code = 0
    while True:
        bridge_rc = bridge.poll()
        if bridge_rc is not None:
            # 主服务退出即视为容器应退出
            exit_code = bridge_rc
            print(f"[entrypoint] bridge exited rc={bridge_rc}", flush=True)
            break

        mcp_rc = mcp.poll()
        if mcp_rc is not None:
            if not _stopping:
                print(f"[entrypoint] MCP server exited rc={mcp_rc}, restarting in 10s", flush=True)
                time.sleep(10)
                if _stopping:
                    break
                mcp = subprocess.Popen(MCP_CMD)
                _children[-1] = mcp

        time.sleep(1)

    _stopping = True
    for proc in _children:
        if proc.poll() is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
    for proc in _children:
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
