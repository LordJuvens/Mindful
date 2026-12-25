"""Only Mindful's own window may use the API. Run: python tests/test_local_only.py"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.api.app import app  # noqa: E402


def status(headers: dict, path="/openapi.json", method="GET") -> int:
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
             "raw_path": path.encode(), "query_string": b"", "root_path": "", "scheme": "http",
             "server": ("127.0.0.1", 7433), "client": ("127.0.0.1", 5000),
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(app(scope, receive, send))
    return sent[0]["status"]


class LocalOnlyTest(unittest.TestCase):
    def test_own_window(self):
        self.assertEqual(status({"Host": "localhost:7433"}), 200)
        self.assertEqual(status({"Host": "127.0.0.1:7433", "Origin": "http://127.0.0.1:7433", "Sec-Fetch-Site": "same-origin"}), 200)

    def test_other_websites(self):
        for h in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": "http://localhost:3000"}, {"Sec-Fetch-Site": "cross-site"}):
            for path, method in (("/api/memory/summary", "GET"), ("/api/mic/start", "POST"), ("/api/skills/permission", "POST"),
                                 ("/api/curiosity/feedback", "POST")):
                self.assertEqual(status({"Host": "localhost:7433", **h}, path, method), 403, (h, path))

    def test_dns_rebinding(self):
        self.assertEqual(status({"Host": "evil.example:7433"}, "/api/state"), 403)


if __name__ == "__main__":
    unittest.main()
