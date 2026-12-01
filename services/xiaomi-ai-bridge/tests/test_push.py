"""Web Push 的订阅存储与密钥管理。

这个模块的价值不在"能发出去"（那要靠 Apple/Google 的推送服务），
而在"不把凭证写错地方"：VAPID 私钥与订阅端点都等同于推送凭证，
必须是 600、必须持久化、必须能清理失效订阅。
"""

from __future__ import annotations

import base64
import json
import stat
import tempfile
import unittest
from pathlib import Path

from xiaomi_ai_bridge.push import MAX_SUBSCRIPTIONS, PushService

SUBSCRIPTION = {
    "endpoint": "https://web.push.apple.com/abc123",
    "keys": {"p256dh": "BNc...public", "auth": "auth-secret"},
}


class VapidKeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_key_survives_restart(self) -> None:
        first = PushService(self.dir).public_key()
        second = PushService(self.dir).public_key()
        self.assertEqual(first, second, "换密钥会让所有已订阅设备失效")

    def test_public_key_is_uncompressed_point(self) -> None:
        key = PushService(self.dir).public_key()
        raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
        self.assertEqual(len(raw), 65, "P-256 未压缩点应为 65 字节")
        self.assertEqual(raw[0], 4, "首字节必须是 0x04（未压缩标记）")

    def test_private_key_file_is_owner_only(self) -> None:
        service = PushService(self.dir)
        service.public_key()
        path = self.dir / "push" / "vapid.json"
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_private_key_never_leaks_through_public_api(self) -> None:
        service = PushService(self.dir)
        public = service.public_key()
        self.assertNotIn("PRIVATE", public)
        stored = json.loads((self.dir / "push" / "vapid.json").read_text())
        self.assertIn("PRIVATE KEY", stored["private_key"])


class SubscriptionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.service = PushService(self.dir)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_accepts_valid_subscription(self) -> None:
        self.assertEqual(self.service.subscribe(SUBSCRIPTION, "主屏 App"), 1)
        self.assertEqual(self.service.count(), 1)

    def test_rejects_plain_http_endpoint(self) -> None:
        broken = dict(SUBSCRIPTION, endpoint="http://insecure.example/push")
        with self.assertRaises(ValueError):
            self.service.subscribe(broken)

    def test_rejects_missing_keys(self) -> None:
        with self.assertRaises(ValueError):
            self.service.subscribe({"endpoint": SUBSCRIPTION["endpoint"], "keys": {}})
        with self.assertRaises(ValueError):
            self.service.subscribe({"endpoint": SUBSCRIPTION["endpoint"]})

    def test_same_endpoint_replaces_instead_of_duplicating(self) -> None:
        self.service.subscribe(SUBSCRIPTION, "第一次")
        self.service.subscribe(dict(SUBSCRIPTION, keys={"p256dh": "new", "auth": "new"}), "第二次")
        self.assertEqual(self.service.count(), 1, "同一设备重复订阅不该变成两条")
        items = json.loads((self.dir / "push" / "subscriptions.json").read_text())["items"]
        self.assertEqual(items[0]["keys"]["p256dh"], "new")

    def test_unsubscribe_removes_only_that_endpoint(self) -> None:
        self.service.subscribe(SUBSCRIPTION)
        other = dict(SUBSCRIPTION, endpoint="https://web.push.apple.com/xyz")
        self.service.subscribe(other)
        self.assertTrue(self.service.unsubscribe(SUBSCRIPTION["endpoint"]))
        self.assertEqual(self.service.count(), 1)
        self.assertFalse(self.service.unsubscribe("https://not.there/x"))

    def test_caps_subscription_count(self) -> None:
        for index in range(MAX_SUBSCRIPTIONS + 4):
            self.service.subscribe(dict(
                SUBSCRIPTION,
                endpoint=f"https://web.push.apple.com/{index}",
            ))
        self.assertEqual(self.service.count(), MAX_SUBSCRIPTIONS, "失效订阅不能无限堆积")

    def test_subscription_file_is_owner_only(self) -> None:
        self.service.subscribe(SUBSCRIPTION)
        path = self.dir / "push" / "subscriptions.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_corrupt_file_degrades_to_empty(self) -> None:
        path = self.dir / "push" / "subscriptions.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{ not json", encoding="utf-8")
        self.assertEqual(self.service.count(), 0, "坏文件不该让服务起不来")


class SendTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.service = PushService(self.dir)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_send_without_subscribers_reports_clearly(self) -> None:
        result = self.service.send("标题", "正文")
        self.assertFalse(result["ok"])
        self.assertEqual(result["sent"], 0)
        self.assertIn("订阅", result["error"])

    def test_send_never_raises_on_delivery_failure(self) -> None:
        self.service.subscribe(SUBSCRIPTION)
        # 端点指向不存在的主机，发送必然失败；这里只要求不抛异常、如实计数
        result = self.service.send("标题", "正文")
        self.assertIn("sent", result)
        self.assertIn("failed", result)
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
