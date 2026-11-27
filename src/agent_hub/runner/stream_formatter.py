from __future__ import annotations

import json
from typing import Any

MAX_PARAM_CHARS = 400
MAX_OUTPUT_CHARS = 6000


def _compact_json(value: Any, limit: int = MAX_PARAM_CHARS) -> str:
    try:
        rendered = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    except Exception:
        rendered = str(value)
    if len(rendered) > limit:
        return rendered[:limit] + f"... ({len(rendered)} chars)"
    return rendered


def _truncate_block(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    cleaned = text.replace("\r\n", "\n").rstrip("\n")
    if len(cleaned) <= limit:
        return cleaned
    omitted = len(cleaned) - limit
    return f"{cleaned[:limit]}\n... [{omitted} chars truncated]"


def _indent_block(text: str, prefix: str = "  │ ") -> str:
    lines = _truncate_block(text).splitlines()
    return "\n".join(f"{prefix}{line}" for line in lines)


def _format_usage(usage: dict[str, Any] | None) -> str:
    if not isinstance(usage, dict):
        return ""
    parts: list[str] = []
    if usage.get("input_tokens") is not None:
        parts.append(f"in={usage['input_tokens']}")
    if usage.get("output_tokens") is not None:
        parts.append(f"out={usage['output_tokens']}")
    if usage.get("thinking_tokens"):
        parts.append(f"think={usage['thinking_tokens']}")
    if usage.get("cache_read_tokens"):
        parts.append(f"cache={usage['cache_read_tokens']}")
    if usage.get("total_tokens") is not None:
        parts.append(f"total={usage['total_tokens']}")
    return " ".join(parts)


def format_stream_json_line(raw_line: str) -> str | None:
    """Format a single NDJSON line from coding CLIs (agy, gemini, claude).

    Returns:
        - A formatted string (ending in '\\n') if recognized as a CLI stream event
        - "" (empty string) to suppress redundant/no-op events (e.g. echoed user_input)
        - None if the line is not a recognized stream-json event (caller emits verbatim)
    """
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith("{") or not stripped.endswith("}"):
        return None
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None

    # --- 1. Antigravity CLI (`agy --output-format stream-json`) ---
    if "event" in obj and isinstance(obj.get("event"), str):
        ev = obj["event"]
        if ev == "init":
            init = obj.get("init") or {}
            conv = obj.get("conversation_id") or init.get("conversation_id") or ""
            perm = init.get("permission_mode") or "default"
            cwd = init.get("cwd") or ""
            tools = init.get("tools") or []
            model = init.get("model")
            parts = [f"conversation={conv}" if conv else None]
            if model:
                parts.append(f"model={model}")
            parts.append(f"permission_mode={perm}")
            if cwd:
                parts.append(f"cwd={cwd}")
            if isinstance(tools, list) and tools:
                parts.append(f"tools={len(tools)}")
            meta = " · ".join(p for p in parts if p)
            return f"[session] {meta}\n"

        if ev == "step_update":
            su = obj.get("step_update") or {}
            step_type = str(su.get("step_type") or "")
            state = str(su.get("state") or "")
            idx = su.get("step_index")
            idx_tag = f"#{idx}" if idx is not None else ""
            dur = su.get("duration_seconds")
            dur_str = f"{dur:.2f}s" if isinstance(dur, (int, float)) else ""

            if step_type == "user_input":
                return ""

            out_lines: list[str] = []

            if step_type == "tool":
                tinfo = su.get("tool_info") or {}
                tname = su.get("tool_name") or tinfo.get("name") or "tool"
                params = tinfo.get("parameters") or tinfo.get("arguments")
                if state in ("ACTIVE", "RUNNING", "PENDING", ""):
                    p_str = f" {_compact_json(params)}" if params else ""
                    out_lines.append(f"[tool {idx_tag} ▶] {tname}{p_str}")
                else:
                    is_err = state.upper() in ("ERROR", "FAILED", "DENIED", "CANCELLED") or bool(
                        tinfo.get("error") or su.get("error")
                    )
                    icon = "✗" if is_err else "✓"
                    meta = ", ".join(p for p in (state, dur_str) if p)
                    out_lines.append(f"[tool {idx_tag} {icon}] {tname} ({meta})")
                    err_val = tinfo.get("error") or su.get("error")
                    if err_val:
                        out_lines.append(f"[error] {err_val}")
                    output_val = tinfo.get("output")
                    if isinstance(output_val, str) and output_val.strip():
                        out_lines.append(_indent_block(output_val))
                    elif output_val is not None and not isinstance(output_val, str):
                        out_lines.append(_indent_block(_compact_json(output_val, MAX_OUTPUT_CHARS)))
                return ("\n".join(out_lines) + "\n") if out_lines else ""

            if step_type == "agent_response":
                thinking = su.get("thinking_delta") or su.get("thinking")
                if isinstance(thinking, str) and thinking.strip():
                    out_lines.append(f"[thinking] {thinking.strip()}")
                delta = su.get("text_delta") or su.get("text")
                if isinstance(delta, str) and delta:
                    out_lines.append(delta.rstrip("\n"))
                usage_str = _format_usage(su.get("usage"))
                if usage_str and state == "DONE":
                    tail = f" ({dur_str})" if dur_str else ""
                    out_lines.append(f"[usage {idx_tag}] {usage_str}{tail}")
                err_val = su.get("error") or su.get("error_message")
                if err_val:
                    out_lines.append(f"[error] {err_val}")
                return ("\n".join(out_lines) + "\n") if out_lines else ""

            # Generic agy step_update (e.g., error / permission / subagent / planner)
            err_val = su.get("error") or su.get("error_message")
            if err_val:
                out_lines.append(f"[error] step {idx_tag} ({step_type}/{state}): {err_val}")
            elif step_type:
                detail = su.get("message") or su.get("text_delta") or ""
                extra = f": {detail}" if detail else ""
                out_lines.append(f"[step {idx_tag}] {step_type} ({state}){extra}")
            return ("\n".join(out_lines) + "\n") if out_lines else ""

        if ev == "result":
            res = obj.get("result") or {}
            status = str(res.get("status") or "DONE")
            dur = res.get("duration_seconds")
            dur_str = f"duration={dur:.2f}s" if isinstance(dur, (int, float)) else ""
            turns = res.get("num_turns")
            turns_str = f"turns={turns}" if turns is not None else ""
            usage_str = _format_usage(res.get("usage"))
            parts = [f"status={status}", turns_str, dur_str, f"tokens: {usage_str}" if usage_str else ""]
            summary = " · ".join(p for p in parts if p)
            lines = [f"[result] {summary}"]
            err_val = res.get("error") or obj.get("error")
            if err_val:
                lines.append(f"[error] {err_val}")
            elif status.upper() not in ("SUCCESS", "OK", "DONE"):
                resp = res.get("response")
                if isinstance(resp, str) and resp.strip():
                    lines.append(f"[error] {resp.strip()}")
            return "\n".join(lines) + "\n"

        if ev == "error":
            err_val = obj.get("error") or obj.get("message") or _compact_json(obj)
            return f"[error] {err_val}\n"

    # --- 2. Claude Code & Gemini CLI (`"type": ...`) ---
    ev_type = obj.get("type")
    if isinstance(ev_type, str):
        # Claude Code: system / assistant / user / result
        if ev_type == "system":
            subtype = obj.get("subtype") or ""
            if subtype == "init":
                parts = [
                    f"model={obj['model']}" if obj.get("model") else "",
                    f"session={obj['session_id']}" if obj.get("session_id") else "",
                    f"permission_mode={obj['permissionMode']}" if obj.get("permissionMode") else "",
                    f"cwd={obj['cwd']}" if obj.get("cwd") else "",
                ]
                meta = " · ".join(p for p in parts if p)
                return f"[session] {meta}\n" if meta else ""
            msg = obj.get("message") or subtype
            return f"[session] {msg}\n" if msg else ""

        if ev_type == "assistant" and isinstance(obj.get("message"), dict):
            content = obj["message"].get("content")
            lines = []
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "thinking" and block.get("thinking"):
                        lines.append(f"[thinking] {str(block['thinking']).strip()}")
                    elif btype == "text" and block.get("text"):
                        lines.append(str(block["text"]).rstrip("\n"))
                    elif btype == "tool_use":
                        name = block.get("name") or "tool"
                        inp = block.get("input")
                        lines.append(f"[tool ▶] {name} {_compact_json(inp)}")
            elif isinstance(content, str) and content:
                lines.append(content.rstrip("\n"))
            usage_str = _format_usage(obj["message"].get("usage"))
            if usage_str:
                lines.append(f"[usage] {usage_str}")
            return ("\n".join(lines) + "\n") if lines else ""

        if ev_type == "user" and isinstance(obj.get("message"), dict):
            content = obj["message"].get("content")
            lines = []
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        is_err = bool(block.get("is_error"))
                        icon = "✗" if is_err else "✓"
                        state = "ERROR" if is_err else "DONE"
                        tid = str(block.get("tool_use_id") or "")[:12]
                        lines.append(f"[tool {icon}] result {tid} ({state})")
                        raw_c = block.get("content")
                        if isinstance(raw_c, str) and raw_c.strip():
                            lines.append(f"[error] {raw_c.strip()}" if is_err else _indent_block(raw_c))
                        elif isinstance(raw_c, list):
                            text_parts = [
                                str(p.get("text", "")) for p in raw_c if isinstance(p, dict) and p.get("text")
                            ]
                            joined = "\n".join(text_parts).strip()
                            if joined:
                                lines.append(f"[error] {joined}" if is_err else _indent_block(joined))
            return ("\n".join(lines) + "\n") if lines else ""

        # Gemini CLI: init / message / tool_use / tool_result / error / result
        if ev_type == "init":
            parts = [
                f"model={obj['model']}" if obj.get("model") else "",
                f"session={obj['session_id']}" if obj.get("session_id") else "",
            ]
            meta = " · ".join(p for p in parts if p)
            return f"[session] {meta}\n" if meta else ""

        if ev_type == "message":
            role = obj.get("role")
            text = obj.get("content") or obj.get("text") or ""
            if role == "user":
                return ""
            if isinstance(text, str) and text:
                return text if text.endswith("\n") else text + "\n"
            return ""

        if ev_type == "tool_use":
            name = obj.get("tool_name") or obj.get("name") or "tool"
            params = obj.get("parameters") or obj.get("args") or {}
            return f"[tool ▶] {name} {_compact_json(params)}\n"

        if ev_type == "tool_result":
            name = obj.get("tool_name") or obj.get("name") or obj.get("tool_id") or "tool"
            status = str(obj.get("status") or "done")
            is_err = status.lower() in ("error", "failed") or bool(obj.get("error"))
            icon = "✗" if is_err else "✓"
            lines = [f"[tool {icon}] {name} ({status})"]
            if obj.get("error"):
                lines.append(f"[error] {obj['error']}")
            out = obj.get("output")
            if isinstance(out, str) and out.strip():
                lines.append(_indent_block(out))
            return "\n".join(lines) + "\n"

        if ev_type == "error":
            err_msg = obj.get("message") or obj.get("error") or _compact_json(obj)
            return f"[error] {err_msg}\n"

        if ev_type == "result":
            is_err = bool(obj.get("is_error"))
            status = obj.get("status") or obj.get("subtype") or ("error" if is_err else "success")
            parts = [f"status={status}"]
            if obj.get("num_turns") is not None:
                parts.append(f"turns={obj['num_turns']}")
            if obj.get("duration_ms") is not None:
                parts.append(f"duration={float(obj['duration_ms']) / 1000.0:.2f}s")
            if obj.get("total_cost_usd") is not None:
                parts.append(f"cost=${float(obj['total_cost_usd']):.4f}")
            usage_str = _format_usage(obj.get("usage") or obj.get("stats"))
            if usage_str:
                parts.append(f"tokens: {usage_str}")
            lines = [f"[result] {' · '.join(parts)}"]
            if is_err or str(status).lower() in ("error", "failed"):
                detail = obj.get("error") or obj.get("result")
                if detail:
                    lines.append(f"[error] {detail}")
            return "\n".join(lines) + "\n"

    return None


class StreamOutputFormatter:
    """Line-buffered incremental formatter for coding CLI stream-json output.

    Non-JSON lines (stderr errors, tracebacks, plain stdout) are preserved verbatim.
    """

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, text: str) -> str:
        if not text:
            return ""
        self._buf += text
        out_parts: list[str] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            out_parts.append(self._process_line(line + "\n"))
        return "".join(out_parts)

    def flush(self) -> str:
        if not self._buf:
            return ""
        rem = self._buf
        self._buf = ""
        return self._process_line(rem)

    def _process_line(self, line_with_nl: str) -> str:
        formatted = format_stream_json_line(line_with_nl)
        if formatted is None:
            return line_with_nl
        return formatted
