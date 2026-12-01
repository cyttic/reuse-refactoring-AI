"""Gate before a full agentic run: did the smoke run of this model work?

    python scripts/check_agent_smoke.py results/agent-smoke-qwen3coder

Exit code 0 if every episode finished without an error, most episodes made tool calls (the server's
tool-call parser works) and most final outputs contain a code block (the model answers in the
expected format); 1 otherwise, with the reason.
"""
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
path = run / "generations.jsonl"
rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
problems = []
if not rows:
    problems.append(f"no episodes in {path}")
else:
    errors = [r for r in rows if r.get("error")]
    with_calls = sum(r.get("tool_calls", 0) > 0 for r in rows)
    with_code = sum("```" in (r.get("output") or "") for r in rows)
    print(f"{run.name}: {len(rows)} episodes, {with_calls} with tool calls, {with_code} with a code block, "
          f"{len(errors)} errors")
    for r in rows:
        print(f"  calls={r.get('tool_calls')} def_found={r.get('helper_def_found')} "
              f"code={'```' in (r.get('output') or '')} {r['instruction']} {r['task_id']}")
    if errors:
        problems.append(f"{len(errors)} episodes ended with an error, e.g. {errors[0]['error'][:300]}")
    if with_calls * 2 < len(rows):
        problems.append("most episodes made no tool call: check the tool-call parser in server.log")
    if with_code * 2 < len(rows):
        problems.append("most outputs have no code block")
if problems:
    print("SMOKE CHECK FAILED: " + "; ".join(problems))
    sys.exit(1)
print("smoke check passed")
