#!/usr/bin/env python3
"""A small client for the agent door of AutoCAN (standard library only). See README.md in this folder."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request


class AutoCAN:
    def __init__(self, token: str, url: str = "http://127.0.0.1:8742"):
        self.token, self.url = token, url.rstrip("/")

    def _request(self, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:                     # a refusal has a readable reason in it
            try:
                d = json.load(e)
            except ValueError:
                d = {}
            raise RuntimeError(d.get("error") or d.get("content") or f"HTTP {e.code}") from None

    def tools(self) -> list[dict]:
        return self._request("/api/agent/tools")["tools"]

    def call(self, tool: str, args: dict | None = None, why: str = "") -> dict:
        """The result of one tool; `proposal` is set when the human has to approve it first."""
        return self._request("/api/agent/call", {"tool": tool, "args": args or {}, **({"rationale": why} if why else {})})


def main(argv: list[str]) -> int:
    token = os.environ.get("AUTOCAN_AGENT_TOKEN", "")
    if not token:
        print("Set AUTOCAN_AGENT_TOKEN to a key from Settings, Agents.", file=sys.stderr)
        return 2
    car = AutoCAN(token, os.environ.get("AUTOCAN_URL", "http://127.0.0.1:8742"))
    try:
        if not argv:
            for t in car.tools():
                print(f"{'yes' if t['allowed_now'] else 'no ':3} {t['name']}")
        elif argv[0] == "--watch":
            while True:
                print(json.dumps([car.call("get_signals", {"filter": n})["data"] for n in argv[1:]], ensure_ascii=False), flush=True)
                time.sleep(1)
        else:
            print(json.dumps(car.call(argv[0], json.loads(argv[1]) if argv[1:] else {})["data"], ensure_ascii=False, indent=1))
    except (RuntimeError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
