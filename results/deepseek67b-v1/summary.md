## Overall

*compliant*: signature kept and no existing code redefined (violations are dropped before testing); *valid*: tests pass and compliant; *reuses any*: calls the target helper or another repository function the input did not call (check these by hand).

| model | condition | instruction | n | applied | tests pass | compliant | valid | reuses helper | reuses any | valid & reuses helper | defines new helper | hallucinated import |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek-coder-6.7b-instruct | bm25 | generic | 129 | 91% (117/129) | 57% (74/129) | 69% (89/129) | 45% (58/129) | 33% (42/129) | 33% (42/129) | 19% (25/129) | 30% (39/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | bm25 | reuse | 129 | 97% (125/129) | 55% (71/129) | 72% (93/129) | 45% (58/129) | 47% (60/129) | 47% (61/129) | 24% (31/129) | 36% (46/129) | 2% (3/129) |
| deepseek-coder-6.7b-instruct | bm25_check | generic | 129 | 94% (121/129) | 45% (58/129) | 76% (98/129) | 37% (48/129) | 40% (52/129) | 47% (60/129) | 22% (29/129) | 15% (19/129) | 4% (5/129) |
| deepseek-coder-6.7b-instruct | bm25_check | reuse | 129 | 97% (125/129) | 43% (55/129) | 74% (96/129) | 35% (45/129) | 43% (55/129) | 46% (59/129) | 19% (25/129) | 19% (25/129) | 9% (12/129) |
| deepseek-coder-6.7b-instruct | dense | generic | 129 | 93% (120/129) | 60% (78/129) | 74% (96/129) | 48% (62/129) | 22% (28/129) | 22% (28/129) | 11% (14/129) | 36% (47/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | dense | reuse | 129 | 92% (119/129) | 56% (72/129) | 72% (93/129) | 42% (54/129) | 31% (40/129) | 33% (42/129) | 16% (20/129) | 34% (44/129) | 2% (2/129) |
| deepseek-coder-6.7b-instruct | file | generic | 129 | 84% (108/129) | 65% (84/129) | 53% (68/129) | 47% (60/129) | 18% (23/129) | 19% (25/129) | 9% (12/129) | 16% (20/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | file | reuse | 129 | 84% (108/129) | 63% (81/129) | 53% (69/129) | 43% (55/129) | 19% (24/129) | 21% (27/129) | 10% (13/129) | 18% (23/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | none | generic | 129 | 88% (114/129) | 45% (58/129) | 63% (81/129) | 36% (46/129) | 4% (5/129) | 4% (5/129) | 0% (0/129) | 48% (62/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | none | reuse | 129 | 89% (115/129) | 46% (59/129) | 64% (83/129) | 37% (48/129) | 5% (7/129) | 5% (7/129) | 1% (1/129) | 49% (63/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | oracle | generic | 129 | 96% (124/129) | 55% (71/129) | 72% (93/129) | 42% (54/129) | 36% (46/129) | 36% (47/129) | 18% (23/129) | 36% (46/129) | 2% (2/129) |
| deepseek-coder-6.7b-instruct | oracle | reuse | 129 | 96% (124/129) | 53% (68/129) | 72% (93/129) | 42% (54/129) | 45% (58/129) | 47% (60/129) | 24% (31/129) | 40% (51/129) | 2% (3/129) |
| deepseek-coder-6.7b-instruct | oracle_first | generic | 129 | 91% (117/129) | 53% (69/129) | 69% (89/129) | 43% (55/129) | 36% (47/129) | 36% (47/129) | 19% (25/129) | 29% (37/129) | 2% (2/129) |
| deepseek-coder-6.7b-instruct | oracle_first | reuse | 129 | 96% (124/129) | 58% (75/129) | 75% (97/129) | 48% (62/129) | 58% (75/129) | 58% (75/129) | 32% (41/129) | 29% (38/129) | 2% (3/129) |
| deepseek-coder-6.7b-instruct | oracle_hint | generic | 129 | 95% (123/129) | 64% (83/129) | 83% (107/129) | 57% (74/129) | 43% (55/129) | 43% (55/129) | 31% (40/129) | 22% (28/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | oracle_hint | reuse | 129 | 98% (127/129) | 60% (78/129) | 83% (107/129) | 50% (65/129) | 55% (71/129) | 56% (72/129) | 36% (46/129) | 25% (32/129) | 2% (3/129) |
| deepseek-coder-6.7b-instruct | oracle_last | generic | 129 | 96% (124/129) | 64% (82/129) | 76% (98/129) | 52% (67/129) | 36% (47/129) | 36% (47/129) | 24% (31/129) | 33% (43/129) | 1% (1/129) |
| deepseek-coder-6.7b-instruct | oracle_last | reuse | 129 | 95% (123/129) | 59% (76/129) | 73% (94/129) | 47% (60/129) | 43% (55/129) | 43% (56/129) | 26% (34/129) | 34% (44/129) | 1% (1/129) |


## Reuse funnel

Stages: helper in context → helper called (given in context) → tests pass (given called). Loss columns count tasks lost at each stage; the last column counts reuse without the helper in context (e.g. from training data).

| model | condition | instruction | helper in context | called (of in context) | pass (of called) | lost: not in context | lost: ignored | …of which reused another fn | lost: broken | called without context |
|---|---|---|---|---|---|---|---|---|---|---|
| deepseek-coder-6.7b-instruct | bm25 | generic | 76% (98/129) | 39% (38/98) | 66% (25/38) | 31 | 60 | 0 | 13 | 4 |
| deepseek-coder-6.7b-instruct | bm25 | reuse | 76% (98/129) | 58% (57/98) | 63% (36/57) | 31 | 41 | 1 | 21 | 3 |
| deepseek-coder-6.7b-instruct | bm25_check | generic | 76% (98/129) | 49% (48/98) | 65% (31/48) | 31 | 50 | 3 | 17 | 4 |
| deepseek-coder-6.7b-instruct | bm25_check | reuse | 76% (98/129) | 54% (53/98) | 57% (30/53) | 31 | 45 | 2 | 23 | 2 |
| deepseek-coder-6.7b-instruct | dense | generic | 54% (70/129) | 30% (21/70) | 76% (16/21) | 59 | 49 | 0 | 5 | 7 |
| deepseek-coder-6.7b-instruct | dense | reuse | 54% (70/129) | 44% (31/70) | 71% (22/31) | 59 | 39 | 0 | 9 | 9 |
| deepseek-coder-6.7b-instruct | file | generic | 62% (80/129) | 28% (22/80) | 86% (19/22) | 49 | 58 | 1 | 3 | 1 |
| deepseek-coder-6.7b-instruct | file | reuse | 62% (80/129) | 28% (22/80) | 91% (20/22) | 49 | 58 | 1 | 2 | 2 |
| deepseek-coder-6.7b-instruct | none | generic | 0% (0/129) | – | – | 129 | 0 | 0 | 0 | 5 |
| deepseek-coder-6.7b-instruct | none | reuse | 0% (0/129) | – | – | 129 | 0 | 0 | 0 | 7 |
| deepseek-coder-6.7b-instruct | oracle | generic | 100% (129/129) | 36% (46/129) | 59% (27/46) | 0 | 83 | 1 | 19 | 0 |
| deepseek-coder-6.7b-instruct | oracle | reuse | 100% (129/129) | 45% (58/129) | 64% (37/58) | 0 | 71 | 2 | 21 | 0 |
| deepseek-coder-6.7b-instruct | oracle_first | generic | 100% (129/129) | 36% (47/129) | 62% (29/47) | 0 | 82 | 0 | 18 | 0 |
| deepseek-coder-6.7b-instruct | oracle_first | reuse | 100% (129/129) | 58% (75/129) | 67% (50/75) | 0 | 54 | 0 | 25 | 0 |
| deepseek-coder-6.7b-instruct | oracle_hint | generic | 100% (129/129) | 43% (55/129) | 73% (40/55) | 0 | 74 | 0 | 15 | 0 |
| deepseek-coder-6.7b-instruct | oracle_hint | reuse | 100% (129/129) | 55% (71/129) | 73% (52/71) | 0 | 58 | 1 | 19 | 0 |
| deepseek-coder-6.7b-instruct | oracle_last | generic | 100% (129/129) | 36% (47/129) | 70% (33/47) | 0 | 82 | 0 | 14 | 0 |
| deepseek-coder-6.7b-instruct | oracle_last | reuse | 100% (129/129) | 43% (55/129) | 71% (39/55) | 0 | 74 | 1 | 16 | 0 |


## Retrieval of the helper (BM25 and dense, top k)

| model | condition | instruction | n | recall@k | MRR |
|---|---|---|---|---|---|
| deepseek-coder-6.7b-instruct | bm25 | generic | 129 | 76% (98/129) | 0.58 |
| deepseek-coder-6.7b-instruct | bm25 | reuse | 129 | 76% (98/129) | 0.58 |
| deepseek-coder-6.7b-instruct | dense | generic | 129 | 54% (70/129) | 0.37 |
| deepseek-coder-6.7b-instruct | dense | reuse | 129 | 54% (70/129) | 0.37 |


## Second turn: the model checks its own answer for re-implemented code

Each *_check answer next to the same model's first answer (condition without *_check*) on the same task. *kept first answer*: the reply had no code block, so the first answer was evaluated again.

| model | condition | instruction | n | valid & reuses helper: first answer | …after check | started calling helper | stopped calling helper | became invalid | became valid | kept first answer |
|---|---|---|---|---|---|---|---|---|---|---|
| deepseek-coder-6.7b-instruct | bm25_check | generic | 129 | 19% (25/129) | 22% (29/129) | 11 | 1 | 20 | 10 | 0% (0/129) |
| deepseek-coder-6.7b-instruct | bm25_check | reuse | 129 | 24% (31/129) | 19% (25/129) | 3 | 8 | 19 | 6 | 0% (0/129) |
