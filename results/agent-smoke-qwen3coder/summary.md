## Overall

*compliant*: signature kept and no existing code redefined (violations are dropped before testing); *valid*: tests pass and compliant; *reuses any*: calls the target helper or another repository function the input did not call (check these by hand).

| model | condition | instruction | n | applied | tests pass | compliant | valid | reuses helper | reuses any | valid & reuses helper | defines new helper | hallucinated import |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 2 | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 0% (0/2) | 0% (0/2) | 0% (0/2) | 0% (0/2) | 0% (0/2) |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 2 | 100% (2/2) | 100% (2/2) | 100% (2/2) | 100% (2/2) | 50% (1/2) | 50% (1/2) | 50% (1/2) | 50% (1/2) | 0% (0/2) |


## Reuse funnel

Stages: helper in context → helper called (given in context) → tests pass (given called). Loss columns count tasks lost at each stage; the last column counts reuse without the helper in context (e.g. from training data).

| model | condition | instruction | helper in context | called (of in context) | pass (of called) | lost: not in context | lost: ignored | …of which reused another fn | lost: broken | called without context |
|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 100% (2/2) | 0% (0/2) | – | 0 | 2 | 0 | 0 | 0 |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 100% (2/2) | 50% (1/2) | 100% (1/1) | 0 | 1 | 0 | 0 | 0 |


## Agentic search (condition agent)

The helper counts as in context once a grep result showed its definition line or read_file covered it. Loss columns split the funnel's *not in context* stage by how far the search got, and sum to n with *success*.

| model | condition | instruction | n | tool calls (mean) | budget used up | context limit hit | saw definition | read whole helper | lost: no tool call | lost: never saw name | lost: saw name, not definition | lost: ignored | lost: broken | success | called without seeing definition |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 2 | 4.5 | 0% (0/2) | 0% (0/2) | 100% (2/2) | 100% (2/2) | 0 | 0 | 0 | 2 | 0 | 0 | 0 |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 2 | 5.5 | 0% (0/2) | 0% (0/2) | 100% (2/2) | 100% (2/2) | 0 | 0 | 0 | 1 | 0 | 1 | 0 |
