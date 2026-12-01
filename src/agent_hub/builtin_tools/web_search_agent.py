#!/usr/bin/env python3
"""Built-in Agent Hub Web Search & Fetch Agent CLI (zero external dependencies)."""
from __future__ import annotations

import argparse
import html
import ipaddress
import json
import os
import re
import socket
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "AgentHub-WebSearchAgent/1.0 (+https://localhost)"


class _DDGParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_url = ""
        self._cur_snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag == "a" and "result__a" in cls:
            self._in_title = True
            self._cur_title = []
            href = attr_map.get("href") or ""
            # Unwrap DuckDuckGo uddg redirect URL if present
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            self._cur_url = qs.get("uddg", [href])[0]
        elif tag in ("a", "div", "span") and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title:
            self._in_title = False
            title = html.unescape("".join(self._cur_title)).strip()
            if title or self._cur_url:
                self.results.append({"title": title, "url": self._cur_url, "snippet": ""})
        elif tag in ("a", "div", "span") and self._in_snippet:
            self._in_snippet = False
            snippet = html.unescape("".join(self._cur_snippet)).strip()
            if self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr"):
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            txt = data.strip()
            if txt:
                self.chunks.append(txt + " ")


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _check_public_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Only http/https URLs are supported, got: {parsed.scheme!r}")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("URL is missing hostname")
    host_l = host.lower().rstrip(".")
    if host_l in ("localhost", "ip6-localhost", "ip6-loopback") or host_l.endswith(".local"):
        raise ValueError(f"Blocked loopback/local host for SSRF safety: {host}")
    # Direct IP literal check before DNS
    try:
        if _is_blocked_ip(host_l):
            raise ValueError(f"Blocked non-public IP address ({host_l}) for SSRF safety")
        return url
    except ValueError as exc:
        if "Blocked non-public IP" in str(exc):
            raise
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        for info in infos:
            addr = str(info[4][0])
            if _is_blocked_ip(addr):
                raise ValueError(f"Blocked non-public IP address ({addr}) for SSRF safety")
    except socket.gaierror:
        pass
    return url


def _search_tavily(query: str, max_results: int, api_key: str) -> list[dict[str, str]]:
    payload = json.dumps(
        {
            "api_key": api_key,
            "query": query,
            "max_results": max_results,
            "include_answer": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return [
        {
            "title": str(r.get("title") or ""),
            "url": str(r.get("url") or ""),
            "snippet": str(r.get("content") or "")[:500],
        }
        for r in (data.get("results") or [])[:max_results]
    ]


def _search_brave(query: str, max_results: int, api_key: str) -> list[dict[str, str]]:
    qs = urllib.parse.urlencode({"q": query, "count": max_results})
    req = urllib.request.Request(
        f"https://api.search.brave.com/res/v1/web/search?{qs}",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    web_res = (data.get("web") or {}).get("results") or []
    return [
        {
            "title": str(r.get("title") or ""),
            "url": str(r.get("url") or ""),
            "snippet": str(r.get("description") or "")[:500],
        }
        for r in web_res[:max_results]
    ]


def _search_ddg(query: str, max_results: int) -> list[dict[str, str]]:
    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        "https://html.duckduckgo.com/html/",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw_html = resp.read(512 * 1024).decode("utf-8", errors="replace")
    parser = _DDGParser()
    parser.feed(raw_html)
    return parser.results[:max_results]


def cmd_search(args: argparse.Namespace) -> int:
    query = " ".join(args.query).strip()
    if not query:
        print("Error: search query cannot be empty", file=sys.stderr)
        return 2
    max_results = max(1, min(20, args.max))
    tavily_key = os.environ.get("TAVILY_API_KEY", "").strip()
    brave_key = os.environ.get("BRAVE_API_KEY", "").strip()
    provider = "duckduckgo"
    try:
        if tavily_key:
            provider = "tavily"
            results = _search_tavily(query, max_results, tavily_key)
        elif brave_key:
            provider = "brave"
            results = _search_brave(query, max_results, brave_key)
        else:
            results = _search_ddg(query, max_results)
    except Exception as exc:
        print(f"Search failed via {provider}: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"provider": provider, "query": query, "results": results}, indent=2))
        return 0

    print(f"# Web Search Results ({provider}) — {query}")
    print(f"Found {len(results)} result(s)\n")
    for idx, r in enumerate(results, start=1):
        print(f"{idx}. **{r['title']}**")
        print(f"   URL: {r['url']}")
        if r.get("snippet"):
            print(f"   {r['snippet']}")
        print()
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    try:
        url = _check_public_url(args.url.strip())
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"Fetch failed for {args.url}: {exc}", file=sys.stderr)
        return 1

    if "html" in ctype.lower() or "<html" in raw[:500].lower():
        ext = _TextExtractor()
        ext.feed(raw)
        text = re.sub(r"\n{3,}", "\n\n", "".join(ext.chunks)).strip()
    else:
        text = raw.strip()

    limit = max(200, min(30000, args.max_chars))
    print(f"# Fetched Page: {url}\n")
    print(text[:limit])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="web-search-agent",
        description="Agent Hub Web Search & Fetch Agent CLI (DuckDuckGo / Tavily / Brave + safe URL reader).",
    )
    parser.add_argument("--version", action="version", version="web-search-agent 1.0.0")
    sub = parser.add_subparsers(dest="subcommand")

    p_search = sub.add_parser("search", help="Search the public web for a query")
    p_search.add_argument("query", nargs="+", help="Search query string")
    p_search.add_argument("--max", type=int, default=6, help="Maximum number of results (1-20)")
    p_search.add_argument("--json", action="store_true", help="Emit structured JSON output")
    p_search.set_defaults(func=cmd_search)

    p_fetch = sub.add_parser("fetch", help="Fetch and extract clean text from a public URL")
    p_fetch.add_argument("url", help="Public http/https URL to fetch")
    p_fetch.add_argument("--max-chars", type=int, default=6000, help="Maximum characters to return")
    p_fetch.set_defaults(func=cmd_fetch)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
