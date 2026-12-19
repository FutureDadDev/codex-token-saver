# Codex Token Saver v0.3.0-beta

**Code smarter. Spend fewer tokens.**

Maintained by [FutureDadDev](https://github.com/FutureDadDev). Experimental test patch. See the [validation results and limitations](PROJECT_STATUS.md) and [testing guide](V0.3.0-TESTING.md).

Independent local Python 3.10+ client for Codex app-server. It chooses the model and reasoning effort **before** each user turn, using local rules (no inference call for routing). Codex itself still consumes your normal applicable usage. No external Python packages. Not an official OpenAI product; no installation or modification of Codex itself is performed.

## How Does It Work?

### The idea in plain English

Think of the router as a dispatcher between you and Codex. You type a request into the router's terminal, and it decides which available model and reasoning effort are appropriate **before** asking Codex to perform the task. A small label change does not automatically need the same reasoning budget as a database security review. The goal is to use the least resource-intensive route that can complete the task correctly, while keeping higher-risk work on a stronger route.

The router is a separate client, not an extension that intercepts the official Codex desktop app. It uses your existing Codex CLI authentication and communicates with the Codex app-server. It does not call another AI model to classify your requests.

### Architecture and execution flow

```mermaid
flowchart TD
    A[User request or CLI command] --> B{Opted-in exact local replacement?}
    B -->|Yes| C[Validate file and unique match]
    C --> D{Write authorized for this mode?}
    D -->|No| E[Report preview status]
    D -->|Yes| F[Perform local replacement and log action]
    B -->|No| G[Local rule-based classifier]
    G --> H[Risk, scope, task type, prior tier and override]
    H --> I[Select low, visual, medium or high tier]
    I --> J[Match configured model and effort to live catalog]
    J --> K{Compatible model available?}
    K -->|No| L[Stop and report configuration error]
    K -->|Yes| M[Start or reuse Codex thread]
    M --> N[Send turn with selected model and effort]
    N --> O[Monitor output, status and usage]
    O --> P[Record telemetry]
    P --> Q{Eligible opt-in escalation?}
    Q -->|Yes, once| R[Send stronger same-thread follow-up]
    R --> S[Record follow-up telemetry and report result]
    Q -->|No| T[Report result or failure]
```

1. **Receive a request.** The terminal accepts natural-language prompts in English or Taglish, or explicit CLI commands. An explicit `--replace` operation takes a separate deterministic path without starting Codex.
2. **Classify locally.** Regular expressions check the wording for sensitive operations, broad scope, visual analysis, implementation, simple edits and follow-ups. Risk and broad-scope checks come first. Unknown tasks normally use the medium tier. This classifier is heuristic, not an AI assessment of the actual codebase; it can misclassify requests.
3. **Choose a model and effort.** The client queries `model/list`, checks eligibility and applies the routing policy. If configured candidates are unavailable, it tries the catalog's compatible default, then stops with an error if there is no match.
4. **Preserve the session.** The first AI request creates a Codex thread with `thread/start`. Later requests reuse the same thread ID and specify the chosen model and effort through `turn/start`. This lets a later turn use a different model without deliberately discarding the existing conversation. Codex manages its own context; the router does not guarantee that every prior token is retained or eliminate the cost of long histories. `/new` explicitly begins an unrelated thread, and `--resume` reopens a known thread.
5. **Execute within the selected permissions.** The router requests read-only mode by default. `--write` permits workspace edits using Codex's workspace-write sandbox. Server approval requests are denied, not automatically granted. The explicit local replacement path is outside that sandbox and has its own validation rules.
6. **Monitor and record.** The client streams the response, observes completion and usage events, and records metadata to `logs/usage.jsonl`. An optional `--token-limit` requests interruption after an observed usage threshold; it cannot guarantee a hard spending cap.
7. **Escalate only when eligible.** With `--auto-escalate`, a completed read-only turn ending in `[ROUTER:ESCALATE]` can trigger one stronger follow-up if the other conditions are satisfied (no observed execution tools, manual override, budget interruption or token limit). Low routes escalate to medium; visual and medium routes escalate to high. This is a new turn, not a model change during inference. Failed writes are not replayed automatically.

### Example: different requests in the same session

Start the router in a trusted project:

```powershell
py -3 router.py --workspace "D:\YourProject" --write
```

Illustrative routing decisions (actual model IDs and supported efforts depend on the account catalog):

| Your request | Route | Why |
|---|---|---|
| `Palitan mo yung text ng title` | Low | Explicit bounded text edit |
| `Change the button color to blue` | Low | Small presentation change |
| `Add animation to the overlay` | Medium | Implementation work |
| `Fix a rendering bug` | Medium | Debugging work |
| `Analyze the screenshot` | Visual | Visual-analysis wording; attach the actual image with `--image` when needed |
| `Fix Supabase RLS security` | High | Security-sensitive work |
| `Refactor the entire codebase` | High | Broad scope |
| `Continue` after a high-tier task | High | Continuation inherits the previous tier |

These decisions are based on local rules, not measured task difficulty. For example, a text change mentioning authentication is intentionally routed high. A request to change UI text in a source file still uses Codex; ordinary natural-language prompts do **not** automatically enter the zero-token path.

Try the classifier without sending an AI request:

```powershell
py -3 router.py --dry-run "Change the button text to Save"
py -3 router.py --dry-run "Fix Supabase RLS security"
```

Dry-run reports the selected tier, reason and configured candidates; it does not verify the live model catalog. Use `--models` to inspect that catalog separately.

### Example: zero-token editing

If you know the exact file, old string and new string, the router can make an ordinary document edit locally without any AI inference:

```powershell
# Validate the operation and report preview status; no write
py -3 router.py --workspace "D:\YourProject" --replace README.md "Old Title" "New Title"
# Explicitly apply the edit
py -3 router.py --workspace "D:\YourProject" --replace README.md "Old Title" "New Title" --write --apply-local
```

The current preview reports validation status and match count, not a full diff. The local engine requires exactly one match in a permitted ordinary UTF-8 document. It rejects duplicate matches, unsupported file types and unsafe paths rather than guessing. Review the resulting Git diff after applying. Code changes, semantic rewrites and ambiguous edits belong on the Codex route.

### Where token savings come from

| Mechanism | Potential benefit | Important trade-off |
|---|---|---|
| Local classification | No additional model call to select a route | Rules are imperfect |
| Explicit local replacement | Zero AI tokens for supported edits | Limited to deterministic document operations |
| Model selection | May reduce cost or usage consumption for easy work | Models may tokenize or perform differently; cheaper is not always fewer tokens |
| Reasoning effort selection | May reduce unnecessary reasoning tokens | Difficult tasks may need greater effort |
| Narrow scope guidance | Encourages targeted work and proportionate verification | Guidance itself adds a small amount of input |
| Explicit fresh thread | Can avoid carrying unrelated conversation history | Loses the previous thread's active context |
| Bounded escalation | Avoids unlimited retries and permits stronger follow-up when needed | A second turn adds usage |
| Usage monitoring | Makes observed consumption measurable | Telemetry is not a billing or quota guarantee |

A smaller model does not automatically consume fewer total tokens or subscription credits. An incorrect cheap-model answer that requires repeated retries can cost more than a correct stronger-model answer. Measure total usage per **successful task**, including retries, and compare equivalent acceptance criteria. See the benchmark plan below. Actual savings are not yet established by a live benchmark.

### What happens when something goes wrong?

- **Model unavailable.** The router tries configured candidates and then the advertised default, subject to capability checks. Selection happens before execution. Failed writes are never retried automatically.
- **Unexpected complexity:** a model can request escalation using the marker. Automatic escalation is optional, read-only and bounded to one follow-up; otherwise you choose a stronger route yourself, for example `/high Investigate the previous issue`.
- **Sensitive or broad request:** the high-tier risk floor overrides a lower manual tier. The router does not guarantee that its keyword rules catch every sensitive operation.
- **Usage threshold:** when the server reports an eligible threshold crossing, the router requests an interruption. Late or missing telemetry can prevent timely interruption.
- **Interrupted or failed write:** inspect the workspace and Git diff before retrying. No automatic rollback or replay is provided.

The current beta has offline regression tests and an opt-in live routing benchmark with exact answer checks. Native desktop integration, learned routing, automatic context compaction and quota-aware routing remain future work.

## Quick start (Windows PowerShell)

Extract the ZIP, open PowerShell in this folder:

```powershell
codex --version
codex login status
py -3 -m unittest discover -s tests -v
py -3 router.py --dry-run "Palitan mo yung text"
py -3 router.py --models
py -3 router.py --workspace "D:\YourProject"
```

Read-only by default. Add `--write` to allow Codex workspace edits, with network access disabled in its workspace-write sandbox. The client denies interactive server requests, never auto-approves. Review Git diffs; trusted project hooks/MCP tools may have additional capabilities outside the shell sandbox. Only use trusted workspaces and configurations. This is not a replacement for OS isolation. Install Codex from https://developers.openai.com/codex/cli/ if required. Existing CLI authentication is used. No API key entry in router.

```powershell
py -3 router.py --workspace "D:\YourProject" --write
```

### Routing

| Route | Preferred model (if catalog supports it) | Typical task |
|---|---|---|
| local | Python only | Explicit unique text replacement in document |
| low | GPT-6 Luna / low | Bounded copy/label/format edits |
| visual | GPT-6.1 Terra / medium | Image interpretation |
| medium | GPT-6.2 Sol / medium | Feature work, ordinary bugs, ambiguous scope |
| high | GPT-6.3 Astra / high | Security, broad scope, complex problems |

`config.json` lists ordered candidates and desired effort. Inspect account availability with `--models`. High risk overrides lower manual tiers and requires high or stronger effort. Unknown tasks normally use medium. Classification is heuristic.

The default `--routing adaptive` keeps the previous successful model for automatic low, medium or visual turns when explicitly eligible for the tier, exact effort and attachment. High-risk requests, manual overrides and `--routing preferred` use preference order. A new or resumed thread starts without a retained model.

For self-contained text work, `--limited-tools` requests a fresh read-only thread with shell, local image viewing, app integrations, automatic skill MCP installation and web search disabled. It rejects `--write`, `--resume` and `--image`. Independently configured MCP servers and other tools may remain available. See [Codex configuration](https://developers.openai.com/codex/config-reference/). Use `--ephemeral` for fresh threads without saved Codex session history. Router usage logs still apply.

Interactive commands: `/low <prompt>`, `/visual <prompt>`, `/medium <prompt>`, `/high <prompt>`; `/new` starts a fresh thread, `/quit` exits. For a single prompt, append a quoted prompt. Resume with the explicitly printed thread ID:

```powershell
py -3 router.py --workspace "D:\YourProject" --resume "THREAD_ID"
py -3 router.py --workspace "D:\YourProject" --image "D:\screen.png" "Analyze the screenshot"
```

Keep related tasks in the same thread. Use `/new` for unrelated work; this is explicit rather than silently losing context. `--no-guidance` omits the small appended scope/verification instruction; it also disables the optional auto escalation mode. Manual high routing is appropriate if a task changes scope.

## Zero AI token route (explicit opt-in, ordinary documents only)

```powershell
# Preview (does not start Codex or modify files)
py -3 router.py --workspace "D:\YourProject" --replace README.md "Old Title" "New Title"
# Apply only after reviewing the requested exact replacement
py -3 router.py --workspace "D:\YourProject" --replace README.md "Old Title" "New Title" --write --apply-local
```

The route requires a unique match in an ordinary UTF-8 `.md`, `.txt` or `.rst` document up to 2 MB. It rejects traversal, dot-prefixed paths, known agent and security instruction files, links, reparse points and duplicate matches. A same-directory atomic replacement checks for concurrent changes. Platform metadata, ACLs and streams may change. Use only trusted files, follow project instructions and review the diff. Local edits operate outside the Codex sandbox. Shell history may retain arguments, so keep secrets out of them.

For a single quoted command, `--auto-local` recognizes `Replace "OLD" with "NEW" in "FILE"` and `Change "OLD" to "NEW" in "FILE"`. Preview first with `--dry-run`. Adding `--write` without `--dry-run` applies a recognized edit. **Other prompts can reach Codex**, including when quotes are lost or when using tier overrides, attachments or resume. Use `--replace` for a guaranteed local-only operation. See the [PowerShell examples](V0.3.0-TESTING.md).

## Bounded escalation and budget

```powershell
# Optional: read-only follow-up escalation, maximum once
py -3 router.py --workspace "D:\YourProject" --auto-escalate
# Best-effort observed per-turn token threshold
py -3 router.py --workspace "D:\YourProject" --token-limit 10000
```

If the model detects unexpected complexity, it can request a higher tier by ending the answer with `[ROUTER:ESCALATE]`. With `--auto-escalate`, the client may start one stronger same-thread follow-up if no execution tools were observed, no manual tier override, no token limit, and the workspace is read-only. The marker is heuristic, not a trusted quality verdict. Writes are never automatically replayed; inspect the diff then manually request a stronger tier. `--auto-escalate` and `--write` are deliberately incompatible. Neither changes models mid-inference. A stronger follow-up adds usage, and may not be needed; opt in when useful.

`--token-limit` compares server-reported cumulative usage against the previous known baseline; it requests `turn/interrupt` once when exceeded. This is not a hard cap: notifications can arrive late, a model may finish before interruption, and an interrupted write can leave partial edits. The first turn after resume or missing baseline cannot be budgeted reliably. Missing data is marked unknown, never treated as zero. `--idle-timeout` is a per-event wait timeout (default 300 seconds); RPC response deadline 180 seconds. On timeout/error or Ctrl+C, inspect partial changes before retrying; process termination isn't guaranteed to undo work. No automatic retry loop or automatic compaction.

## Usage tracking

```powershell
py -3 router.py --stats
```

`logs/usage.jsonl` records observed turn metadata, requested/last reported model, effort, usage snapshot, incremental cumulative token counts when known, elapsed time, and status. It excludes prompt text, model response text, replacement strings and local file paths. `--stats` aggregates observed deltas (not repeated cumulative totals), groups by last reported model, and counts unknown turns. A service reroute may mean more than one model contributed, so group attribution is not a billing breakdown. A missing/late event can undercount or leave a subsequent delta spanning more than one turn; treat the report as operational telemetry. Token counts are not ChatGPT subscription credits, API charges or proven savings. Logs are ignored by Git; normal Codex history and applicable retention still apply.

## Test and benchmark plan

```powershell
py -3 -m unittest discover -s tests -v
py -3 router.py --dry-run "Fix authentication and RLS security"
py -3 router.py --dry-run "Change button text to Save"
```

The offline suite covers local safety, classification, model fallback, interactive routing, telemetry and benchmark checks. [Authenticated smoke tests](PROJECT_STATUS.md) found lower total tokens and higher non-cached input with adaptive routing on one synthetic workload. The [testing guide](V0.3.0-TESTING.md) explains how to repeat it.

`--stats` also reports last-call input peaks, the largest observed change between adjacent samples in the same thread and peak input as a percentage of the reported window. At 80% the client suggests starting unrelated work in a fresh thread. It never resets or compacts automatically.

To compare fixed-model vs adaptive:
1. Choose 20–50 representative tasks and record an expected result/acceptance test for each (copy edits, small bug fixes, screenshot analysis, complex work).
2. Use equivalent clean worktrees, fresh threads and same initial files. Run adaptive once and fixed high (`--tier high`) once, use separate `--log` paths. Alternate ordering to reduce cache/warmup bias. Do not apply both runs to the same checkout.
3. Check exact expected changes, required tests, security and no unrelated diffs. Mark failures; count the tokens of retries in total task usage. A correct lower-tier route wins only if it meets the same acceptance criteria.
4. Run `--stats --log <path>` on each run. Compare known token totals, coverage, correctness, runtime, and separately actual account usage if visible. Exclude or investigate missing telemetry; do not infer credit savings from token totals. Repeat noisy cases.
5. Adjust model preferences and classifier cases based on observed failures. Never train an automatic router from unverified task success claims.

## Optional skill

Copy `.agents/skills/token-efficient-work/SKILL.md` into a target project's skill directory after review. It is only a narrow-work policy, not a model switch mechanism. The wrapper is usable without installing it. This repo does not intercept prompts sent in the official Codex desktop UI, change native picker behavior, or secretly proxy authentication. For GUI use, a custom app-server client is a separate integration.

## Future work (not implemented)

Representative coding benchmarks with scored tasks, learned project-specific routing calibrated on verified outcomes, controlled context compaction with acceptance checks, safe structured transforms for code via AST, richer quota-aware decisions and an independent GUI client.

Official references:
- https://developers.openai.com/codex/app-server
- https://developers.openai.com/api/docs/guides/model-selection
- https://developers.openai.com/blog/eval-skills

## License and support

The repository [LICENSE](LICENSE) contains GNU GPL v3. The earlier README named AGPL v3. Maintainer confirmation is pending before release. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). If this project is useful to you, consider supporting its maintenance via GitHub Sponsors once the maintainer’s profile is live.
