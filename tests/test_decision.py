"""Decision-step conditions: oracle_hint and the second-turn <base>_check."""
import hashlib
import json

import pytest

from reuse_bench import generate
from reuse_bench.prompting import build_prompt
from reuse_bench.summarize import summarize

from test_prompting import context


def test_hint_is_the_oracle_prompt_plus_one_sentence_naming_the_helper(tmp_path):
    ctx = context(tmp_path)
    oracle, oracle_meta = build_prompt(ctx, "oracle", "generic", k=2, max_file_chars=10_000)
    hint, hint_meta = build_prompt(ctx, "oracle_hint", "generic", k=2, max_file_chars=10_000)
    extra = hint[-1]["content"].removeprefix(oracle[-1]["content"])
    assert extra == "\n\nNote: `normalize` from `pkg/m.py`, shown above, already implements part of what " \
                    "this function does."
    assert hint_meta == {**oracle_meta, "prompt_chars": len(hint[-1]["content"])}
    with pytest.raises(ValueError):
        build_prompt(ctx, "bm25_check", "generic", k=2, max_file_chars=10_000)


def write_inputs(tmp_path, first_rows):
    ctx = context(tmp_path)
    ctx.task["repo"] = tmp_path.name
    tasks = tmp_path.parent / f"{tmp_path.name}-tasks.jsonl"
    tasks.write_text(json.dumps(ctx.task) + "\n")
    out = tmp_path.parent / f"{tmp_path.name}-run" / "generations.jsonl"
    out.parent.mkdir()
    rows = []
    for condition, instruction, output in first_rows:
        messages, meta = build_prompt(ctx, condition, instruction, k=5, max_file_chars=30_000)
        rows.append({"task_id": ctx.task["id"], "condition": condition, "instruction": instruction, "model": "m",
                     **meta, "output": output,
                     "prompt_sha256": hashlib.sha256(json.dumps(messages).encode()).hexdigest()})
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return ["--tasks", str(tasks), "--repos-dir", str(tmp_path.parent), "--model", "m", "--out", str(out),
            "--dry-run"]


def test_check_continues_the_stored_first_conversation(tmp_path, capsys):
    args = write_inputs(tmp_path, [("bm25", "generic", "FIRST ANSWER"), ("bm25", "reuse", "x")])
    generate.main(args + ["--conditions", "bm25_check", "--instructions", "generic"])
    printed = capsys.readouterr().out
    assert "1 prompts to generate" in printed
    assert "Now check your new version against the repository code shown above" in printed
    assert "complete version of `make_key`" in printed


def test_check_refuses_without_the_first_answer_or_with_a_changed_prompt(tmp_path):
    args = write_inputs(tmp_path, [("bm25", "generic", "x")])
    with pytest.raises(SystemExit, match="1 first-turn answers missing"):
        generate.main(args + ["--conditions", "bm25_check"])     # reuse: no first answer
    with pytest.raises(SystemExit, match="1 built from a different prompt"):
        generate.main(args + ["--conditions", "bm25_check", "--instructions", "generic", "--k", "1"])


def test_check_summary_pairs_each_answer_with_the_first_one():
    def row(condition, task, reuse, passed=True, **extra):
        return {"model": "m", "condition": condition, "instruction": "reuse", "task_id": task, "applied": True,
                "compliant": True, "tests_pass": passed, "reuse_helper": reuse, "helper_in_context": True,
                "helper_rank": 1, **extra}
    rows = [row("bm25", "a", False), row("bm25_check", "a", True),            # started calling
            row("bm25", "b", True), row("bm25_check", "b", True, False),      # broke the tests
            row("bm25", "c", False), row("bm25_check", "c", False, check_kept_first=True)]
    section = summarize(rows).split("## Second turn")[1]
    line = next(l for l in section.splitlines() if l.startswith("| m | bm25_check"))
    assert line == "| m | bm25_check | reuse | 3 | 33% (1/3) | 33% (1/3) | 1 | 0 | 1 | 0 | 33% (1/3) |"
