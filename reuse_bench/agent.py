"""Agentic condition (C3): the model explores the repository with tools before it answers.

The model starts from the same prompt as `none` (the module's imports and the target function) plus a
note about the tools. It may call `list_dir`, `grep` and `read_file` on a read-only view of the task's
repository, in which the target file is replaced by its mutated version, so the original target (which
still calls the helper) cannot be found. Its final reply, a message without a tool call, is evaluated
exactly like the other conditions.

The model runs behind a vLLM OpenAI-compatible server with native tool calling (started by run.sh);
several episodes run in parallel. Every tool call is logged, which splits the funnel's "ignored" stage:
the agent never saw the helper's name, saw the name but not its definition, or read the definition and
still did not call it.
"""
from __future__ import annotations

import ast
import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .prompting import find_function

TEXT_SUFFIXES = {".py", ".pyi", ".txt", ".md", ".rst", ".toml", ".cfg", ".ini", ".json", ".yaml", ".yml"}
SKIP_DIRS = {"__pycache__", "build", "dist", "node_modules", "site-packages"}
MAX_TOOL_CHARS = 6000       # one tool result; keeps a 12-call episode inside the context window
MAX_GREP_MATCHES = 40
MAX_READ_LINES = 150

TOOLS = [
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List the files and subdirectories of a directory in the repository.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Directory relative to the repository root, e.g. '.'"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": ("Search the repository's text files for a regular expression (Python syntax). "
                        f"Returns up to {MAX_GREP_MATCHES} matching lines as 'path:line: text'."),
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "Regular expression, e.g. 'def parse_'"},
            "path": {"type": "string", "description": "File or directory to search in (default '.')"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": f"Read lines of a file, with line numbers (at most {MAX_READ_LINES} lines per call).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "File relative to the repository root"},
            "start_line": {"type": "integer", "description": "First line to show (default 1)"},
            "end_line": {"type": "integer", "description": "Last line to show (default start_line + 149)"}},
            "required": ["path"]}}},
]


class RepoFiles:
    """The text files of one repository checkout, read lazily and shared by all its tasks."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS
                                 and not d.endswith(".egg-info"))
            for name in sorted(filenames):
                if Path(name).suffix in TEXT_SUFFIXES:
                    self.files.append((Path(dirpath) / name).relative_to(self.root).as_posix())
        self.file_set = set(self.files)
        self.cache: dict[str, list[str]] = {}

    def lines(self, rel: str) -> list[str]:
        if rel not in self.cache:
            self.cache[rel] = (self.root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        return self.cache[rel]


class RepoView:
    """Read-only view of a repository with the target file replaced by its mutated version."""

    def __init__(self, base: RepoFiles, overrides: dict[str, str]):
        self.base, self.root = base, base.root
        self.files, self.file_set = base.files, base.file_set
        self.overrides = {rel: text.splitlines() for rel, text in overrides.items()}

    def rel(self, path: str | None) -> str:
        """Normalise a model-given path; raises ValueError outside the repository."""
        path = (path or ".").strip().removeprefix("./") or "."
        resolved = (self.root / path).resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ValueError(f"{path} is outside the repository")
        return "." if resolved == self.root else resolved.relative_to(self.root).as_posix()

    def lines(self, rel: str) -> list[str]:
        return self.overrides[rel] if rel in self.overrides else self.base.lines(rel)

    def under(self, rel: str) -> list[str]:
        if rel in self.file_set:
            return [rel]
        prefix = "" if rel == "." else rel + "/"
        return [f for f in self.files if f.startswith(prefix)]

    # --- tools -------------------------------------------------------------------------------------
    def list_dir(self, path: str = ".") -> str:
        rel = self.rel(path)
        prefix = "" if rel == "." else rel + "/"
        entries = sorted({f[len(prefix):].split("/")[0] + ("/" if "/" in f[len(prefix):] else "")
                          for f in self.files if f.startswith(prefix)})
        if not entries:
            return f"error: no directory {path}"
        return "\n".join(entries)

    def grep(self, pattern: str, path: str = ".") -> str:
        try:
            regex = re.compile(pattern)
        except re.error:
            regex = re.compile(re.escape(pattern))
        files = self.under(self.rel(path))
        if not files:
            return f"error: no file or directory {path}"
        found, total = [], 0
        for f in files:
            for n, line in enumerate(self.lines(f), 1):
                if regex.search(line):
                    total += 1
                    if len(found) < MAX_GREP_MATCHES:
                        found.append(f"{f}:{n}: {line.strip()[:200]}")
        if not found:
            return "no matches"
        more = f"\n({total - len(found)} more matches not shown)" if total > len(found) else ""
        return "\n".join(found) + more

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        rel = self.rel(path)
        if rel not in self.file_set:
            return f"error: no file {path}"
        lines = self.lines(rel)
        start = max(1, int(start_line or 1))
        end = min(len(lines), int(end_line) if end_line else start + MAX_READ_LINES - 1,
                  start + MAX_READ_LINES - 1)
        if start > len(lines):
            return f"error: {path} has only {len(lines)} lines"
        body = "\n".join(f"{n:5}| {lines[n - 1]}" for n in range(start, end + 1))
        note = f"\n(lines {start}-{end} of {len(lines)})" if end < len(lines) or start > 1 else ""
        return body + note


def helper_location(view: RepoView, index, task: dict) -> tuple[str, int, int] | None:
    """(file, first line, last line) of the helper's definition as the agent sees it."""
    found = index.function(task["helper_qualname"])
    name = task["helper_qualname"].rpartition(".")[2]
    if found is not None:
        module, _ = found
        rel = module.path.as_posix()
        tree = ast.parse("\n".join(view.lines(rel)))
        inner = task["helper_qualname"][len(module.name) + 1:]
        try:
            fn = find_function(tree, inner)
            return rel, fn.lineno, fn.end_lineno
        except StopIteration:
            return None
    rel = task["helper_file"]   # a module attribute (e.g. `f = partial(...)`): its assignment line
    for n, line in enumerate(view.lines(rel), 1):
        if re.match(rf"{re.escape(name)}\s*[:=]", line):
            return rel, n, n
    return None


