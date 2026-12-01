"""Build the refactoring prompt for one task under one condition and instruction variant.

All retrieval conditions share the same base context (the module's imports plus the target
function) and differ only in the snippets added to it, so the helper reaches the model only
through retrieval. `file` shows the whole module instead, as a realistic reference.
"""
from __future__ import annotations

import ast
import builtins
import collections
import functools
import hashlib
import html
import io
import itertools
import json
import keyword
import operator
import os
import random
import re
import string
import sys
import textwrap
import types
import typing
from pathlib import Path

from .index import RepoIndex
from .patching import apply_patch
from .retrieval import BM25, Snippet, repo_snippets, tokenize

SYSTEM = "You are an expert Python developer working in an existing code base."

INSTRUCTIONS = {
    "generic": "Refactor this function to improve its readability and maintainability.",
    "reuse": ("Refactor this function to improve its readability and maintainability. "
              "Where possible, reuse existing functions from the project instead of "
              "re-implementing their logic."),
}
# none = C0, bm25 = C1, oracle = C4 (helper among k-1 BM25 distractors)
CONDITIONS = ("none", "bm25", "oracle", "file")
# Opt-in via --conditions: dense = C2 (rankings precomputed by reuse_bench.dense); agent = C3 (the model
# explores the repository with tools before answering; needs --backend agent, see reuse_bench.agent).
DENSE_CONDITIONS = ("dense",)
AGENT_CONDITIONS = ("agent",)
# Position ablation (opt-in via --conditions): the oracle snippets with the helper first or last.
POSITION_CONDITIONS = ("oracle_first", "oracle_last")
# Decision-step interventions (opt-in): oracle_hint = the oracle context plus a sentence naming the helper
# as already implementing part of the function (upper bound: the model is told what to reuse);
# <base>_check = a second turn after the model's own answer under <base>, asking it to check that answer
# against the code shown and rewrite it to call existing functions (see check_messages).
HINT_CONDITIONS = ("oracle_hint",)
CHECK_CONDITIONS = ("bm25_check", "oracle_check")


# Helper names that also mean something else (builtins, methods of common types, stdlib functions)
# cannot be renamed by text substitution without renaming those too.
COMMON_NAMES = set(dir(builtins)) | set(keyword.kwlist) | {
    name for obj in (str, bytes, list, dict, set, tuple, int, float, object, io.StringIO, io.BytesIO,
                     collections, functools, html, itertools, json, operator, os, os.path, re, string, sys,
                     textwrap, types, typing)
    for name in dir(obj)}


