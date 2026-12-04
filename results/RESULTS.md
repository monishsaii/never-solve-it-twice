# Results: Never Solve It Twice

Meko run: `meko-a8476c.jsonl` · Baseline run: `baseline-e623cd.jsonl`
Model: local Ollama (cost $0; tokens are the cost proxy).

Column notes:
- **agent_correct**: the answer the agents produced (their own diagnosis, or a fix reused from memory) matched ground truth, before any human wrote a fix.
- **solved_without_human**: closed by the agents with a correct fix; no human had to write one.
- **avg_runbook_hits**: runbook snippets triage received (both modes should get the same context).
- **avg_seconds** is wall time, including Meko network calls and per-step trace logging (meko mode only); **avg_llm_seconds** is model compute time.

### Meko: first-time vs repeat tickets

| | tickets | avg_tokens | avg_llm_calls | avg_tool_steps | avg_llm_seconds | avg_seconds | agent_correct | solved_without_human | human_escalations | reused | avg_runbook_hits |
|---|---|---|---|---|---|---|---|---|---|---|---|
| first-time | 12 | 6356.0 | 7.17 | 3.08 | 15.47 | 36.88 | 0.583 | 0.583 | 5 | 0 | 2.58 |
| repeat | 28 | 3482.0 | 4.39 | 2.14 | 8.51 | 22.42 | 0.964 | 0.964 | 1 | 25 | 3.0 |
| all | 40 | 4345.0 | 5.22 | 2.42 | 10.6 | 26.76 | 0.85 | 0.85 | 6 | 25 | 2.88 |

### Repeat tickets: baseline (no memory) vs Meko shared memory

| | tickets | avg_tokens | avg_llm_calls | avg_tool_steps | avg_llm_seconds | avg_seconds | agent_correct | solved_without_human | human_escalations | reused | avg_runbook_hits |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 28 | 5856.0 | 6.86 | 2.86 | 10.2 | 13.04 | 0.607 | 0.607 | 11 | 0 | 3.0 |
| meko | 28 | 3482.0 | 4.39 | 2.14 | 8.51 | 22.42 | 0.964 | 0.964 | 1 | 25 | 3.0 |

### All tickets

| | tickets | avg_tokens | avg_llm_calls | avg_tool_steps | avg_llm_seconds | avg_seconds | agent_correct | solved_without_human | human_escalations | reused | avg_runbook_hits |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 40 | 5801.0 | 6.88 | 2.88 | 10.27 | 13.14 | 0.6 | 0.6 | 16 | 0 | 2.88 |
| meko | 40 | 4345.0 | 5.22 | 2.42 | 10.6 | 26.76 | 0.85 | 0.85 | 6 | 25 | 2.88 |

### Headline (repeat tickets)

- Tokens per ticket: **41% fewer**
- LLM calls per ticket: **36% fewer**
- LLM compute time per ticket: **17% less**
- Solved without a human: 61% → **96%**
- Agent answer correct: 61% → **96%**. Of the Meko run's 27 correct repeat answers, 2 came from the agent's own investigation, 17 from reusing a fix another agent found, and 8 from reusing a fix a human wrote during an earlier escalation.
- Human escalations: 11 → **1**

- Cross-agent reuse (fix learned by one resolver, reused by the other): **10**
- Repeats solved from a human-escalation fix: **8**
- Reuse precision: **25/25** reused fixes came from a ticket with the same ground-truth root cause (checked against ground truth, not the keyword grader).
- Reuse guard vetoes (verifier said "same problem" but this account lacks the remembered signal): **0**

### Avg tokens per root cause (Meko run)

| root_cause   |   first-time |   repeat |
|:-------------|-------------:|---------:|
| RC01         |         9154 |     3198 |
| RC02         |         6341 |     4236 |
| RC03         |         5565 |     2999 |
| RC04         |         5306 |     4238 |
| RC05         |         6395 |     4707 |
| RC06         |         6434 |     3310 |
| RC07         |         6470 |     2966 |
| RC08         |         5972 |     3226 |
| RC09         |         5944 |     3152 |
| RC10         |         6044 |     3059 |
| RC11         |         6576 |     3013 |
| RC12         |         6073 |     2961 |
