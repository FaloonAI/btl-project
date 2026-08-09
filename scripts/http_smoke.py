from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def request(base_url: str, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict]:
    req = Request(base_url.rstrip("/") + path, data=body, headers=headers or {}, method=method)
    try:
        with urlopen(req, timeout=10) as response:
            return response.status, response.read(), dict(response.headers)
    except HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def header(headers: dict, name: str) -> str:
    needle = name.lower()
    for key, value in headers.items():
        if key.lower() == needle:
            return value
    return ""


def json_request(base_url: str, method: str, path: str) -> dict:
    status, body, _ = request(base_url, method, path)
    if status >= 400:
        raise AssertionError(f"{method} {path} returned {status}: {body.decode('utf-8', errors='replace')}")
    return json.loads(body.decode("utf-8"))


def multipart_file(field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = "btl-smoke-boundary"
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    body = b"\r\n".join(
        [
            f"--{boundary}".encode(),
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"'.encode(),
            f"Content-Type: {content_type}".encode(),
            b"",
            content,
            f"--{boundary}--".encode(),
            b"",
        ]
    )
    return body, f"multipart/form-data; boundary={boundary}"


def wait_for_health(base_url: str) -> None:
    last_error = ""
    for _ in range(30):
        try:
            health = json_request(base_url, "GET", "/api/health")
            if health == {"ok": True, "database": "ok"}:
                return
        except (AssertionError, OSError, URLError) as exc:
            last_error = str(exc)
        time.sleep(1)
    raise AssertionError(f"health check did not pass: {last_error}")


def run(base_url: str) -> None:
    wait_for_health(base_url)
    json_request(base_url, "DELETE", "/api/data")

    payload = {
        "name": "Smoke chat",
        "messages": [
            {"id": 1, "type": "message", "date_unixtime": "1704103200", "from": "A", "from_id": "a", "text": "hello"},
            {"id": 2, "type": "message", "date_unixtime": "1704103500", "from": "B", "from_id": "b", "text": [{"type": "plain", "text": "hi"}]},
            {"id": 3, "type": "message", "date_unixtime": "1704103800", "from": "A", "from_id": "a", "text": "", "media_type": "photo"},
        ],
    }
    body, content_type = multipart_file("file", "result.json", json.dumps(payload).encode("utf-8"))
    status, imported_raw, _ = request(base_url, "POST", "/api/chats/import", body, {"Content-Type": content_type})
    if status != 200:
        raise AssertionError(f"import returned {status}: {imported_raw.decode('utf-8', errors='replace')}")
    imported = json.loads(imported_raw.decode("utf-8"))
    chat_id = imported["chat_id"]

    analysis = json_request(base_url, "GET", f"/api/chats/{chat_id}/analysis")
    if analysis["metrics"]["messages_total"] != 3:
        raise AssertionError("analysis did not include all smoke messages")

    preview = json_request(base_url, "GET", f"/api/chats/{chat_id}/llm/payload")
    if preview["text_included"] or "hello" in preview["payload"]:
        raise AssertionError("LLM preview exposed text by default")

    full_preview = json_request(base_url, "GET", f"/api/chats/{chat_id}/llm/payload?{urlencode({'include_text': 'true'})}")
    if "hello" not in full_preview["payload"] or "[photo]" not in full_preview["payload"]:
        raise AssertionError("full LLM preview did not include expected text/media marker")

    status, report, headers = request(base_url, "GET", f"/api/chats/{chat_id}/export.md")
    if status != 200 or not header(headers, "Content-Type").startswith("text/markdown") or "Smoke chat" not in report.decode("utf-8"):
        raise AssertionError("Markdown export smoke check failed")

    status, html_report, headers = request(base_url, "GET", f"/api/chats/{chat_id}/export.html")
    if status != 200 or not header(headers, "Content-Type").startswith("text/html") or "Smoke chat" not in html_report.decode("utf-8"):
        raise AssertionError("HTML export smoke check failed")

    cache = json_request(base_url, "GET", "/api/cache")
    if cache["entries"] < 1:
        raise AssertionError("cache status did not report generated entries")

    json_request(base_url, "DELETE", "/api/data")


def main() -> int:
    parser = argparse.ArgumentParser(description="HTTP smoke test for a running BTL Project instance.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    try:
        run(args.base_url)
    except Exception as exc:
        print(f"smoke failed: {exc}", file=sys.stderr)
        return 1
    print("smoke passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
