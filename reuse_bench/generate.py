"""GPU stage: generate refactorings for every task x condition x instruction with an open model.

    python -m reuse_bench.generate --tasks data/tasks/*.jsonl --model Qwen/Qwen2.5-Coder-7B-Instruct \
        --out results/<run>/generations.jsonl

Resumable: prompts already present in --out are skipped.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from pathlib import Path

from .index import RepoIndex
from .prompting import (AGENT_CONDITIONS, CHECK_CONDITIONS, CONDITIONS, INSTRUCTIONS, TaskContext, build_prompt,
                        check_messages, load_tasks)


def prompt_hash(messages: list[dict]) -> str:
    return hashlib.sha256(json.dumps(messages).encode()).hexdigest()


class GenerationFailed(str):
    """Returned instead of an output when one prompt cannot be generated; the text is the reason."""


class VLLMBackend:
    def __init__(self, args):
        import vllm
        from vllm import LLM, SamplingParams
        print(f"vllm {vllm.__version__}")
        extra = {}
        if args.text_only:
            # Multimodal checkpoints (e.g. Qwen3.8): reserve no memory for images or video.
            extra["limit_mm_per_prompt"] = {"image": 0, "video": 0}
        if args.kv_cache_dtype:
            extra["kv_cache_dtype"] = args.kv_cache_dtype
        self.llm = LLM(model=args.model, max_model_len=args.max_model_len, seed=args.seed,
                       gpu_memory_utilization=args.gpu_memory_utilization,
                       quantization=args.quantization, enforce_eager=args.enforce_eager,
                       trust_remote_code=True, **extra)
        self.params = SamplingParams(temperature=args.temperature, max_tokens=args.max_tokens, seed=args.seed)
        # Thinking models answer directly, like the other models (ignored by templates without the switch).
        self.template_kwargs = {"enable_thinking": False} if args.no_thinking else None
        try:    # vLLM >= 0.2x reports bad requests (e.g. too-long prompts) as VLLMClientError, not ValueError
            from vllm.exceptions import VLLMClientError
            self.request_errors = (ValueError, VLLMClientError)
        except ImportError:
            self.request_errors = (ValueError,)

    def _chat(self, conversations: list[list[dict]]) -> list[str]:
        outputs = self.llm.chat(conversations, self.params, use_tqdm=True,
                                chat_template_kwargs=self.template_kwargs)
        return [o.outputs[0].text for o in outputs]

    def generate(self, conversations: list[list[dict]]) -> list[str]:
        try:
            return self._chat(conversations)
        except self.request_errors:
            # One bad prompt (e.g. longer than --max-model-len) fails the whole batch: retry one by one.
            texts = []
            for messages in conversations:
                try:
                    texts += self._chat([messages])
                except self.request_errors as exc:
                    texts.append(GenerationFailed(f"generation failed: {str(exc)[:200]}"))
            return texts


class HFBackend:
    """Fallback when vLLM cannot be installed; much slower (one prompt at a time)."""

    def __init__(self, args):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.torch = torch
        print(f"loading {args.model} (downloads on first use) ...")
        self.tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
        # sdpa avoids materialising the full attention matrix for long prompts
        self.model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype="auto", device_map="auto",
                                                          attn_implementation="sdpa", trust_remote_code=True)
        offloaded = {d for d in getattr(self.model, "hf_device_map", {}).values() if d in ("cpu", "disk")}
        if offloaded:
            print(f"WARNING: part of the model is on {offloaded}, generation will be very slow. "
                  "Free GPU memory (nvidia-smi) or use a smaller/quantized model.")
        print(f"model loaded on {self.model.device}")
        self.args = args

    def generate(self, conversations: list[list[dict]]) -> list[str]:
        texts = []
        for i, messages in enumerate(conversations, 1):
            t0 = time.time()
            # return_dict=True gives the same type on old and new transformers versions
            inputs = self.tok.apply_chat_template(messages, add_generation_prompt=True, return_dict=True,
                                                  return_tensors="pt").to(self.model.device)
            n_in = inputs["input_ids"].shape[1]
            sample = self.args.temperature > 0
            try:
                with self.torch.no_grad():
                    out = self.model.generate(**inputs, max_new_tokens=self.args.max_tokens, do_sample=sample,
                                              temperature=self.args.temperature if sample else None,
                                              pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
            except self.torch.OutOfMemoryError:
                # Very long prompts do not fit for models without grouped-query attention; record and go on.
                del inputs
                self.torch.cuda.empty_cache()
                texts.append(GenerationFailed("out of GPU memory"))
                print(f"    prompt {i}/{len(conversations)}: {n_in} tokens in, OUT OF GPU MEMORY (skipped)")
                continue
            texts.append(self.tok.decode(out[0, n_in:], skip_special_tokens=True))
            print(f"    prompt {i}/{len(conversations)}: {n_in} tokens in, "
                  f"{out.shape[1] - n_in} out, {time.time() - t0:.0f}s")
            del out, inputs
            self.torch.cuda.empty_cache()
        return texts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tasks", type=Path, nargs="+", required=True)
    parser.add_argument("--repos-dir", type=Path, default=Path("data/repos"))
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--instructions", default=",".join(INSTRUCTIONS))
    parser.add_argument("--k", type=int, default=5, help="retrieved snippets for bm25")
    parser.add_argument("--limit", type=int, help="only the first N tasks (for smoke tests)")
    parser.add_argument("--backend", choices=["vllm", "hf", "agent"], default="vllm",
                        help="agent: condition `agent` against a running vLLM server (see reuse_bench.agent)")
    parser.add_argument("--max-model-len", type=int, default=16384)
    parser.add_argument("--max-file-chars", type=int, default=30000)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--quantization", default=None, help="e.g. awq; usually auto-detected")
    parser.add_argument("--gpu-memory-utilization", type=float, default=0.90)
    parser.add_argument("--no-thinking", action="store_true", help="disable thinking mode (Qwen3.x chat templates)")
    parser.add_argument("--text-only", action="store_true", help="multimodal checkpoint: no image/video memory")
    parser.add_argument("--enforce-eager", action="store_true", help="vLLM: no CUDA graphs (saves ~1 GB GPU memory)")
    parser.add_argument("--kv-cache-dtype", help="vLLM: e.g. bfloat16 to override a checkpoint's fp8 KV cache "
                        "(fp8 KV on Ampere GPUs needs FlashInfer, which compiles with nvcc)")
    parser.add_argument("--no-system-prompt", action="store_true", help="for chat templates without a system role")
    parser.add_argument("--rename-helper", action="store_true",
                        help="contamination check: show the helper under a neutral name (tasks whose helper "
                             "name is not unique are skipped)")
    parser.add_argument("--chunk", type=int, default=64, help="prompts per batch written to disk")
    parser.add_argument("--dense-rankings", type=Path, default=Path("data/retrieval/dense_rankings.json"),
                        help="condition dense: rankings from reuse_bench.dense")
    parser.add_argument("--server-url", default="http://localhost:8011/v1", help="agent: vLLM server")
    parser.add_argument("--served-model-name", default="agent", help="agent: model name on the server")
    parser.add_argument("--workers", type=int, default=4, help="agent: episodes run in parallel")
    parser.add_argument("--agent-steps", type=int, default=12, help="agent: tool calls per episode")
    parser.add_argument("--dry-run", action="store_true", help="build prompts only, no model")
    args = parser.parse_args(argv)

    tasks = load_tasks(args.tasks)[: args.limit]
    conditions, instructions = args.conditions.split(","), args.instructions.split(",")
    agentic = [c for c in conditions if c in AGENT_CONDITIONS]
    if (args.backend == "agent") != bool(agentic) or (agentic and len(agentic) != len(conditions)):
        parser.error("condition `agent` runs alone and only with --backend agent")
    dense = None
    if "dense" in conditions:
        dense = json.loads(args.dense_rankings.read_text())
        print(f"dense rankings: {args.dense_rankings} ({dense['model']})")
    done = set()
    previous: dict[tuple, dict] = {}
    if args.out.exists():
        for r in map(json.loads, args.out.read_text().splitlines()):
            done.add((r["task_id"], r["condition"], r["instruction"]))
            previous[(r["task_id"], r["condition"], r["instruction"])] = r
    if args.rename_helper and any(c in CHECK_CONDITIONS for c in conditions):
        parser.error("check conditions continue un-renamed conversations; run them without --rename-helper")

    indexes: dict[str, RepoIndex] = {}
    jobs = []
    not_renamable = 0
    missing_first: list[str] = []   # check conditions: base answer not in --out yet
    changed_first: list[str] = []   # ... or its prompt differs from what this code builds now
    for task in tasks:
        repo_root = args.repos_dir / task["repo"]
        if task["repo"] not in indexes:
            indexes[task["repo"]] = RepoIndex.build(repo_root)
        ctx = TaskContext(task, repo_root, indexes[task["repo"]])
        if dense is not None:
            ctx.dense_ranking = dense["rankings"].get(task["id"])
        if args.rename_helper and ctx.rename is None:
            not_renamable += 1
            continue
        for condition in conditions:
            for instruction in instructions:
                if (task["id"], condition, instruction) in done:
                    continue
                base = condition.removesuffix("_check") if condition in CHECK_CONDITIONS else condition
                messages, meta = build_prompt(ctx, base, instruction, args.k, args.max_file_chars,
                                              system_prompt=not args.no_system_prompt,
                                              rename_helper=args.rename_helper, agent_steps=args.agent_steps)
                if condition in CHECK_CONDITIONS:
                    # Second turn after this model's own answer under the base condition, from this run.
                    first = previous.get((task["id"], base, instruction))
                    if first is None:
                        missing_first.append(f"{task['id']} {base} {instruction}")
                        continue
                    if first["prompt_sha256"] != prompt_hash(messages) or first["model"] != args.model:
                        changed_first.append(f"{task['id']} {base} {instruction}")
                        continue
                    messages = check_messages(messages, first["output"], task["caller_qualname"])
                    meta.update(first_output=first["output"], first_prompt_sha256=first["prompt_sha256"],
                                **({"first_error": first["error"]} if first.get("error") else {}))
                jobs.append(({"task_id": task["id"], "condition": condition, "instruction": instruction,
                              "model": args.model, **meta, "prompt_sha256": prompt_hash(messages)},
                             messages, ctx, indexes[task["repo"]]))
    if args.rename_helper:
        print(f"{not_renamable} tasks skipped: helper name not unique or common")
    if missing_first or changed_first:
        raise SystemExit(f"check conditions: {len(missing_first)} first-turn answers missing from {args.out} "
                         f"(run the base condition first), {len(changed_first)} built from a different prompt "
                         f"than this code builds; e.g. {(missing_first + changed_first)[:3]}")
    print(f"{len(tasks)} tasks, {len(jobs)} prompts to generate ({len(done)} already done)")
    if args.dry_run or not jobs:
        if jobs:
            print(jobs[0][1][-1]["content"][:3000])
        return

    if args.backend == "agent":
        from .agent import run_agent_jobs
        run_agent_jobs(args, jobs)
        return
    backend = VLLMBackend(args) if args.backend == "vllm" else HFBackend(args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(jobs), args.chunk):
        chunk = jobs[start: start + args.chunk]
        t0 = time.time()
        texts = backend.generate([messages for _, messages, *_ in chunk])
        seconds = round((time.time() - t0) / len(chunk), 2)
        with args.out.open("a", encoding="utf-8") as fh:
            for (record, *_), text in zip(chunk, texts):
                failed = isinstance(text, GenerationFailed)
                error = {"error": str(text)} if failed else {}
                fh.write(json.dumps({**record, "output": "" if failed else text, **error,
                                     "seconds_per_prompt": seconds}) + "\n")
        # Full prompts are large; keep them compressed next to the generations (appending gzip members is valid).
        with gzip.open(args.out.with_name("prompts.jsonl.gz"), "at", encoding="utf-8") as fh:
            for record, messages, *_ in chunk:
                fh.write(json.dumps({"prompt_sha256": record["prompt_sha256"], "messages": messages}) + "\n")
        print(f"  {start + len(chunk)}/{len(jobs)} prompts ({time.time() - t0:.0f}s for this chunk)")


if __name__ == "__main__":
    main()
