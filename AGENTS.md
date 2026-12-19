# Codex Token Saver

Maintain FutureDadDev's Python 3.10+ client for Codex app-server. Read [PROJECT_STATUS.md](PROJECT_STATUS.md) for the current test patch, measurements and release blockers.

## Working agreement

- Inspect the relevant code and configuration first. Verify the Git root and remote before staging. A downloaded patch may sit inside an unrelated Git repository.
- Preserve existing configs and benchmark logs. Use fresh output directories. Keep logs, private paths, thread IDs, prompts, answers, credentials and personal information out of commits and public reports.
- Ask the maintainer before destructive actions, dependency installation, commits, pushes or releases. An authorized upload does not authorize a release. Keep documentation in English.
- Use Python's standard library and the installed Codex CLI. Check [OpenAI's app-server guide](https://developers.openai.com/codex/app-server/) and the installed CLI schema before relying on a protocol field. Do not change global Codex settings.

## Engineering invariants

- Prefer deterministic local work for explicitly requested, unambiguous edits. Preview by default. Failed local validation must stop before inference. Keep writes opt-in, validate paths and preserve bytes outside the edit.
- In `router.py`, keep eligible models for automatic turns and adjust effort first. Respect modality, high-risk floors, explicit preferences, failed-turn resets and thread boundaries. Never replay writes automatically or grant server approvals.
- In `optimizer.py`, separate per-turn cumulative deltas from last-call context samples. Keep missing data unknown. In `benchmark.py`, compare equivalent work and report cache effects separately. Correctness and security take priority over token counts.
- Run `python -B -m unittest discover -s tests -v` after changes. Report failures and skips. Tests must stay offline and use disposable files. Live validation consumes account usage and requires an explicit request. Follow [V0.3.0-TESTING.md](V0.3.0-TESTING.md).
- Distinguish implementation, simulation, authenticated tests and pending work. Document the workload, quality checks, order and limitations with any measurements. Avoid extrapolating to subscription or monetary savings.