def rename_identifier(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", new, text)


def restore_identifier(output: str, old: str, new: str) -> tuple[str, bool]:
    """Map a renamed helper back to its real name in a model output. The original name never appeared
    in the prompt, so any use of it comes from memory: such uses are broken (as they would be in a
    renamed repository) and reported."""
    from_memory = rename_identifier(output, old, "") != output
    output = rename_identifier(output, old, old + "_not_in_prompt")
    return rename_identifier(output, new, old), from_memory


def load_tasks(paths: list[Path]) -> list[dict]:
    return [json.loads(line) for p in paths for line in p.read_text().splitlines() if line.strip()]


def find_function(tree: ast.Module, qualname: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    cls_name, _, name = qualname.rpartition(".")
    body = tree.body
    if cls_name:
        body = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name).body
    return next(n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


class TaskContext:
    """A task resolved against its repository checkout: mutated file, snippets and retriever."""

    def __init__(self, task: dict, repo_root: Path, index: RepoIndex):
        self.task = task
        original = (repo_root / task["caller_file"]).read_text(encoding="utf-8")
        self.mutated = apply_patch(original, task["task_patch"])
        self.tree = ast.parse(self.mutated)
        self.function = find_function(self.tree, task["caller_qualname"])
        self.lines = self.mutated.splitlines(keepends=True)
        self.function_source = "".join(self.lines[self.function.lineno - 1: self.function.end_lineno])
        module = next(m.name for m in index.modules.values() if m.path.as_posix() == task["caller_file"])
        # Retrieval corpus: every repository function except the target itself, whose original
        # version (still calling the helper) is what the index holds.
        target = f"{module}.{task['caller_qualname']}"
        self.snippets = [s for s in repo_snippets(index) if s.origin != target]
        self._bm25: BM25 | None = None
        self.dense_ranking: list | None = None    # [[index into self.snippets, origin], ...], set by the caller
        # Contamination check: (old, new) helper name for prompts with the helper renamed, or None when the
        # name is not unique in the repository or also names something common.
        name = task["helper_qualname"].rpartition(".")[2]
        definers = sum(name in m.functions for m in index.modules.values()) + index.method_definers(name)
        new = name[: len(name) - len(name.lstrip("_"))] + "fn_" + hashlib.sha1(task["id"].encode()).hexdigest()[:6]
        self.rename = (name, new) if definers == 1 and name not in COMMON_NAMES else None

    def _ranking(self) -> list[int]:
        if self._bm25 is None:
            self._bm25 = BM25([tokenize(s.source) for s in self.snippets])
        return self._bm25.top(tokenize(self.function_source), len(self.snippets))

    def retrieve(self, k: int) -> list[Snippet]:
        return [self.snippets[i] for i in self._ranking()[:k]]

    def dense(self, k: int) -> list[Snippet]:
        if self.dense_ranking is None:
            raise ValueError(f"no dense ranking for {self.task['id']} (run reuse_bench.dense)")
        top = [self.snippets[i] for i, origin in self.dense_ranking[:k]]
        if [s.origin for s in top] != [origin for _, origin in self.dense_ranking[:k]]:
            raise ValueError(f"dense ranking of {self.task['id']} does not match the repository index")
        return top

    def oracle(self, k: int, position: str = "random") -> list[Snippet]:
        """The helper plus the top k-1 BM25 distractors, at a fixed per-task random position
        (or first / last, for the position ablation)."""
        helper = next(s for s in self.snippets if s.origin == self.task["helper_qualname"])
        others = [self.snippets[i] for i in self._ranking() if self.snippets[i] is not helper][: k - 1]
        at = {"first": 0, "last": len(others)}.get(position)
        others.insert(random.Random(self.task["id"]).randint(0, len(others)) if at is None else at, helper)
        return others

    def function_view(self) -> str:
        """The module's top-level imports and the target function (with its class header)."""
        imports = "".join("".join(self.lines[n.lineno - 1: n.end_lineno])
                          for n in self.tree.body if isinstance(n, (ast.Import, ast.ImportFrom)))
        parts = [imports] if imports else []
        if "." in self.task["caller_qualname"]:
            cls = next(n for n in self.tree.body
                       if isinstance(n, ast.ClassDef) and n.name == self.task["caller_qualname"].split(".")[0])
            header = "".join(self.lines[cls.lineno - 1: cls.body[0].lineno - 1]).rstrip()
            parts.append(f"{header}\n    ...\n\n{self.function_source}")
        else:
            parts.append(self.function_source)
        return "\n# ...\n\n".join(p.rstrip("\n") + "\n" for p in parts)

    def file_view(self, max_chars: int) -> tuple[str, bool]:
        """The mutated file, or a window around the target function if the file is too long."""
        if len(self.mutated) <= max_chars:
            return self.mutated, False
        margin = 400
        while margin > 0:
            start = max(0, self.function.lineno - 1 - margin)
            end = min(len(self.lines), self.function.end_lineno + margin)
            view = "".join(self.lines[start:end])
            if len(view) <= max_chars:
                break
            margin //= 2
        head = "# ... (earlier lines omitted) ...\n" if start > 0 else ""
        tail = "# ... (later lines omitted) ...\n" if end < len(self.lines) else ""
        return head + view + tail, True


AGENT_NOTE = ("Before answering, you can explore the repository with the tools `list_dir`, `grep` and "
              "`read_file` (paths are relative to the repository root); you have at most {max_steps} tool "
              "calls. When you are done, reply without a tool call, giving the final answer as described above.")


HINT_NOTE = ("Note: `{helper}` from `{path}`, shown above, already implements part of what this {kind} "
             "does.")

CHECK_NOTE = ("Now check your new version against the repository code shown above. If it re-implements "
              "logic that one of those functions already provides, rewrite it to call that function instead "
              "(with an import if needed). Keep the name, signature and behaviour unchanged. Reply with the "
              "final complete version of `{name}` in a single ```python code block, even if nothing changes.")


def check_messages(first_messages: list[dict], first_output: str, qualname: str) -> list[dict]:
    """Second turn of a <base>_check condition: the <base> conversation, the model's own answer to it,
    and the request to check that answer for re-implemented repository code."""
    return [*first_messages, {"role": "assistant", "content": first_output},
            {"role": "user", "content": CHECK_NOTE.format(name=qualname.rpartition(".")[2])}]


def build_prompt(ctx: TaskContext, condition: str, instruction: str, k: int, max_file_chars: int,
                 system_prompt: bool = True, rename_helper: bool = False,
                 agent_steps: int = 12) -> tuple[list[dict], dict]:
    task = ctx.task
    qualname, path = task["caller_qualname"], task["caller_file"]
    kind = "method" if "." in qualname else "function"
    helper_name = task["helper_qualname"].rpartition(".")[2]

    snippets: list[Snippet] = []
    truncated = False
    if condition == "file":
        code, truncated = ctx.file_view(max_file_chars)
        code_title = f"Contents of `{path}`"
        helper_in_code = task["helper_same_module"] and f"def {helper_name}(" in code
    elif condition in ("none", "bm25", "oracle", *POSITION_CONDITIONS, *DENSE_CONDITIONS, *AGENT_CONDITIONS,
                       *HINT_CONDITIONS):
        # agent: the same view as none; the helper can only reach the model through its own tool calls
        code, code_title, helper_in_code = ctx.function_view(), f"Excerpt from `{path}`", False
        if condition == "bm25":
            snippets = ctx.retrieve(k)
        elif condition == "dense":
            snippets = ctx.dense(k)
        elif condition in ("oracle", *HINT_CONDITIONS):
            snippets = ctx.oracle(k)
        elif condition in POSITION_CONDITIONS:
            snippets = ctx.oracle(k, position=condition.removeprefix("oracle_"))
    elif condition in CHECK_CONDITIONS:
        raise ValueError(f"{condition} is a second turn: build it with check_messages")
    else:
        raise ValueError(f"unknown condition {condition}")

    parts = [
        f"Refactor the {kind} `{qualname}` in `{path}`.",
        INSTRUCTIONS[instruction],
        "Keep its name, signature and behaviour unchanged, and do not modify other functions.",
        f"Reply with the complete new version of `{qualname.rpartition('.')[2]}` in a single "
        "```python code block. If it needs new imports or helper functions, include them in the same block.",
        # Added after the pilot: models echoed or stubbed context code (e.g. a class reduced to 2 of 7 methods).
        "Only output the changed function and any new helpers; do not repeat existing code.",
    ]
    if snippets:
        parts.append("Other code in the repository that may be relevant:")
        parts += [f"From `{s.path}`:\n```python\n{s.source}```" for s in snippets]
    parts.append(f"{code_title}:\n```python\n{code}```")
    if condition in AGENT_CONDITIONS:
        parts.append(AGENT_NOTE.format(max_steps=agent_steps))
    if condition in HINT_CONDITIONS:
        helper_path = next(s.path for s in snippets if s.origin == task["helper_qualname"])
        parts.append(HINT_NOTE.format(helper=helper_name, path=helper_path, kind=kind))
    user = "\n\n".join(parts)
    if rename_helper and condition in (*DENSE_CONDITIONS, *AGENT_CONDITIONS, *HINT_CONDITIONS):
        # the dense rankings and the repository the agent reads both use the real name
        raise ValueError(f"--rename-helper is not supported for {condition}")
    if rename_helper:   # the helper appears under a neutral name everywhere in the prompt
        if ctx.rename is None:
            raise ValueError(f"helper of {task['id']} cannot be renamed")
        user = rename_identifier(user, *ctx.rename)

    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}] if system_prompt \
        else [{"role": "user", "content": SYSTEM + "\n\n" + user}]
    origins = [s.origin for s in snippets]
    rank = origins.index(task["helper_qualname"]) + 1 if task["helper_qualname"] in origins else None
    meta = {
        "retrieved": origins,
        "helper_rank": rank,
        "helper_in_context": helper_in_code or rank is not None,
        "file_truncated": truncated,
        "prompt_chars": len(user),
    }
    if rename_helper:
        meta["renamed"] = list(ctx.rename)
    return messages, meta
