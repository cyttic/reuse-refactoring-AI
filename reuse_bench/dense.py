"""Dense retrieval (condition C2): rank repository functions by embedding similarity to the target.

Rankings are computed once and stored in a small JSON file, so generation needs no embedding model:

    python -m reuse_bench.dense --tasks data/tasks/*.jsonl --out data/retrieval/dense_rankings.json

Same corpus and query as BM25 (every repository function except the target itself; the query is the
mutated target function), so the two conditions differ only in the retriever. The embedding model
is Qwen3-Embedding-0.6B with last-token pooling, as in its model card; documents get no instruction,
the query a neutral one that does not mention reuse or duplication.
"""
from __future__ import annotations

import argparse
import os
import json
import time
from pathlib import Path

from .index import RepoIndex
from .prompting import TaskContext, load_tasks
from .retrieval import repo_snippets

MODEL = "Qwen/Qwen3-Embedding-0.6B"
QUERY_INSTRUCTION = "Given a Python function, retrieve relevant code from the same repository"
TOP = 50    # stored per task; the prompt uses the first k


class Embedder:
    def __init__(self, model: str, max_length: int, batch_size: int):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(model, padding_side="left")
        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = getattr(torch, os.environ.get("DENSE_DTYPE", "float16" if device == "cuda" else "float32"))
        self.model = AutoModel.from_pretrained(model, dtype=dtype).to(device).eval()
        self.max_length, self.batch_size, self.device = max_length, batch_size, device

    def __call__(self, texts: list[str]):
        torch = self.torch
        out = []
        # Longest texts first: batches of similar length waste less padding.
        order = sorted(range(len(texts)), key=lambda i: -len(texts[i]))
        for start in range(0, len(order), self.batch_size):
            batch = [texts[i] for i in order[start: start + self.batch_size]]
            enc = self.tok(batch, padding=True, truncation=True, max_length=self.max_length,
                           return_tensors="pt").to(self.device)
            with torch.no_grad():
                hidden = self.model(**enc).last_hidden_state
            vectors = torch.nn.functional.normalize(hidden[:, -1].float(), dim=-1)   # left padding: last token
            out += list(zip(order[start: start + self.batch_size], vectors.cpu()))
        out.sort(key=lambda pair: pair[0])
        return torch.stack([v for _, v in out])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tasks", type=Path, nargs="+", required=True)
    parser.add_argument("--repos-dir", type=Path, default=Path("data/repos"))
    parser.add_argument("--out", type=Path, default=Path("data/retrieval/dense_rankings.json"))
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--max-length", type=int, default=1024, help="tokens per snippet / query")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--query-instruction", default=QUERY_INSTRUCTION, help="empty: plain code query")
    args = parser.parse_args(argv)

    embed = Embedder(args.model, args.max_length, args.batch_size)
    tasks = load_tasks(args.tasks)
    rankings: dict[str, list] = {}
    by_repo: dict[str, list[dict]] = {}
    for task in tasks:
        by_repo.setdefault(task["repo"], []).append(task)
    t0 = time.time()
    for repo, repo_tasks in by_repo.items():
        root = args.repos_dir / repo
        index = RepoIndex.build(root)
        snippets = repo_snippets(index)
        docs = embed([s.source for s in snippets])
        row = {(s.origin, s.path, s.source): i for i, s in enumerate(snippets)}
        hits = 0
        for task in repo_tasks:
            ctx = TaskContext(task, root, index)
            prefix = f"Instruct: {args.query_instruction}\nQuery:" if args.query_instruction else ""
            query = embed([prefix + ctx.function_source])[0]
            # ctx.snippets is the corpus without the target; stored indices refer to ctx.snippets.
            scores = docs[[row[(s.origin, s.path, s.source)] for s in ctx.snippets]] @ query
            order = scores.argsort(descending=True)[:TOP].tolist()
            rankings[task["id"]] = [[i, ctx.snippets[i].origin] for i in order]
            hits += task["helper_qualname"] in [ctx.snippets[i].origin for i in order[:5]]
        print(f"{repo}: {len(snippets)} functions, {len(repo_tasks)} tasks, helper in top 5: {hits} "
              f"({time.time() - t0:.0f}s)")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"model": args.model, "query_instruction": args.query_instruction,
                                    "max_length": args.max_length, "rankings": rankings}, indent=0) + "\n")
    print(f"wrote {args.out}: {len(rankings)} tasks")


if __name__ == "__main__":
    main()