class Episode:
    """Runs the tools for one task and records what the agent saw."""

    def __init__(self, view: RepoView, helper: tuple[str, int, int] | None, helper_name: str):
        self.view, self.helper, self.helper_name = view, helper, helper_name
        self.name_re = re.compile(rf"(?<!\w){re.escape(helper_name)}(?!\w)")
        self.trace: list[dict] = []
        self.name_seen = self.def_found = self.body_read = False

    def call(self, name: str, arguments: str) -> str:
        try:
            args = json.loads(arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            result, args = "error: arguments are not a JSON object", {"raw": str(arguments)[:200]}
        else:
            try:
                if name == "list_dir":
                    result = self.view.list_dir(args.get("path", "."))
                elif name == "grep":
                    result = self.view.grep(str(args.get("pattern", "")), args.get("path", "."))
                    self._grep_saw_def(result)
                elif name == "read_file":
                    result = self.view.read_file(args.get("path", ""), args.get("start_line", 1),
                                                 args.get("end_line"))
                    self._read_saw_def(args)
                else:
                    result = f"error: unknown tool {name}"
            except (ValueError, TypeError) as exc:
                result = f"error: {exc}"
        if len(result) > MAX_TOOL_CHARS:
            result = result[:MAX_TOOL_CHARS] + "\n(output truncated)"
        if self.name_re.search(result):
            self.name_seen = True
        self.trace.append({"tool": name, "args": args, "chars": len(result),
                           "error": result.startswith("error:")})
        return result

    def _grep_saw_def(self, result: str) -> None:
        if self.helper and f"{self.helper[0]}:{self.helper[1]}: " in result:
            self.def_found = True

    def _read_saw_def(self, args: dict) -> None:
        if not self.helper:
            return
        try:
            rel = self.view.rel(args.get("path", ""))
            start = max(1, int(args.get("start_line") or 1))
            end = int(args["end_line"]) if args.get("end_line") else start + MAX_READ_LINES - 1
        except (ValueError, TypeError):
            return
        end = min(end, start + MAX_READ_LINES - 1)
        path, first, last = self.helper
        if rel == path and start <= first <= end:
            self.def_found = True
            self.body_read = self.body_read or end >= last


class ChatClient:
    """Minimal OpenAI-compatible chat client (no extra dependencies)."""

    def __init__(self, url: str, model: str, max_tokens: int, temperature: float, seed: int,
                 no_thinking: bool, timeout: int = 900):
        self.url = url.rstrip("/") + "/chat/completions"
        self.body = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "seed": seed}
        if no_thinking:
            self.body["chat_template_kwargs"] = {"enable_thinking": False}
        self.timeout = timeout

    def __call__(self, messages: list[dict], tool_choice: str) -> dict:
        body = json.dumps({**self.body, "messages": messages, "tools": TOOLS, "tool_choice": tool_choice})
        for attempt in range(4):
            request = urllib.request.Request(self.url, body.encode(), {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:500]
                if exc.code == 400:     # e.g. the conversation no longer fits --max-model-len
                    raise RequestRejected(detail) from exc
                error = f"HTTP {exc.code}: {detail}"
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                error = str(exc)
            time.sleep(5 * (attempt + 1))
        raise ServerError(error)


class RequestRejected(Exception):
    pass


class ServerError(Exception):
    pass


def run_episode(client: ChatClient, messages: list[dict], episode: Episode, max_steps: int) -> dict:
    messages = [dict(m) for m in messages]
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    output, error, exhausted, trimmed, turns = "", None, False, False, 0
    while True:
        final = len(episode.trace) >= max_steps or trimmed
        if len(episode.trace) >= max_steps and not exhausted:
            exhausted = True
            messages.append({"role": "user", "content": "You have used all tool calls. Reply now with the "
                                                        "final answer, without a tool call."})
        try:
            response = client(messages, "none" if final else "auto")
        except RequestRejected as exc:
            if trimmed or not episode.trace:
                error = f"request rejected after {len(episode.trace)} tool calls: {exc}"
                break
            # Usually the conversation outgrew the context window: shorten the tool results and ask
            # for the final answer once.
            trimmed = True
            for m in messages:
                if m["role"] == "tool" and len(m["content"]) > 800:
                    m["content"] = m["content"][:800] + "\n(shortened: context limit)"
            messages.append({"role": "user", "content": "The context limit is reached. Reply now with the "
                                                        "final answer, without a tool call."})
            continue
        turns += 1
        for key in usage:
            usage[key] += (response.get("usage") or {}).get(key, 0)
        message = response["choices"][0]["message"]
        calls = [] if final else (message.get("tool_calls") or [])
        content = message.get("content") or ""
        messages.append({"role": "assistant", "content": content,
                         **({"tool_calls": calls} if calls else {})})
        if not calls:
            output = content
            break
        budget = max_steps - len(episode.trace)
        for i, call in enumerate(calls):    # calls over the budget are answered but not run
            result = episode.call(call["function"]["name"], call["function"].get("arguments", "{}")) \
                if i < budget else "error: tool call budget used up"
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
    return {"output": output, "error": error, "messages": messages, "turns": turns,
            "budget_exhausted": exhausted, "context_trimmed": trimmed, **usage}


def run_agent_jobs(args, jobs: list[tuple[dict, list[dict], object, object]]) -> None:
    """jobs: (record, initial messages, TaskContext, RepoIndex). Appends to args.out as episodes finish."""
    client = ChatClient(args.server_url, args.served_model_name, args.max_tokens, args.temperature, args.seed,
                        args.no_thinking)
    # File listings and contents, read once per repository before the threads start.
    repos = {repo: RepoFiles(args.repos_dir / repo) for repo in sorted({job[2].task["repo"] for job in jobs})}
    for files in repos.values():
        for rel in files.files:
            files.lines(rel)

    def work(job):
        record, messages, ctx, index = job
        view = RepoView(repos[ctx.task["repo"]], {ctx.task["caller_file"]: ctx.mutated})
        helper = helper_location(view, index, ctx.task)
        episode = Episode(view, helper, ctx.task["helper_qualname"].rpartition(".")[2])
        t0 = time.time()
        result = run_episode(client, messages, episode, args.agent_steps)
        return record, episode, result, time.time() - t0

    lock = threading.Lock()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    done = 0
    with ThreadPoolExecutor(args.workers) as pool:
        futures = [pool.submit(work, job) for job in jobs]
        for future in as_completed(futures):
            try:
                record, episode, result, seconds = future.result()
            except ServerError as exc:
                pool.shutdown(cancel_futures=True)
                raise SystemExit(f"vLLM server unreachable: {exc}") from exc
            line = {**record, "output": result["output"],
                    **({"error": result["error"]} if result["error"] else {}),
                    "helper_in_context": episode.def_found,
                    "helper_name_seen": episode.name_seen,
                    "helper_def_found": episode.def_found,
                    "helper_body_read": episode.body_read,
                    "tool_calls": len(episode.trace),
                    "tool_trace": episode.trace,
                    "budget_exhausted": result["budget_exhausted"],
                    "context_trimmed": result["context_trimmed"],
                    "turns": result["turns"],
                    "prompt_tokens": result["prompt_tokens"],
                    "completion_tokens": result["completion_tokens"],
                    "seconds_per_prompt": round(seconds, 1)}
            with lock:
                with args.out.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(line) + "\n")
                with gzip.open(args.out.with_name("prompts.jsonl.gz"), "at", encoding="utf-8") as fh:
                    fh.write(json.dumps({"prompt_sha256": record["prompt_sha256"],
                                         "messages": result["messages"]}) + "\n")
                done += 1
                print(f"  {done}/{len(jobs)} {record['instruction']:7} calls={len(episode.trace):2} "
                      f"def_found={episode.def_found!s:5} {seconds:4.0f}s {record['task_id']}")
