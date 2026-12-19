# Codex Token Saver v0.3.0-beta

Experimental test patch by FutureDadDev. Validation snapshot from 19 December 2026 on Windows, Python 3.12.10, Codex CLI 0.179.0 and ChatGPT authentication. This is independent of a GitHub release.

## Repository and license

The development folder was a downloaded patch without a project Git root or local license file. The [upstream baseline](https://github.com/FutureDadDev/codex-token-saver/tree/858c1aa04015de1c1098ced971a850463aa5b055) has a newer CI workflow than the downloaded copy. Preserve upstream CI, funding configuration and license when integrating.

The [upstream LICENSE](https://github.com/FutureDadDev/codex-token-saver/blob/858c1aa04015de1c1098ced971a850463aa5b055/LICENSE) contains the GNU General Public License version 3. GitHub identifies it as GPL-3.0. The earlier README and project handover specify AGPL-3.0. No license change has been made. The maintainer needs to resolve the discrepancy before release.

## Implementation and evidence

| Area | Evidence and limits |
|---|---|
| Local edits | Quoted one-shot preview, dry run and apply passed with an empty PATH. CRLF survived and the sanitized log recorded one applied action. Invalid verb pairs, overlapping matches and rooted or stream paths are rejected. |
| Routing | Live catalog discovery, automatic low, medium and high turns, adaptive retention, preferred switching and context-dependent answers passed with an isolated two-model config. Default ordering, manual overrides, image filtering and fallback have offline coverage. |
| Tools | Experimental `--limited-tools` requests restricted settings for a fresh read-only text thread. The server accepted the profile and no monitored tool events appeared during the smoke test. This does not establish complete tool isolation. |
| Context | `--stats` measures last-call input peaks, context window percentages and changes between adjacent samples per thread. Missing samples break continuity. The 80% warning is an advisory heuristic tested with simulated events. |
| Regression | The initial 46-test suite had 45 passes and one skip with normal Windows permissions. The expanded suite had 56 passes and one skip out of 57. Windows could not create a real symlink. Hardlink and simulated reparse checks passed. The restricted sandbox also skipped hardlink creation. |

## Historical results reproduced offline

Each log contained three completed turns in one thread. The last two turns used manual overrides. The private logs lack prompts and scored answers, so workload and quality equivalence remain unverified.

| Log | Total tokens | Non-cached input | Total reduction vs switching |
|---|---:|---:|---:|
| switch-test.jsonl | 63,988 | 51,599 | baseline |
| control-test.jsonl, GPT-5.6 Luna | 37,397 | 12,537 | 41.56% |
| control-gpt6.jsonl, GPT-6 Luna | 41,202 | 7,797 | 35.61% |

## Authenticated automatic routing

The [flower-v1 workload](live_benchmark.py) checked spelling, arithmetic using the first answer and a label combining both prior answers. Four fresh ephemeral threads produced 12 exact answers. Each thread had three distinct turns. Both policies requested low, medium and high effort in order. Preferred requested GPT-5.6 Luna, GPT-6 Luna, GPT-6 Luna. Adaptive retained GPT-5.6 Luna on turn two and requested GPT-6 Luna on turn three. No reroute events were observed. The logged model defaults to the requested model unless the service announces a reroute.

| Run order | Policy | Total | Cached input | Non-cached input | Output |
|---|---|---:|---:|---:|---:|
| 1 | Preferred | 48,273 | 19,394 | 28,816 | 63 |
| 2 | Adaptive | 41,918 | 9,353 | 32,496 | 69 |
| 3 | Adaptive | 41,903 | 9,351 | 32,492 | 60 |
| 4 | Preferred | 48,268 | 19,392 | 28,810 | 66 |

Adaptive used 13.16% and 13.19% fewer total tokens in the two pairs. Non-cached input **increased** by 12.77% and 12.78%. Cache ratios were about 22.35% adaptive and 40.23% preferred. This small, synthetic workload tests routing and recall. It cannot establish general coding quality, account credit usage or monetary savings.

## Context minimization design

Keep related work in one thread. Use exact local edits when appropriate, opt into limited tools for self-contained text tasks and start a new thread explicitly for unrelated work. Measure `thread/tokenUsage/updated.tokenUsage.last.inputTokens` against `modelContextWindow`. A turn can include many model calls, so cumulative billed work and context occupancy estimates serve different purposes.

For future user-requested compaction, first establish a recall test and baseline. On an idle thread, request [thread/compact/start](https://developers.openai.com/codex/app-server/), then wait for the matching compaction item and successful turn completion. Record usage for compaction, re-establish the baseline and check required facts and constraints before permitting edits. On failure stop and preserve history. No automatic compaction, history rewriting or silent resets are implemented.

## Next validation

1. Confirm CI for the exact candidate on Windows and Linux with Python 3.10 and 3.12, including real symlink coverage.
2. Test default preferences and representative coding tasks with acceptance tests, full retry costs and controlled tool settings. Validate resumed threads and image routing live in disposable workspaces.
3. Resolve licensing, review the final diff and obtain explicit release approval before tagging or publishing.
