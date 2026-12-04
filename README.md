# Never Solve It Twice

**ContextCon: Remember Everything — Track 02 (Agentic Support)**

A multi-agent support desk where every fix a human approves becomes **shared memory in Meko**. The next time any agent sees the same problem, even phrased differently, for a different customer, or handled by a different agent, it finds the fix, checks it against this customer's logs, and applies it. It doesn't investigate again.

Everything runs at **$0**: Meko free tier plus a local LLM through [Ollama](https://ollama.com) (`qwen2.5:7b`). There are no paid APIs.

## What it shows

| Track 02 requirement | Where |
|---|---|
| Agents search shared memory + KB before working a ticket | two `knowledgebase_search` calls (runbooks; approved fixes) in [orchestrator.py](src/nst/orchestrator.py) → [triage.py](src/nst/agents/triage.py) |
| Resolved fixes stored as shared memory | `memory_add` + `memory_promote` after approval |
| Human escalation fixes fed back to agents | 3 root causes are unsolvable from tools/KB. A human fixes them once, and the agents reuse that fix afterwards |
| Faster / cheaper repeat resolution | [results/RESULTS.md](results/RESULTS.md), dashboard |
| One agent reusing another's fix | `resolver-a` and `resolver-b` alternate tickets; `cross_agent_reuse` metric |
| Synthetic set of 30+ tickets incl. repeats | 40 tickets, 12 root causes, 28 repeats ([data/](data/)) |
| *Bonus:* human-in-the-loop, only approved fixes saved | [human.py](src/nst/human.py). Rejected fixes are never written to memory |

## Architecture

```mermaid
flowchart LR
    T[Ticket] --> CS[Meko knowledge search<br/>runbooks + this run's approved fixes]
    CS --> TR[Triage agent]
    TR -- "matches an approved fix" --> V[Resolver: verify signal<br/>get_logs / get_config]
    V -- same root cause --> G{Signal guard<br/>no LLM}
    G -- signal present --> R1[Reply with remembered fix]
    G -- signal missing --> INV
    V -- no --> INV
    TR -- new problem --> INV[Resolver A/B: investigate<br/>diagnostic tools + KB]
    INV --> RV[Reviewer agent]
    RV -- evidence OK --> H{Human gate}
    RV -- weak evidence --> ESC[Escalate to Tier-2 human]
    H -- approve --> MEM[(Meko datapack<br/>memory_add → memory_promote)]
    H -- reject --> ESC
    ESC --> MEM
    MEM -. next ticket .-> CS
```

The Meko pieces this uses:

- **Datapack**: one shared datapack (`never-solve-it-twice`) holding the KB, the approved fixes and every trace.
- **Knowledge base**: 4 Parcelly runbooks, uploaded through the REST presigned-upload flow and searched with `knowledgebase_search`.
- **Memory → shared knowledge**: each approved fix is written with `memory_add` (under its author's `agent_id`), then `memory_promote`d into the datapack's shared knowledge. That's where every agent finds it, alongside the runbooks, via `knowledgebase_search`.
- **Conversations / traces**: one conversation per ticket. Each LLM step is logged with `conversation_add_message`, and its token cost with `track_token_usage`, so you can audit every decision in the Meko portal.
- **Auto-extracted learnings**: Meko also distills episodic memories from the traces. The desk treats these as context only and never as an approved fix (see "Design notes").

## Setup

```bash
# 1. Local LLM (free)
ollama pull qwen2.5:7b

# 2. Python env
python -m venv .venv && .venv/Scripts/activate      # Windows; use bin/activate on mac/linux
pip install -r requirements.txt                     # pinned to the versions behind the reported results
python -m pytest -q                                 # 36 fast tests, no LLM or network needed

# 3. Meko key (free tier): portal → Settings → API Keys
cp .env.example .env   # set MEKO_API_KEY=mko_tkn_...

# 4. Data + datapack
python scripts/generate_data.py          # 40 tickets / world / ground truth (already in data/)
python scripts/setup_datapack.py         # optional: shared demo datapack with the KB
```

## Run

```bash
python scripts/run.py --mode meko --auto-approve        # shared memory ON
python scripts/run.py --mode baseline --auto-approve    # same agents + KB, memory OFF
python scripts/report.py                                # -> results/RESULTS.md
streamlit run app/dashboard.py                          # charts + "explain a decision"
```

Leave off `--auto-approve` to act as the Tier-2 human yourself. You'll then approve or reject every new fix in the terminal, and type the fix for escalations.

`--auto-approve` simulates that human with ground truth, so evaluations are reproducible. The simulated human approves a fix only if it matches the known root cause, and supplies the correct fix and diagnostic signal on escalation.

`--no-guard` turns off the deterministic reuse guard (for ablation). `--offline` swaps Meko for an in-process fake, for development only.

## Results

40 tickets in the same order, with the same agents, model (`qwen2.5:7b`) and runbook context (both modes average 3.0 runbook snippets per repeat ticket). The only difference is whether shared memory is used. The 28 repeat tickets compare as follows:

| repeat tickets | no memory (baseline) | Meko shared memory |
|---|---|---|
| avg tokens / ticket | 5,856 | **3,482 (−41%)** |
| avg LLM calls / ticket | 6.9 | **4.4 (−36%)** |
| solved without a human | 61% | **96%** |
| human escalations | 11 | **1** |
| solved from memory | – | **25 / 28** |

Where the 27 correct Meko repeat answers came from: **17** reused a fix another agent found, **8** reused a fix a human wrote during an earlier escalation, and **2** were the agent's own fresh investigation. So part of the gain is human knowledge, taught once and then applied by agents. That's the point of the system, but it isn't the agents getting smarter.

- **Reuse precision is 25/25.** This is measured against ground truth: every reused fix came from a ticket with the same root cause. It doesn't rely on the keyword grader, which the simulated approver also uses.
- **10 cross-agent reuses**: a fix learned by `resolver-a` was applied by `resolver-b`, or the other way round.
- **First-time tickets cost slightly more in Meko mode** (6,356 vs 5,675 tokens), because triage also reads past-fix candidates. That cost is paid back from the first repeat.
- **Wall time is higher in Meko mode** (about 22 s vs 13 s per repeat ticket). Every LLM step is also written to Meko as an auditable trace. LLM compute time per repeat ticket is 17% lower.

Full tables are in [results/RESULTS.md](results/RESULTS.md), and the charts plus a per-ticket "explain this decision" view are in the dashboard.

## Design notes

- **Verify before reuse.** A remembered fix is applied only after the resolver confirms this customer shows the same diagnostic signal: one or two tool calls instead of a full investigation. Similar symptoms with different causes (webhook 401 vs API-key 401) don't get crossed.
- **A deterministic guard backs up the verifier.** A 7B model can say "same problem" when it isn't. After the verifier says yes, [guard.py](src/nst/guard.py) checks, with no LLM call, that this account's logs, config and regional status contain the distinctive tokens (error codes, config keys) of the remembered signal. If they don't, the desk investigates instead. Calibrated on earlier runs' evidence, it kept every correct reuse and vetoed 86% of wrong-root-cause pairings. It abstains on human-only signals. In the reported run the verifier made no mistakes, so the guard vetoed nothing.
- **Humans record the signal, too.** On escalation the human supplies the root cause, the fix and the diagnostic signal they relied on. A failed agent attempt's evidence is never stored as the signal.
- **The fix is reused verbatim** from memory. The agent can't paraphrase it into something wrong.
- **Provenance lives in the memory text** (`Ticket`, `Resolved by`, `Approved by`), because promoted memories become shared knowledge and don't keep metadata.
- **Why retrieval goes through shared knowledge.** We first used `context_search` (memory + KB). In practice the auto-extracted episodic memories crowded out the curated fixes, and once a fix is promoted it lives in shared knowledge, not private memory.
- **Two targeted searches, not one mixed one.** Meko reranks and cuts knowledge results at a relevance floor. With a single mixed query, fix records (including earlier runs' records in the shared datapack) took every slot, and 11 of 40 tickets got no runbook at all. Now one search is steered at runbook sections (`Parcelly Runbook section: …`) and one at this run's fix records (`RESOLVED SUPPORT ISSUE Run: <run_id> …`, which the hybrid keyword match picks up). Fix records are filtered out of runbook results in both modes, including the `search_runbook` tool, so the baseline can never see a stored fix. Baseline makes only the runbook search.
- **Curated vs auto-extracted memory.** Meko auto-extracts facts from conversation traces, such as "ticket T-2008 was received from …". These are useful context, but they aren't approved fixes. Only records carrying the `RESOLVED SUPPORT ISSUE` marker can be reused.
- **Run-scoped fixes on the free tier.** Promoted memories can't be deleted through MCP (only in the Cloud UI's Learnings tab), and the free tier caps how many datapacks you can ever create. So every fix record carries `Run: <run_id>`, and a Meko-mode run only reuses fixes from its own run. Each evaluation therefore starts from zero memory inside one datapack. Baseline mode ignores fix records entirely. With a paid tier, `--datapack fresh` gives each run its own datapack instead.
- **Short candidate labels.** Triage sees past fixes as `M1`, `M2`, … rather than UUIDs, because a 7B model copies long ids unreliably.
- **Small-model hardening.** It uses structured JSON outputs, normalizes `95` to `0.95`, caps tool loops, uses temperature 0, and restricts the verify step to two tools.
- **Free-tier guard.** `MEKO_CALL_BUDGET` aborts before metered Meko calls exceed a set budget. Baseline runs skip per-step trace logging.
- **Tests.** [tests/test_core.py](tests/test_core.py) covers fix-record parsing (including flattened promoted chunks), Meko result normalization, run-scoped retrieval, baseline isolation, the human signal, and the guard on every root cause and the look-alike pairs.

## Data

All data is synthetic. "Parcelly" is a fictional shipping SaaS. The 12 root causes are in [scripts/generate_data.py](scripts/generate_data.py); three of them (SSO clock skew, the Excel CSV BOM, and the billing-currency lock) need human knowledge.
