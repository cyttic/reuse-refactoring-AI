import gzip
import json
import threading
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from reuse_bench.agent import Episode, RepoFiles, RepoView, helper_location, run_agent_jobs
from reuse_bench.index import RepoIndex
from reuse_bench.prompting import build_prompt
from reuse_bench.summarize import summarize

from test_prompting import context


def view_and_index(tmp_path):
    ctx = context(tmp_path)
    index = RepoIndex.build(tmp_path)
    return ctx, RepoView(RepoFiles(tmp_path), {ctx.task["caller_file"]: ctx.mutated}), index


def test_view_shows_the_mutated_target_not_the_original(tmp_path):
    ctx, view, _ = view_and_index(tmp_path)
    hits = view.grep(r"normalize\(")
    assert "def normalize(" in hits
    assert "key = normalize(user.name)" not in hits      # the original call site is gone
    assert "def make_key(" in view.read_file("pkg/m.py")


def test_paths_outside_the_repository_are_refused(tmp_path):
    _, view, _ = view_and_index(tmp_path)
    for path in ("../secret.py", "/etc/passwd"):
        with pytest.raises(ValueError):
            view.read_file(path)
    assert view.list_dir(".").splitlines() == ["pkg/"]


def test_episode_records_what_the_agent_saw(tmp_path):
    ctx, view, index = view_and_index(tmp_path)
    helper = helper_location(view, index, ctx.task)
    assert helper[0] == "pkg/m.py" and view.lines("pkg/m.py")[helper[1] - 1].startswith("def normalize(")

    episode = Episode(view, helper, "normalize")
    episode.call("list_dir", '{"path": "pkg"}')
    assert not episode.name_seen
    episode.call("grep", '{"pattern": "def norm"}')
    assert episode.name_seen and episode.def_found and not episode.body_read
    episode.call("read_file", json.dumps({"path": "pkg/m.py", "start_line": helper[1], "end_line": helper[2]}))
    assert episode.body_read
    episode.call("read_file", "not json")
    assert episode.trace[-1]["error"] and len(episode.trace) == 4


class FakeServer:
    """OpenAI-compatible endpoint answering from a script: script(request body) -> assistant message."""

    def __init__(self, script):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                message = script(body)
                if message is None:     # like vLLM when the conversation exceeds --max-model-len
                    data = b'{"error": "maximum context length exceeded"}'
                    self.send_response(400)
                else:
                    data = json.dumps({"choices": [{"message": message}],
                                       "usage": {"prompt_tokens": 100, "completion_tokens": 10}}).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def tool_call(name, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


FINAL = "```python\ndef make_key(user, parts):\n    return normalize(user.name) + str(len(parts))\n```"


def run(tmp_path, script, steps=12):
    ctx = context(tmp_path)
    index = RepoIndex.build(tmp_path)
    messages, meta = build_prompt(ctx, "agent", "reuse", k=5, max_file_chars=10_000, agent_steps=steps)
    record = {"task_id": ctx.task["id"], "condition": "agent", "instruction": "reuse", "model": "m", **meta,
              "prompt_sha256": "x"}
    server = FakeServer(script)
    out = tmp_path / "run" / "generations.jsonl"
    args = Namespace(server_url=server.url, served_model_name="agent", max_tokens=256, temperature=0.0, seed=0,
                     no_thinking=True, repos_dir=tmp_path.parent, workers=2, agent_steps=steps, out=out)
    # the fixture repository is tmp_path itself: point repos_dir/<repo> at it
    ctx.task["repo"] = tmp_path.name
    try:
        run_agent_jobs(args, [(record, messages, ctx, index)])
    finally:
        server.close()
    return server, [json.loads(line) for line in out.read_text().splitlines()], out


def test_agent_episode_end_to_end(tmp_path):
    def script(body):
        turn = sum(m["role"] == "assistant" for m in body["messages"])
        return [tool_call("grep", pattern="def normalize"),
                tool_call("read_file", path="pkg/m.py", start_line=1, end_line=40),
                {"role": "assistant", "content": FINAL}][turn]

    server, rows, out = run(tmp_path, script)
    (row,) = rows
    assert row["output"] == FINAL and "error" not in row
    assert row["tool_calls"] == 2 and row["helper_def_found"] and row["helper_body_read"]
    assert row["helper_in_context"] and not row["budget_exhausted"] and row["turns"] == 3
    assert row["prompt_tokens"] == 300
    # the server sees the tools, thinking switched off, and the tool results fed back
    first, last = server.requests[0], server.requests[-1]
    assert {t["function"]["name"] for t in first["tools"]} == {"list_dir", "grep", "read_file"}
    assert first["chat_template_kwargs"] == {"enable_thinking": False}
    assert "at most 12 tool calls" in first["messages"][-1]["content"]
    tool_results = [m["content"] for m in last["messages"] if m["role"] == "tool"]
    assert "def normalize(" in tool_results[0] and "|" in tool_results[1]
    (saved,) = [json.loads(line) for line in gzip.open(out.with_name("prompts.jsonl.gz"), "rt")]
    assert saved["messages"][-1]["content"] == FINAL


def test_tool_budget_forces_a_final_answer(tmp_path):
    def script(body):
        if body["tool_choice"] == "none":
            return {"role": "assistant", "content": FINAL}
        return tool_call("list_dir", path=".")

    server, (row,), _ = run(tmp_path, script, steps=2)
    assert row["tool_calls"] == 2 and row["budget_exhausted"] and row["output"] == FINAL
    assert not row["helper_name_seen"] and not row["helper_in_context"]
    assert [r["tool_choice"] for r in server.requests] == ["auto", "auto", "none"]
    assert "used all tool calls" in server.requests[-1]["messages"][-1]["content"]


def test_agent_summary_losses_add_up():
    base = {"model": "m", "condition": "agent", "instruction": "reuse", "applied": True, "compliant": True,
            "helper_rank": None, "tool_calls": 3, "budget_exhausted": False, "helper_body_read": False}
    rows = [
        {**base, "tool_calls": 0, "helper_name_seen": False, "helper_def_found": False},
        {**base, "helper_name_seen": False, "helper_def_found": False},
        {**base, "helper_name_seen": True, "helper_def_found": False},
        {**base, "helper_name_seen": True, "helper_def_found": True, "reuse_helper": False},
        {**base, "helper_name_seen": True, "helper_def_found": True, "reuse_helper": True, "tests_pass": False},
        {**base, "helper_name_seen": True, "helper_def_found": True, "reuse_helper": True, "tests_pass": True},
    ]
    for r in rows:
        r.setdefault("reuse_helper", False)
        r.setdefault("tests_pass", True)
        r["helper_in_context"] = r["helper_def_found"]
    text = summarize(rows)
    line = next(l for l in text.splitlines() if l.startswith("| m | agent") and "%" in l and l.count("|") > 15)
    assert line.rstrip(" |").endswith("| 1 | 1 | 1 | 1 | 1 | 1 | 0")


def test_context_overflow_recovers_once(tmp_path):
    def script(body):
        tools = [m for m in body["messages"] if m["role"] == "tool"]
        if body["tool_choice"] == "none":
            return {"role": "assistant", "content": FINAL}
        if len(tools) >= 2:
            return None     # third request no longer fits
        return tool_call("grep", pattern="def ")

    server, (row,), _ = run(tmp_path, script)
    assert row["output"] == FINAL and row["context_trimmed"] and not row["budget_exhausted"]
    assert server.requests[-1]["tool_choice"] == "none"
    assert "context limit" in server.requests[-1]["messages"][-1]["content"]
