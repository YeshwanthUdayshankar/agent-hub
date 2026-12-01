#!/usr/bin/env python3
"""Provider-agnostic CLI-as-Agent tool-calling runner for Agent Hub.

Zero third-party dependencies (Python 3 stdlib only) so it executes cleanly inside
`bwrap --unshare-net` and automatically routes HTTPS calls through `HTTPS_PROXY`
(Agent Hub's allowlist proxy) while supporting:
  - OpenAI / OpenRouter / Ollama / vLLM / LM Studio (`openai`, `openrouter`, `openai-compat`)
  - Anthropic Messages API (`anthropic`)
  - Google Gemini `generateContent` API (`gemini`)

Emits Agent Hub `stream-json` events so Activity & Chat, token usage, multi-turn
`awaiting_input` resume, OS Interactions, Data Shared, Artifacts, and Git Diff all work
natively.

Usage:
    python3 cli_agent_runner.py --spec <spec.json> [--resume-message <user_reply>]
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MAX_CLI_OUTPUT_CHARS = 8000
MAX_FILE_READ_CHARS = 16000
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".pytest_cache", ".ruff_cache"}


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _safe_rel_path(work_dir: Path, raw: str) -> Path:
    candidate = (work_dir / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
    try:
        candidate.relative_to(work_dir)
    except ValueError as exc:
        raise ValueError(f"Path escapes target workspace: {raw!r}") from exc
    return candidate


def _build_tool_defs(spec: dict[str, Any]) -> list[dict[str, Any]]:
    allowed_clis: dict[str, Any] = spec.get("allowed_clis") or {}
    cli_names = list(allowed_clis.keys())
    primary_cli = spec.get("primary_cli_name") or (cli_names[0] if cli_names else "cli")
    allow_edits = bool(spec.get("allow_edits", True))

    cli_desc = (
        f"Run an allowed local CLI tool via discrete argv (no shell). "
        f"Allowed tools: {', '.join(cli_names)}. Defaults to '{primary_cli}'."
    )
    run_cli_props: dict[str, Any] = {
        "args": {
            "type": "array",
            "items": {"type": "string"},
            "description": "List of discrete CLI arguments (do not include the binary name itself).",
        }
    }
    if len(cli_names) > 1:
        run_cli_props["cli_name"] = {
            "type": "string",
            "enum": cli_names,
            "description": f"Which allowed CLI binary to invoke (default: '{primary_cli}').",
        }

    tools: list[dict[str, Any]] = [
        {
            "name": "run_cli",
            "description": cli_desc,
            "parameters": {
                "type": "object",
                "properties": run_cli_props,
                "required": ["args"],
            },
        },
        {
            "name": "list_files",
            "description": "List files inside the target repository worktree.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subdir": {"type": "string", "description": "Optional relative subdirectory (default '.')."},
                    "pattern": {"type": "string", "description": "Optional glob pattern, e.g. '*.py'."},
                },
            },
        },
        {
            "name": "read_file",
            "description": "Read a text file inside the target repository worktree.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path in the worktree."},
                    "start_line": {"type": "integer", "description": "Optional 1-based start line."},
                    "end_line": {"type": "integer", "description": "Optional 1-based end line."},
                },
                "required": ["path"],
            },
        },
        {
            "name": "write_artifact",
            "description": "Write a report or deliverable file into Agent Hub's run artifact directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Filename (e.g. 'summary.md' or 'report.json')."},
                    "content": {"type": "string", "description": "Full text content to write."},
                },
                "required": ["filename", "content"],
            },
        },
        {
            "name": "ask_user",
            "description": "Pause execution and ask the user a clarifying question or request approval before proceeding.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Concise question for the user."},
                },
                "required": ["question"],
            },
        },
    ]

    if allow_edits:
        tools.extend(
            [
                {
                    "name": "patch_file",
                    "description": "Replace an exact text snippet inside a file in the isolated Git worktree.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Relative file path in the worktree."},
                            "old_text": {"type": "string", "description": "Exact existing text to replace."},
                            "new_text": {"type": "string", "description": "Replacement text."},
                        },
                        "required": ["path", "old_text", "new_text"],
                    },
                },
                {
                    "name": "write_file",
                    "description": "Create or overwrite a text file inside the isolated Git worktree.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Relative file path in the worktree."},
                            "content": {"type": "string", "description": "Full file contents."},
                        },
                        "required": ["path", "content"],
                    },
                },
            ]
        )

    if spec.get("goal_campaign_id"):
        tools.append(
            {
                "name": "record_fact",
                "description": (
                    "Record a concise, verified fact, finding, or blocker into the Goal Orchestrator's "
                    "Knowledge Graph so the Planner and sibling Workers can act on it."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "anchor": {
                            "type": "string",
                            "description": "Exploration anchor (e.g. 'repo:app', 'file:src/main.py', 'check:ruff').",
                        },
                        "kind": {
                            "type": "string",
                            "enum": ["verified_fact", "finding", "artifact", "blocker", "hypothesis"],
                            "description": "Fact category.",
                        },
                        "title": {"type": "string", "description": "Short 1-line summary."},
                        "detail": {"type": "string", "description": "Evidence or concrete details."},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                    "required": ["anchor", "kind", "title", "detail"],
                },
            }
        )

    if spec.get("traces_dir"):
        tools.append(
            {
                "name": "search_sibling_traces",
                "description": (
                    "Search raw execution logs of sibling Workers in this Goal campaign to learn how "
                    "previous steps solved errors, flags, or repo quirks without duplicating work."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Case-insensitive substring to search for."},
                        "intent_id": {"type": "string", "description": "Optional sibling intent ID filter."},
                    },
                    "required": ["query"],
                },
            }
        )

    return tools


def _execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    spec: dict[str, Any],
    work_dir: Path,
    artifact_dir: Path,
    state_dir: Path,
    failed_cmd_counts: dict[str, int],
) -> tuple[str, bool, str | None]:
    """Execute one tool call. Returns (output_text, is_error, ask_user_question_or_none)."""
    allow_edits = bool(spec.get("allow_edits", True))
    allowed_clis: dict[str, dict[str, Any]] = spec.get("allowed_clis") or {}
    primary_cli = spec.get("primary_cli_name") or (next(iter(allowed_clis.keys()), ""))

    try:
        if name == "run_cli":
            cli_name = str(args.get("cli_name") or primary_cli)
            if cli_name not in allowed_clis:
                return (
                    f"Blocked: CLI '{cli_name}' is not in the allowed CLI list ({', '.join(allowed_clis.keys())}).",
                    True,
                    None,
                )
            cli_entry = allowed_clis[cli_name]
            exe = str(cli_entry["executable"])
            base_args = [str(a) for a in (cli_entry.get("base_args") or [])]
            cli_cwd = str(cli_entry.get("cwd") or work_dir)
            raw_args = args.get("args")
            if not isinstance(raw_args, list):
                return "Error: 'args' must be a list of strings.", True, None
            extra_args = [str(a) for a in raw_args]
            # Substitute {{target_repo}} / {{artifact_dir}} convenience placeholders if present
            argv = [
                tok.replace("{{target_repo}}", str(work_dir)).replace("{{artifact_dir}}", str(artifact_dir))
                for tok in [exe, *base_args, *extra_args]
            ]
            cmd_sig = json.dumps(argv)
            if failed_cmd_counts.get(cmd_sig, 0) >= 2:
                return (
                    "Loop guard: this exact CLI command already failed twice. Try different arguments, "
                    "inspect files first, or ask the user.",
                    True,
                    None,
                )
            proc = subprocess.run(
                argv,
                cwd=cli_cwd,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=120,
                check=False,
            )
            stdout = (proc.stdout or "")[-MAX_CLI_OUTPUT_CHARS:]
            stderr = (proc.stderr or "")[-MAX_CLI_OUTPUT_CHARS:]
            if proc.returncode != 0:
                failed_cmd_counts[cmd_sig] = failed_cmd_counts.get(cmd_sig, 0) + 1
            out_parts = [f"exit_code={proc.returncode}"]
            if stdout.strip():
                out_parts.append(f"--- stdout ---\n{stdout.strip()}")
            if stderr.strip():
                out_parts.append(f"--- stderr ---\n{stderr.strip()}")
            if not stdout.strip() and not stderr.strip():
                out_parts.append("(no output)")
            return "\n".join(out_parts), False, None

        if name == "list_files":
            subdir = str(args.get("subdir") or ".")
            pattern = str(args.get("pattern") or "")
            base = _safe_rel_path(work_dir, subdir)
            if not base.is_dir():
                return f"Directory not found: {subdir}", True, None
            matches: list[str] = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                dp = Path(dirpath)
                for fn in sorted(filenames):
                    rel = (dp / fn).relative_to(work_dir).as_posix()
                    if pattern and not (fnmatch.fnmatch(fn, pattern) or fnmatch.fnmatch(rel, pattern)):
                        continue
                    matches.append(rel)
                    if len(matches) >= 250:
                        break
                if len(matches) >= 250:
                    break
            return ("\n".join(matches) if matches else "(no matching files)"), False, None

        if name == "read_file":
            rel = str(args.get("path") or "")
            target = _safe_rel_path(work_dir, rel)
            if not target.is_file():
                return f"File not found: {rel}", True, None
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            start = max(1, int(args.get("start_line") or 1))
            end = int(args.get("end_line") or len(lines))
            sliced = lines[start - 1 : min(end, len(lines))]
            numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(sliced, start=start))
            if len(numbered) > MAX_FILE_READ_CHARS:
                numbered = numbered[:MAX_FILE_READ_CHARS] + "\n... [truncated]"
            return numbered or "(empty file)", False, None

        if name == "patch_file":
            if not allow_edits:
                return "Blocked: repository edits are disabled (read-only analysis mode).", True, None
            rel = str(args.get("path") or "")
            old_text = str(args.get("old_text") or "")
            new_text = str(args.get("new_text") or "")
            target = _safe_rel_path(work_dir, rel)
            if not target.is_file():
                return f"File not found: {rel}", True, None
            content = target.read_text(encoding="utf-8", errors="replace")
            if old_text not in content:
                return f"old_text not found in {rel}. Read the file first to verify exact text.", True, None
            updated = content.replace(old_text, new_text, 1)
            target.write_text(updated, encoding="utf-8")
            return f"Patched {rel} successfully.", False, None

        if name == "write_file":
            if not allow_edits:
                return "Blocked: repository edits are disabled (read-only analysis mode).", True, None
            rel = str(args.get("path") or "")
            content = str(args.get("content") or "")
            target = _safe_rel_path(work_dir, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return f"Wrote {len(content)} chars to {rel}.", False, None

        if name == "write_artifact":
            fname = str(args.get("filename") or "").strip().lstrip("/")
            if not fname or ".." in Path(fname).parts:
                return f"Invalid artifact filename: {fname!r}", True, None
            dest = (artifact_dir / fname).resolve()
            dest.relative_to(artifact_dir.resolve())
            dest.parent.mkdir(parents=True, exist_ok=True)
            content = str(args.get("content") or "")
            dest.write_text(content, encoding="utf-8")
            return f"Saved artifact '{fname}' ({len(content)} chars).", False, None

        if name == "record_fact":
            fact_entry = {
                "anchor": str(args.get("anchor") or "repo:default")[:160],
                "kind": str(args.get("kind") or "verified_fact"),
                "title": str(args.get("title") or "Recorded fact")[:240],
                "detail": str(args.get("detail") or "")[:2000],
                "confidence": str(args.get("confidence") or "high"),
            }
            facts_file = state_dir / "recorded_facts.jsonl"
            with facts_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(fact_entry, ensure_ascii=False) + "\n")
            return f"Recorded fact [{fact_entry['kind']}] on {fact_entry['anchor']}: {fact_entry['title']}", False, None

        if name == "search_sibling_traces":
            tdir_raw = spec.get("traces_dir")
            if not tdir_raw:
                return "No sibling trace directory available for this run.", False, None
            tdir = Path(str(tdir_raw))
            if not tdir.is_dir():
                return "No sibling traces recorded yet.", False, None
            q = str(args.get("query") or "").strip().lower()
            if not q:
                return "Query cannot be empty.", True, None
            intent_filter = str(args.get("intent_id") or "").strip()
            hits: list[str] = []
            for p in sorted(tdir.glob("*.log")):
                if intent_filter and intent_filter not in p.name:
                    continue
                try:
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                for idx, ln in enumerate(lines, start=1):
                    if q in ln.lower():
                        ctx_start = max(0, idx - 2)
                        ctx_end = min(len(lines), idx + 2)
                        excerpt = "\n".join(f"  L{j + 1}: {lines[j][:220]}" for j in range(ctx_start, ctx_end))
                        hits.append(f"[{p.name} @ L{idx}]\n{excerpt}")
                        if len(hits) >= 12:
                            break
                if len(hits) >= 12:
                    break
            if not hits:
                return f"No matches for '{q}' in sibling traces.", False, None
            return ("\n\n".join(hits))[:4000], False, None

        if name == "ask_user":
            q = str(args.get("question") or "Please confirm how you would like me to proceed.").strip()
            return "Paused for user input.", False, q

        return f"Unknown tool: {name}", True, None
    except subprocess.TimeoutExpired:
        return "CLI command timed out after 120 seconds.", True, None
    except Exception as exc:
        return f"Tool error ({name}): {exc}", True, None


# ---------------------------------------------------------------------------
# Provider-agnostic HTTP clients (OpenAI-compat, Anthropic, Gemini)
# ---------------------------------------------------------------------------


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float = 90.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"LLM API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM API connection failed ({url}): {exc.reason}") from exc


def _call_openai_compat(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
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

    oai_tools = [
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
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = _http_post_json(
        base_url,
        {"model": model, "messages": oai_msgs, "tools": oai_tools, "tool_choice": "auto"},
        headers,
    )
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
    u = data.get("usage") or {}
    usage = {
        "input_tokens": int(u.get("prompt_tokens") or 0),
        "output_tokens": int(u.get("completion_tokens") or 0),
        "total_tokens": int(u.get("total_tokens") or ((u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0))),
    }
    return text, parsed_calls, usage


def _call_anthropic(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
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
                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]})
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

    ant_tools = [
        {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
        for t in tools
    ]
    headers = {"anthropic-version": "2023-06-01"}
    if api_key:
        headers["x-api-key"] = api_key
    data = _http_post_json(
        base_url,
        {
            "model": model,
            "max_tokens": 4096,
            "system": system_prompt,
            "messages": ant_msgs,
            "tools": ant_tools,
        },
        headers,
    )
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


def _call_gemini(
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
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
    data = _http_post_json(
        url,
        {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "tools": [{"functionDeclarations": tools}],
        },
        headers,
    )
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


def _call_llm(
    *,
    provider: str,
    base_url: str,
    model: str,
    api_key: str | None,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    if provider == "anthropic":
        return _call_anthropic(
            base_url=base_url,
            model=model,
            api_key=api_key,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
        )
    if provider == "gemini":
        return _call_gemini(
            base_url=base_url,
            model=model,
            api_key=api_key,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
        )
    return _call_openai_compat(
        base_url=base_url,
        model=model,
        api_key=api_key,
        system_prompt=system_prompt,
        messages=messages,
        tools=tools,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--resume-message", default=None)
    args = parser.parse_args()

    spec_path = Path(args.spec).resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    state_dir = spec_path.parent
    conv_path = state_dir / "conversation.json"

    work_dir = Path(spec["work_dir"]).resolve()
    artifact_dir = Path(spec["artifact_dir"]).resolve()
    session_id = str(spec["session_id"])
    provider = str(spec["provider"])
    base_url = str(spec["base_url"])
    model = str(spec["model"])
    env_var = spec.get("env_var")
    max_steps = int(spec.get("max_steps") or 10)
    system_prompt = str(spec["system_prompt"])

    tools = _build_tool_defs(spec)
    tool_names = [t["name"] for t in tools]

    _emit(
        {
            "event": "init",
            "conversation_id": session_id,
            "init": {
                "cwd": str(work_dir),
                "model": f"{provider}:{model}",
                "permission_mode": "sandbox-edits" if spec.get("allow_edits", True) else "read-only",
                "tools": tool_names,
            },
        }
    )

    if args.resume_message and conv_path.is_file():
        saved = json.loads(conv_path.read_text(encoding="utf-8"))
        messages: list[dict[str, Any]] = list(saved.get("messages") or [])
        step_idx = int(saved.get("step_idx") or 0)
        total_in = int(saved.get("total_in") or 0)
        total_out = int(saved.get("total_out") or 0)
        # If the previous turn ended on an ask_user tool call, resolve that tool call with the user's answer
        pending_ask_id = saved.get("pending_ask_id")
        if pending_ask_id:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": pending_ask_id,
                    "name": "ask_user",
                    "content": f"User reply: {args.resume_message}",
                    "is_error": False,
                }
            )
        else:
            messages.append({"role": "user", "content": args.resume_message})
    else:
        messages = [{"role": "user", "content": str(spec["goal_prompt"])}]
        step_idx = 0
        total_in = 0
        total_out = 0

    t0 = time.monotonic()
    failed_cmd_counts: dict[str, int] = {}
    final_response = ""
    pending_ask_id: str | None = None

    brain_candidates: list[dict[str, Any]] = [
        {
            "id": str(spec.get("brain_id") or f"{provider}:{model}"),
            "provider": provider,
            "base_url": base_url,
            "model": model,
            "env_var": env_var,
        }
    ]
    for fb in spec.get("fallback_brains") or []:
        if isinstance(fb, dict) and fb.get("base_url") and fb.get("provider"):
            brain_candidates.append(fb)
    active_brain_idx = 0

    try:
        for _step in range(max_steps):
            last_err: Exception | None = None
            text = ""
            tool_calls: list[dict[str, Any]] = []
            usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            while active_brain_idx < len(brain_candidates):
                bc = brain_candidates[active_brain_idx]
                bc_key = os.environ.get(str(bc["env_var"])) if bc.get("env_var") else None
                try:
                    text, tool_calls, usage = _call_llm(
                        provider=str(bc["provider"]),
                        base_url=str(bc["base_url"]),
                        model=str(bc["model"]),
                        api_key=bc_key,
                        system_prompt=system_prompt,
                        messages=messages,
                        tools=tools,
                    )
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    err_s = str(exc)
                    is_failover = any(
                        tok in err_s
                        for tok in ("HTTP 429", "HTTP 401", "HTTP 403", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "connection failed", "timed out")
                    )
                    if is_failover and active_brain_idx + 1 < len(brain_candidates):
                        nxt = brain_candidates[active_brain_idx + 1]
                        print(
                            f"[agent-hub failover] Brain {bc.get('id')} failed ({err_s[:160]}); switching to {nxt.get('id')}",
                            file=sys.stderr,
                            flush=True,
                        )
                        active_brain_idx += 1
                        continue
                    raise
            if last_err is not None:
                raise last_err
            total_in += usage["input_tokens"]
            total_out += usage["output_tokens"]

            messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})

            if not tool_calls:
                step_idx += 1
                final_response = text or "Completed."
                _emit(
                    {
                        "event": "step_update",
                        "step_update": {
                            "conversation_id": session_id,
                            "step_index": step_idx,
                            "state": "DONE",
                            "step_type": "agent_response",
                            "text_delta": final_response,
                            "duration_seconds": round(time.monotonic() - t0, 2),
                            "usage": {
                                "input_tokens": usage["input_tokens"],
                                "output_tokens": usage["output_tokens"],
                                "total_tokens": usage["total_tokens"],
                            },
                        },
                    }
                )
                break

            if text.strip():
                step_idx += 1
                _emit(
                    {
                        "event": "step_update",
                        "step_update": {
                            "conversation_id": session_id,
                            "step_index": step_idx,
                            "state": "DONE",
                            "step_type": "agent_response",
                            "text_delta": text.strip(),
                            "usage": {
                                "input_tokens": usage["input_tokens"],
                                "output_tokens": usage["output_tokens"],
                                "total_tokens": usage["total_tokens"],
                            },
                        },
                    }
                )

            paused_for_user = False
            for tc in tool_calls:
                step_idx += 1
                t_call_start = time.monotonic()
                _emit(
                    {
                        "event": "step_update",
                        "step_update": {
                            "conversation_id": session_id,
                            "step_index": step_idx,
                            "state": "ACTIVE",
                            "step_type": "tool",
                            "tool_name": tc["name"],
                            "tool_info": {"name": tc["name"], "parameters": tc["arguments"]},
                        },
                    }
                )
                out_text, is_err, ask_q = _execute_tool(
                    tc["name"],
                    tc["arguments"],
                    spec=spec,
                    work_dir=work_dir,
                    artifact_dir=artifact_dir,
                    state_dir=state_dir,
                    failed_cmd_counts=failed_cmd_counts,
                )
                _emit(
                    {
                        "event": "step_update",
                        "step_update": {
                            "conversation_id": session_id,
                            "step_index": step_idx,
                            "state": "ERROR" if is_err else "DONE",
                            "step_type": "tool",
                            "tool_name": tc["name"],
                            "duration_seconds": round(time.monotonic() - t_call_start, 2),
                            "tool_info": {"name": tc["name"], "output": out_text[:3000]},
                        },
                    }
                )
                if ask_q is not None:
                    pending_ask_id = tc["id"]
                    final_response = ask_q
                    step_idx += 1
                    _emit(
                        {
                            "event": "step_update",
                            "step_update": {
                                "conversation_id": session_id,
                                "step_index": step_idx,
                                "state": "DONE",
                                "step_type": "agent_response",
                                "text_delta": ask_q,
                            },
                        }
                    )
                    paused_for_user = True
                    break

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tc["name"],
                        "content": out_text,
                        "is_error": is_err,
                    }
                )

            if paused_for_user:
                break
        else:
            final_response = (
                f"Reached maximum step limit ({max_steps} steps). Review progress above or reply to continue."
            )
            step_idx += 1
            _emit(
                {
                    "event": "step_update",
                    "step_update": {
                        "conversation_id": session_id,
                        "step_index": step_idx,
                        "state": "DONE",
                        "step_type": "agent_response",
                        "text_delta": final_response,
                    },
                }
            )

        conv_path.write_text(
            json.dumps(
                {
                    "session_id": session_id,
                    "step_idx": step_idx,
                    "total_in": total_in,
                    "total_out": total_out,
                    "pending_ask_id": pending_ask_id,
                    "messages": messages,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        _emit(
            {
                "event": "result",
                "result": {
                    "conversation_id": session_id,
                    "status": "SUCCESS",
                    "response": final_response,
                    "duration_seconds": round(time.monotonic() - t0, 2),
                    "num_turns": 1,
                    "usage": {
                        "input_tokens": total_in,
                        "output_tokens": total_out,
                        "total_tokens": total_in + total_out,
                    },
                },
            }
        )
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        _emit(
            {
                "event": "result",
                "result": {
                    "conversation_id": session_id,
                    "status": "ERROR",
                    "response": str(exc),
                    "duration_seconds": round(time.monotonic() - t0, 2),
                },
            }
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
