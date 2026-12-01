## Overall

*compliant*: signature kept and no existing code redefined (violations are dropped before testing); *valid*: tests pass and compliant; *reuses any*: calls the target helper or another repository function the input did not call (check these by hand).

| model | condition | instruction | n | applied | tests pass | compliant | valid | reuses helper | reuses any | valid & reuses helper | defines new helper | hallucinated import |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 129 | 98% (127/129) | 95% (122/129) | 98% (127/129) | 95% (122/129) | 14% (18/129) | 14% (18/129) | 13% (17/129) | 5% (7/129) | 0% (0/129) |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 129 | 95% (123/129) | 91% (118/129) | 95% (123/129) | 91% (118/129) | 35% (45/129) | 36% (46/129) | 33% (43/129) | 11% (14/129) | 2% (2/129) |


## Reuse funnel

Stages: helper in context → helper called (given in context) → tests pass (given called). Loss columns count tasks lost at each stage; the last column counts reuse without the helper in context (e.g. from training data).

| model | condition | instruction | helper in context | called (of in context) | pass (of called) | lost: not in context | lost: ignored | …of which reused another fn | lost: broken | called without context |
|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 50% (65/129) | 25% (16/65) | 94% (15/16) | 64 | 49 | 0 | 1 | 2 |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 72% (93/129) | 48% (45/93) | 96% (43/45) | 36 | 48 | 1 | 2 | 0 |


## Agentic search (condition agent)

The helper counts as in context once a grep result showed its definition line or read_file covered it. Loss columns split the funnel's *not in context* stage by how far the search got, and sum to n with *success*.

| model | condition | instruction | n | tool calls (mean) | budget used up | context limit hit | saw definition | read whole helper | lost: no tool call | lost: never saw name | lost: saw name, not definition | lost: ignored | lost: broken | success | called without seeing definition |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | generic | 129 | 5.9 | 2% (2/129) | 1% (1/129) | 50% (65/129) | 47% (61/129) | 0 | 41 | 23 | 49 | 1 | 15 | 2 |
| Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit | agent | reuse | 129 | 7.4 | 9% (11/129) | 0% (0/129) | 72% (93/129) | 64% (82/129) | 0 | 26 | 10 | 48 | 2 | 43 | 0 |
