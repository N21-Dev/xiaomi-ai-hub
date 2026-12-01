"""Web Push：把通知推到已经装到主屏的手机。

iOS 16.4 起支持 Web Push，但有三个硬条件，代码处处受它们约束：

1. **必须是 HTTPS**，且页面已「添加到主屏幕」。局域网 http 下连 service worker
   都没有，推送自然不成立——所以这个模块只在隧道打通后才真正有用。
2. 授权必须由用户手势触发（`Notification.requestPermission()`），不能自动弹。
3. 订阅端点在 Apple 的服务器上。**密钥对与订阅列表只存本机**，
   发出去的内容端到端加密，Apple 也解不开。

依赖缺失（没装 pywebpush）时整个模块降级为「不可用」，不影响服务启动。
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

try:  # 依赖是可选的：缺了只是没有推送
    from pywebpush import WebPushException, webpush
except Exception:  # pragma: no cover - 仅环境缺依赖时走到
    WebPushException = Exception  # type: ignore[assignment]
    webpush = None  # type: ignore[assignment]

# VAPID 的 sub 必须是一个 mailto: 或 https: 的联系方式，Apple 不校验可达性
VAPID_SUBJECT = "https://hub.example.com"
MAX_SUBSCRIPTIONS = 16


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class PushService:
    """订阅存储与发送。线程安全靠一把锁 —— 订阅数量很少，不值得上数据库。"""

    def __init__(self, state_dir: Path | None) -> None:
        self.dir = (Path(state_dir) if state_dir else Path(".")) / "push"
        self._lock = threading.Lock()
        self._vapid: dict[str, str] | None = None

    # ------------------------------------------------------------ 基础

    @property
    def available(self) -> bool:
        return webpush is not None

    def _write(self, name: str, payload: Any) -> None:
        """原子写 + 600：订阅端点等同于一条推送凭证，不能让同机其他用户读。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        target = self.dir / name
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.chmod(0o600)
        os.replace(temp, target)

    def _read(self, name: str) -> Any:
        path = self.dir / name
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # ------------------------------------------------------------ VAPID

    def keys(self) -> dict[str, str]:
        """首次调用时生成密钥对并落盘，之后一直复用（换密钥会让所有旧订阅失效）。"""
        with self._lock:
            if self._vapid is not None:
                return self._vapid
            stored = self._read("vapid.json")
            if isinstance(stored, dict) and stored.get("private_key") and stored.get("public_key"):
                self._vapid = {
                    "private_key": stored["private_key"],
                    "public_key": stored["public_key"],
                }
                return self._vapid

            private_key = ec.generate_private_key(ec.SECP256R1())
            private_pem = private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            ).decode()
            public_raw = private_key.public_key().public_bytes(
                encoding=serialization.Encoding.X962,
                format=serialization.PublicFormat.UncompressedPoint,
            )
            self._vapid = {"private_key": private_pem, "public_key": _b64url(public_raw)}
            self._write("vapid.json", self._vapid)
            return self._vapid

    def public_key(self) -> str:
        return self.keys()["public_key"]

    # ------------------------------------------------------------ 订阅

    def _items(self) -> list[dict[str, Any]]:
        stored = self._read("subscriptions.json")
        items = stored.get("items") if isinstance(stored, dict) else None
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def count(self) -> int:
        return len(self._items())

    def subscribe(self, subscription: dict[str, Any], label: str = "") -> int:
        endpoint = str(subscription.get("endpoint") or "").strip()
        keys = subscription.get("keys") or {}
        if not endpoint.startswith("https://"):
            raise ValueError("订阅地址无效")
        if not isinstance(keys, dict) or not keys.get("p256dh") or not keys.get("auth"):
            raise ValueError("订阅缺少密钥")

        with self._lock:
            items = [item for item in self._items() if item.get("endpoint") != endpoint]
            items.append({
                "endpoint": endpoint,
                "keys": {"p256dh": str(keys["p256dh"]), "auth": str(keys["auth"])},
                "label": (label or "").strip()[:40],
                "created_at": int(time.time()),
            })
            # 只保留最近的若干条，避免失效订阅无限堆积
            items = items[-MAX_SUBSCRIPTIONS:]
            self._write("subscriptions.json", {"items": items})
            return len(items)

    def unsubscribe(self, endpoint: str) -> bool:
        with self._lock:
            items = self._items()
            kept = [item for item in items if item.get("endpoint") != endpoint]
            if len(kept) == len(items):
                return False
            self._write("subscriptions.json", {"items": kept})
            return True

    def _drop(self, endpoints: set[str]) -> None:
        if not endpoints:
            return
        with self._lock:
            kept = [item for item in self._items() if item.get("endpoint") not in endpoints]
            self._write("subscriptions.json", {"items": kept})

    # ------------------------------------------------------------ 发送

    def _deliver(self, item: dict[str, Any], payload: dict[str, Any]) -> tuple[bool, bool]:
        """返回 (是否成功, 订阅是否已失效)。"""
        try:
            webpush(
                subscription_info={"endpoint": item["endpoint"], "keys": item["keys"]},
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=self.keys()["private_key"],
                vapid_claims={"sub": VAPID_SUBJECT},
                ttl=600,
            )
            return True, False
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            # 404/410 是设备撤销了订阅（卸载了 PWA、清了数据），应当清理
            return False, status in (404, 410)
        except Exception:
            return False, False

    def send(self, title: str, body: str, url: str = "/", tag: str = "hub") -> dict[str, Any]:
        """同步发送。调用方在异步环境里请用 to_thread 包一层。"""
        if not self.available:
            return {"ok": False, "sent": 0, "failed": 0, "error": "未安装推送依赖"}
        items = self._items()
        if not items:
            return {"ok": False, "sent": 0, "failed": 0, "error": "还没有订阅的设备"}

        payload = {"title": title, "body": body, "url": url, "tag": tag}
        sent = 0
        failed = 0
        stale: set[str] = set()
        for item in items:
            ok, gone = self._deliver(item, payload)
            if ok:
                sent += 1
            else:
                failed += 1
                if gone:
                    stale.add(item["endpoint"])
        self._drop(stale)
        return {"ok": sent > 0, "sent": sent, "failed": failed, "removed": len(stale)}
