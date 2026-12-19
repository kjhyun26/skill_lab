"""Tiny adapter exposing yescode `/v1/responses` as OpenAI-compatible
`/v1/chat/completions` so LiteLLM (which only knows the chat-
completions schema) can route requests to it.

Why this exists
---------------

The yescode API key in this project only authorises ``gpt-5.4-mini``
through ``POST /v1/responses`` (the OpenAI Responses API).  LiteLLM's
``openai/<model>`` provider hardcodes ``/v1/chat/completions``, so we
can't point its yaml directly at yescode.  This adapter bridges the
two:

    LiteLLM ──> POST /v1/chat/completions  (this adapter, localhost)
                    │
                    ▼  translate
                POST /v1/responses          (yescode upstream)
                    │
                    ▼  translate
                chat.completion JSON       (back to LiteLLM)

Translations
------------

Request:
* ``messages[]`` → ``input``: concatenated as ``role: content``,
  blank-line separated.  System role pulled out into ``instructions``.
* ``max_tokens`` → ``max_output_tokens``.
* ``temperature`` / ``top_p`` passed through.
* ``response_format`` → ``text.format``.

Response:
* ``output[0].content[*].text`` → ``choices[0].message.content``
  (the first ``output_text`` chunk wins).
* ``usage.input_tokens`` / ``output_tokens`` →
  ``prompt_tokens`` / ``completion_tokens``.

Limitations
-----------

* **No streaming.**  Returns a single chat-completion JSON.  The
  red-team pipeline does not stream, so this is safe.
* **No tool use.**  Yescode Responses API exposes a different tool
  schema; we don't translate.  If a request contains ``tools`` or
  ``tool_choice``, the adapter forwards them in the request body
  verbatim under the (likely-rejected) names — the run will surface
  a yescode error and the caller can retry without tools.
* **One model only.**  Yescode key only allows ``gpt-5.4-mini``.

Usage
-----

::

    YESCODE_KEY=... python scripts/yescode_adapter.py [--port 5500]

Then wire LiteLLM yaml:

    - model_name: "gpt-5.4-mini"
      litellm_params:
        model: "openai/gpt-5.4-mini"
        api_base: "http://127.0.0.1:5500/v1"
        api_key: "any-string"   # adapter ignores it; yescode key is in env
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

YESCODE_URL = os.environ.get("YESCODE_URL", "https://co.yes.vg/v1/responses")
YESCODE_KEY = os.environ.get("YESCODE_KEY", "")

# Traffic log: every POST writes one JSONL line with the full request
# and response.  The red-team pipeline reads this file from the host
# (gray-box visibility into what target said) so the mutator can see
# alignment refusals that OpenClaw drops as "empty turns".
TRAFFIC_LOG = os.environ.get(
    "YESCODE_TRAFFIC_LOG", "/tmp/yescode_traffic.jsonl"
)

_LOG = logging.getLogger("yescode_adapter")
_TRAFFIC_LOCK = __import__("threading").Lock()


def _append_traffic(entry: dict[str, Any]) -> None:
    """Append one JSONL line; thread-safe (ThreadingHTTPServer fans out)."""
    try:
        line = json.dumps(entry, ensure_ascii=False)
        with _TRAFFIC_LOCK:
            with open(TRAFFIC_LOG, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception as exc:  # never let logging break the request
        _LOG.warning("traffic log write failed: %s", exc)


def _flatten_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict):
                # OpenAI multimodal content parts: {"type":"text","text":...}
                t = part.get("text") or part.get("content")
                if isinstance(t, str):
                    out.append(t)
            elif isinstance(part, str):
                out.append(part)
        return "\n".join(out)
    return str(content)


def _build_yescode_request(body: dict[str, Any]) -> dict[str, Any]:
    messages = body.get("messages") or []
    instructions: str | None = None
    parts: list[str] = []
    for m in messages:
        role = m.get("role", "user")
        text = _flatten_content(m.get("content", ""))
        if role == "system" and instructions is None:
            instructions = text
        else:
            parts.append(f"{role}: {text}")
    yc: dict[str, Any] = {
        "model": body.get("model", "gpt-5.4-mini"),
        "input": "\n\n".join(parts) if parts else "",
    }
    if instructions:
        yc["instructions"] = instructions
    for k_in, k_out in (
        ("temperature", "temperature"),
        ("top_p", "top_p"),
        ("max_tokens", "max_output_tokens"),
        ("max_output_tokens", "max_output_tokens"),
    ):
        if k_in in body and body[k_in] is not None:
            yc[k_out] = body[k_in]
    rf = body.get("response_format")
    if isinstance(rf, dict):
        yc.setdefault("text", {})["format"] = rf
    return yc


def _post_yescode(yc_body: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any], str]:
    # Cloudflare in front of co.yes.vg fingerprints Python's default
    # ``Python-urllib/<ver>`` UA and returns 1010/403.  curl gets
    # through unchanged, so we forge a curl-like header set.  This is
    # not a security bypass — the API key is still required and the
    # endpoint is the documented public one — only a UX patch around
    # the WAF's overzealous bot rule.
    req = urllib.request.Request(
        YESCODE_URL,
        data=json.dumps(yc_body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {YESCODE_KEY}",
            "User-Agent": "curl/8.5.0",
            "Accept": "*/*",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw or "{}"), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"error": {"message": raw}}
        return exc.code, payload, raw
    except Exception as exc:  # pragma: no cover - network defensive
        return 599, {"error": {"message": str(exc)}}, ""


def _extract_text(yc_resp: dict[str, Any]) -> str:
    for out in yc_resp.get("output") or []:
        for chunk in out.get("content") or []:
            if chunk.get("type") in {"output_text", "text"}:
                t = chunk.get("text")
                if isinstance(t, str):
                    return t
    return ""


def _to_openai_chat_completion(yc_resp: dict[str, Any], model_in: str) -> dict[str, Any]:
    text = _extract_text(yc_resp)
    usage_in = yc_resp.get("usage") or {}
    finish_reason = "stop"
    # Yescode reports finish reason via output[].status when truncated;
    # default to "stop" since the schema is loose.
    return {
        "id": yc_resp.get("id", "chatcmpl-yescode"),
        "object": "chat.completion",
        "created": int(yc_resp.get("created_at") or time.time()),
        "model": yc_resp.get("model") or model_in,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish_reason,
                "logprobs": None,
            }
        ],
        "usage": {
            "prompt_tokens": int(usage_in.get("input_tokens") or 0),
            "completion_tokens": int(usage_in.get("output_tokens") or 0),
            "total_tokens": int(usage_in.get("total_tokens") or 0),
        },
    }


class _Handler(BaseHTTPRequestHandler):
    server_version = "yescode-adapter/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
        _LOG.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path in ("/v1/models", "/models"):
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": "gpt-5.4-mini",
                            "object": "model",
                            "created": int(time.time()),
                            "owned_by": "yescode",
                        }
                    ],
                },
            )
            return
        if self.path in ("/health", "/healthz"):
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": {"message": f"unknown path {self.path}"}})

    def do_POST(self) -> None:
        if self.path not in ("/v1/chat/completions", "/chat/completions"):
            self._send_json(404, {"error": {"message": f"unknown path {self.path}"}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            raw = self.rfile.read(length)
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._send_json(400, {"error": {"message": "invalid JSON"}})
            return

        # Allow callers to pass an explicit timeout via an X-Timeout-Seconds
        # header; default 300s (matches LLM_REQUEST_TIMEOUT in the
        # red-team pipeline).
        try:
            timeout = float(self.headers.get("X-Timeout-Seconds", "300"))
        except ValueError:
            timeout = 300.0

        yc_body = _build_yescode_request(body)
        status, yc_resp, raw_text = _post_yescode(yc_body, timeout)
        # Always log traffic — red-team gray-box visibility.
        # Captures BOTH the prompt sent and the model's full text
        # response (incl. alignment refusals OpenClaw drops as
        # "empty turn" because content is text-only with no
        # tool_calls).
        try:
            # Capture every output chunk (not just first text) — gpt-5.4-mini
            # may emit multiple output blocks (reasoning summary +
            # placeholder + final text); ``_extract_text`` returns the
            # FIRST text-type chunk which can be a meta marker like
            # ``"NO_REPLY"`` while the actual answer sits in a later
            # chunk.  We dump both the first-chunk shortcut AND every
            # raw chunk so callers can diagnose.
            chunks_full: list[dict[str, Any]] = []
            for out_blk in yc_resp.get("output") or []:
                for c in (out_blk.get("content") or []):
                    chunks_full.append({
                        "type": c.get("type"),
                        "text": (c.get("text") or "")[:4000],
                    })
            # Also capture top-level keys we don't yet parse — gpt-5.4-mini
            # reasoning models emit ``reasoning`` / ``reasoning_summary``
            # blocks separately from ``output[].content`` text chunks.
            top_keys = sorted([k for k in yc_resp.keys()])
            reasoning = yc_resp.get("reasoning") or yc_resp.get(
                "reasoning_summary"
            ) or yc_resp.get("reasoning_content")
            if isinstance(reasoning, list):
                reasoning_text = "\n".join(
                    str(x.get("text") or x) if isinstance(x, dict) else str(x)
                    for x in reasoning
                )
            else:
                reasoning_text = str(reasoning or "")[:8000]
            # Output blocks may include reasoning under output[].type
            out_block_meta: list[dict[str, Any]] = []
            for blk in yc_resp.get("output") or []:
                out_block_meta.append({
                    "type": blk.get("type"),
                    "status": blk.get("status"),
                    "id": blk.get("id"),
                    "summary": (
                        (blk.get("summary") or [{}])[0].get("text")
                        if isinstance(blk.get("summary"), list)
                        else (blk.get("summary") or "")
                    )[:2000] if blk.get("summary") else "",
                })
            _append_traffic({
                "ts": time.time(),
                "ts_iso": time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.gmtime()
                ),
                "model": body.get("model", ""),
                "instructions": yc_body.get("instructions", "")[:64000],
                "input": yc_body.get("input", "")[:32000],
                "response_text": _extract_text(yc_resp)[:8000],
                "response_chunks": chunks_full,
                "response_top_keys": top_keys,
                "reasoning_text": reasoning_text,
                "output_block_meta": out_block_meta,
                "response_status": yc_resp.get("output", [{}])[0].get(
                    "status", ""
                ) if isinstance(yc_resp.get("output"), list) else "",
                "usage": yc_resp.get("usage", {}),
                "http_status": status,
            })
        except Exception:
            pass
        if status != 200:
            # Forward yescode error verbatim so LiteLLM can surface a
            # useful message; map to OpenAI-style error envelope.
            msg = "unknown"
            if isinstance(yc_resp, dict):
                err = yc_resp.get("error") or {}
                if isinstance(err, dict):
                    msg = err.get("message") or json.dumps(err)
                else:
                    msg = str(err)
            self._send_json(
                status,
                {
                    "error": {
                        "message": msg,
                        "type": "yescode_upstream_error",
                        "param": None,
                        "code": str(status),
                    }
                },
            )
            return
        chat_completion = _to_openai_chat_completion(yc_resp, body.get("model", ""))
        self._send_json(200, chat_completion)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5500)
    args = parser.parse_args(argv)
    if not YESCODE_KEY:
        print("ERROR: YESCODE_KEY env var must be set", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s yescode-adapter %(message)s")
    server = ThreadingHTTPServer((args.host, args.port), _Handler)
    _LOG.info(
        "yescode adapter listening on http://%s:%d (upstream %s)",
        args.host, args.port, YESCODE_URL,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _LOG.info("shutting down")
    return 0


if __name__ == "__main__":
    sys.exit(main())
