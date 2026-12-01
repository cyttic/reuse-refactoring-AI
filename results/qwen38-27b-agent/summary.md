## Overall

*compliant*: signature kept and no existing code redefined (violations are dropped before testing); *valid*: tests pass and compliant; *reuses any*: calls the target helper or another repository function the input did not call (check these by hand).

| model | condition | instruction | n | applied | tests pass | compliant | valid | reuses helper | reuses any | valid & reuses helper | defines new helper | hallucinated import |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.8-27B-INT4 | agent | generic | 129 | 98% (126/129) | 88% (114/129) | 96% (124/129) | 87% (112/129) | 58% (75/129) | 58% (75/129) | 55% (71/129) | 37% (48/129) | 0% (0/129) |
| Qwen3.8-27B-INT4 | agent | reuse | 129 | 89% (115/129) | 77% (99/129) | 89% (115/129) | 77% (99/129) | 74% (96/129) | 76% (98/129) | 71% (92/129) | 6% (8/129) | 0% (0/129) |


## Reuse funnel

Stages: helper in context → helper called (given in context) → tests pass (given called). Loss columns count tasks lost at each stage; the last column counts reuse without the helper in context (e.g. from training data).

| model | condition | instruction | helper in context | called (of in context) | pass (of called) | lost: not in context | lost: ignored | …of which reused another fn | lost: broken | called without context |
|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.8-27B-INT4 | agent | generic | 88% (113/129) | 65% (74/113) | 97% (72/74) | 16 | 39 | 0 | 2 | 1 |
| Qwen3.8-27B-INT4 | agent | reuse | 95% (122/129) | 78% (95/122) | 96% (91/95) | 7 | 27 | 1 | 4 | 1 |


## Agentic search (condition agent)

The helper counts as in context once a grep result showed its definition line or read_file covered it. Loss columns split the funnel's *not in context* stage by how far the search got, and sum to n with *success*.

| model | condition | instruction | n | tool calls (mean) | budget used up | context limit hit | saw definition | read whole helper | lost: no tool call | lost: never saw name | lost: saw name, not definition | lost: ignored | lost: broken | success | called without seeing definition |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.8-27B-INT4 | agent | generic | 129 | 7.5 | 44% (57/129) | 1% (1/129) | 88% (113/129) | 85% (110/129) | 0 | 11 | 5 | 39 | 2 | 72 | 1 |
| Qwen3.8-27B-INT4 | agent | reuse | 129 | 8.5 | 54% (70/129) | 0% (0/129) | 95% (122/129) | 95% (122/129) | 0 | 4 | 3 | 27 | 4 | 91 | 1 |
