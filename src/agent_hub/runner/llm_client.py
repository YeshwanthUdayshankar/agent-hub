"""Shared stdlib-only LLM HTTP client for OpenAI-compatible, Anthropic, and Gemini APIs.

Kept strictly stdlib-only so it can be imported both by the host FastAPI process
(e.g. `goal_planner.py`) and by standalone sandboxed workers (`cli_agent_runner.py`)
running inside bubblewrap without third-party dependencies.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

_RATE_LIMIT_HOOK: Callable[[dict[str, Any]], None] | None = None


def set_rate_limit_hook(hook: Callable[[dict[str, Any]], None] | None) -> None:
    """Register an optional host-side callback invoked when LLM API responses include
    rate-limit headers or HTTP 429 cooldown signals."""
    global _RATE_LIMIT_HOOK
    _RATE_LIMIT_HOOK = hook


def _infer_brain_id_from_url(url: str) -> str | None:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if "anthropic.com" in host:
        return "api:anthropic"
    if "openai.com" in host:
        return "api:openai"
    if "googleapis.com" in host:
        return "api:gemini"
    if "openrouter.ai" in host:
        return "api:openrouter"
    return None


def extract_rate_limit_telemetry(
    url: str,
    headers: dict[str, str],
    *,
    status_code: int = 200,
) -> dict[str, Any] | None:
    """Extract normalized remaining quota percentage & cooldown seconds from standard LLM HTTP headers."""
    brain_id = _infer_brain_id_from_url(url)
    if not brain_id:
        return None
    low = {k.lower(): str(v).strip() for k, v in headers.items() if k and v is not None}

    ratios: list[tuple[float, str]] = []
    for rem_k, lim_k, lbl in (
        ("anthropic-ratelimit-tokens-remaining", "anthropic-ratelimit-tokens-limit", "Anthropic tokens"),
        ("anthropic-ratelimit-requests-remaining", "anthropic-ratelimit-requests-limit", "Anthropic reqs"),
        ("x-ratelimit-remaining-tokens", "x-ratelimit-limit-tokens", "API tokens"),
        ("x-ratelimit-remaining-requests", "x-ratelimit-limit-requests", "API reqs"),
    ):
        if rem_k in low and lim_k in low:
            try:
                rem = float(low[rem_k])
                lim = float(low[lim_k])
                if lim > 0:
                    pct = max(0.0, min(100.0, (rem / lim) * 100.0))
                    ratios.append((pct, f"{lbl}: {int(rem):,}/{int(lim):,}"))
            except ValueError:
                pass

    cooldown_s: float | None = None
    if status_code == 429:
        ra = low.get("retry-after", "")
        try:
            cooldown_s = max(15.0, min(600.0, float(ra))) if ra else 60.0
        except ValueError:
            cooldown_s = 60.0

    if not ratios and cooldown_s is None:
        return None

    reset_at = (
        low.get("anthropic-ratelimit-tokens-reset")
        or low.get("x-ratelimit-reset-tokens")
        or low.get("x-ratelimit-reset-requests")
        or None
    )
    rem_pct: float | None = None
    label = "HTTP 429 rate-limited"
    if ratios:
        rem_pct, label = min(ratios, key=lambda x: x[0])
        rem_pct = round(rem_pct, 1)

    return {
        "brain_id": brain_id,
        "remaining_pct": rem_pct,
        "reset_at": reset_at,
        "label": label,
        "cooldown_seconds": cooldown_s,
    }

_TEXT_TOOL_TAG_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
_FENCED_TOOL_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_text_tool_calls(
    text: str, valid_tool_names: set[str]
) -> tuple[str, list[dict[str, Any]]]:
    """Fallback parser for local OpenAI-compatible models (e.g. Ollama) that emit tool calls inline as JSON."""
    if not text or not valid_tool_names:
        return text, []
    found: list[dict[str, Any]] = []
    cleaned = text

    for pattern in (_TEXT_TOOL_TAG_RE, _FENCED_TOOL_RE):
        for match in pattern.finditer(text):
            raw_json = match.group(1).strip()
            try:
                obj = json.loads(raw_json)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            name = str(obj.get("name") or obj.get("tool") or "").strip()
            if name not in valid_tool_names:
                continue
            args_obj = obj.get("arguments")
            if args_obj is None:
                args_obj = obj.get("parameters") or {}
            if isinstance(args_obj, str):
                try:
                    args_obj = json.loads(args_obj)
                except Exception:
                    args_obj = {}
            if not isinstance(args_obj, dict):
                continue
            found.append(
                {
                    "id": f"text_call_{len(found)}",
                    "name": name,
                    "arguments": args_obj,
                }
            )
            cleaned = cleaned.replace(match.group(0), "").strip()
        if found:
            break
    return cleaned, found


def http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float = 90.0,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if _RATE_LIMIT_HOOK is not None:
                try:
                    telem = extract_rate_limit_telemetry(url, dict(resp.headers.items()), status_code=resp.status)
                    if telem is not None:
                        _RATE_LIMIT_HOOK(telem)
                except Exception:
                    pass
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if _RATE_LIMIT_HOOK is not None and exc.code == 429:
            try:
                hdrs = dict(exc.headers.items()) if exc.headers else {}
                telem = extract_rate_limit_telemetry(url, hdrs, status_code=429)
                if telem is not None:
                    _RATE_LIMIT_HOOK(telem)
            except Exception:
                pass
        err_body = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"LLM API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM API connection failed ({url}): {exc.reason}") from exc


def call_openai_compat(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float | None = None,
    timeout: float = 90.0,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    oai_msgs: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for m in messages:
        role = m["role"]
        if role == "user":
            oai_msgs.append({"role": "user", "content": m["content"]})
        elif role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                entry["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])},
                    }
                    for tc in m["tool_calls"]
                ]
            oai_msgs.append(entry)
        elif role == "tool":
            oai_msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": m["tool_call_id"],
                    "name": m["name"],
                    "content": m["content"],
                }
            )

    payload: dict[str, Any] = {"model": model, "messages": oai_msgs}
    if temperature is not None:
        payload["temperature"] = temperature
    if tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]
        payload["tool_choice"] = "auto"

    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = http_post_json(base_url, payload, headers, timeout=timeout)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"Empty LLM response: {json.dumps(data)[:400]}")
    msg = choices[0].get("message") or {}
    text = str(msg.get("content") or "")
    parsed_calls: list[dict[str, Any]] = []
    for idx, tc in enumerate(msg.get("tool_calls") or []):
        fn = tc.get("function") or {}
        raw_arg = fn.get("arguments") or "{}"
        try:
            arg_obj = json.loads(raw_arg) if isinstance(raw_arg, str) else dict(raw_arg)
        except Exception:
            arg_obj = {}
        parsed_calls.append(
            {
                "id": str(tc.get("id") or f"call_{idx}"),
                "name": str(fn.get("name") or ""),
                "arguments": arg_obj,
            }
        )
    if not parsed_calls and tools and text:
        valid_names = {str(t["name"]) for t in tools if t.get("name")}
        text, parsed_calls = _extract_text_tool_calls(text, valid_names)
    u = data.get("usage") or {}
    in_tok = int(u.get("prompt_tokens") or 0)
    out_tok = int(u.get("completion_tokens") or 0)
    usage = {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": int(u.get("total_tokens") or (in_tok + out_tok)),
    }
    return text, parsed_calls, usage


def call_anthropic(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 4096,
    timeout: float = 90.0,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    ant_msgs: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            ant_msgs.append({"role": "user", "content": m["content"]})
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls") or []:
                blocks.append(
                    {"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]}
                )
            ant_msgs.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        elif role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": m["tool_call_id"],
                "content": m["content"],
                "is_error": bool(m.get("is_error", False)),
            }
            if ant_msgs and ant_msgs[-1]["role"] == "user" and isinstance(ant_msgs[-1]["content"], list):
                ant_msgs[-1]["content"].append(block)
            else:
                ant_msgs.append({"role": "user", "content": [block]})

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_prompt,
        "messages": ant_msgs,
    }
    if tools:
        payload["tools"] = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]

    headers = {"anthropic-version": "2023-06-01"}
    if api_key:
        headers["x-api-key"] = api_key
    data = http_post_json(base_url, payload, headers, timeout=timeout)
    texts: list[str] = []
    parsed_calls: list[dict[str, Any]] = []
    for block in data.get("content") or []:
        btype = block.get("type")
        if btype == "text":
            texts.append(str(block.get("text") or ""))
        elif btype == "tool_use":
            parsed_calls.append(
                {
                    "id": str(block.get("id") or f"call_{len(parsed_calls)}"),
                    "name": str(block.get("name") or ""),
                    "arguments": dict(block.get("input") or {}),
                }
            )
    u = data.get("usage") or {}
    in_tok = int(u.get("input_tokens") or 0)
    out_tok = int(u.get("output_tokens") or 0)
    return "\n".join(texts).strip(), parsed_calls, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
    }


def call_gemini(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    json_mode: bool = False,
    timeout: float = 90.0,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    contents: list[dict[str, Any]] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": m["content"]}]})
        elif role == "assistant":
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for tc in m.get("tool_calls") or []:
                parts.append({"functionCall": {"name": tc["name"], "args": tc["arguments"]}})
            contents.append({"role": "model", "parts": parts or [{"text": ""}]})
        elif role == "tool":
            part = {
                "functionResponse": {
                    "name": m["name"],
                    "response": {"output": m["content"], "is_error": bool(m.get("is_error", False))},
                }
            }
            if contents and contents[-1]["role"] == "user" and any("functionResponse" in p for p in contents[-1]["parts"]):
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})

    url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
    headers: dict[str, str] = {}
    if api_key:
        headers["x-goog-api-key"] = api_key
    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
    }
    if tools:
        payload["tools"] = [{"functionDeclarations": tools}]
    elif json_mode:
        payload["generationConfig"] = {"responseMimeType": "application/json"}

    data = http_post_json(url, payload, headers, timeout=timeout)
    cands = data.get("candidates") or []
    if not cands:
        raise RuntimeError(f"Empty Gemini response: {json.dumps(data)[:400]}")
    parts = (cands[0].get("content") or {}).get("parts") or []
    texts: list[str] = []
    parsed_calls: list[dict[str, Any]] = []
    for idx, p in enumerate(parts):
        if "text" in p:
            texts.append(str(p["text"]))
        elif "functionCall" in p:
            fc = p["functionCall"]
            parsed_calls.append(
                {
                    "id": f"gem_call_{idx}",
                    "name": str(fc.get("name") or ""),
                    "arguments": dict(fc.get("args") or {}),
                }
            )
    u = data.get("usageMetadata") or {}
    in_tok = int(u.get("promptTokenCount") or 0)
    out_tok = int(u.get("candidatesTokenCount") or 0)
    return "\n".join(texts).strip(), parsed_calls, {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": int(u.get("totalTokenCount") or (in_tok + out_tok)),
    }


def call_llm(
    *,
    provider: str,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float | None = None,
    max_tokens: int = 4096,
    json_mode: bool = False,
    timeout: float = 90.0,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    """Unified provider-agnostic LLM entry point."""
    if provider == "anthropic":
        return call_anthropic(
            base_url=base_url,
            model=model,
            api_key=api_key,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    if provider == "gemini":
        return call_gemini(
            base_url=base_url,
            model=model,
            api_key=api_key,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            json_mode=json_mode,
            timeout=timeout,
        )
    return call_openai_compat(
        base_url=base_url,
        model=model,
        api_key=api_key,
        system_prompt=system_prompt,
        messages=messages,
        tools=tools,
        temperature=temperature,
        timeout=timeout,
    )
