"""Opt-in, three-turn automatic routing check. Each pair uses six live Codex turns."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from benchmark import compare, metrics
from router import INPUT_PROMPT, ROOT

FIRST, SECOND = 'gpt-5.6-luna', 'gpt-6-luna'
TASKS = (
    ('Fix the typo in "ORCHD" to spell the flower. Reply only with the uppercase word. No tools.', 'ORCHID'),
    ('Test case: multiply the length of your previous answer by 7. Reply only with the integer. No tools.', '42'),
    ('For a security training label, join your first and second answers with a hyphen. Reply only with the label. No tools.', 'ORCHID-42'),
)
TIERS = ('low', 'medium', 'high')
CONFIG = {'tiers': {
    'low': {'models':[FIRST], 'effort':'low'},
    'medium': {'models':[SECOND, FIRST], 'effort':'medium'},
    'high': {'models':[SECOND], 'effort':'high'},
}}


def evaluate(policy, rows, answers):
    adaptive = policy == 'adaptive'
    expected = [FIRST, FIRST if adaptive else SECOND, SECOND]
    checks = {
        'exact_answers': answers == [answer for _, answer in TASKS],
        'one_thread': len(rows) == 3 and len({r['thread'] for r in rows}) == 1,
        'completed': all(r['status'] == 'completed' and not r['escalate'] for r in rows),
        'no_observed_tools': all(not r['tool_seen'] for r in rows),
        'automatic_tiers': [r['tier'] for r in rows] == list(TIERS) and
                           all(r['reason'] != 'manual override' for r in rows),
        'efforts': [r['effort'] for r in rows] == list(TIERS),
        'models': [r['requested_model'] for r in rows] == expected == [r['reported_model'] for r in rows],
        'retention': [r['retained_over_preference'] for r in rows] == [False, adaptive, False],
        'settings': all(r['routing_policy'] == policy and r['limited_tools'] and r['ephemeral'] for r in rows),
    }
    return checks


def run_case(directory, workspace, policy):
    log = directory / (policy + '.jsonl')
    cmd = [sys.executable, '-B', str(ROOT/'router.py'), '--workspace', workspace,
           '--log', str(log), '--config', str(directory/'config.json'), '--routing', policy,
           '--ephemeral', '--limited-tools', '--no-guidance', '--idle-timeout', '90']
    prompts = '\n'.join([p for p, _ in TASKS] + ['/quit', ''])
    proc = subprocess.run(cmd, input=prompts, text=True, capture_output=True, errors='replace')
    if proc.returncode or not log.exists():
        # Never copy raw server output, thread IDs or private paths into the report.
        raise RuntimeError(f'{policy} failed to run. Check Codex sign-in, catalog and app-server availability.')
    rows = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    answers = [part.strip() for part in proc.stdout.split(INPUT_PROMPT)[1:-1]]
    checks = evaluate(policy, rows, answers)
    usage = metrics(log)
    checks['usage_complete'] = usage['observed_tokens'] is not None and usage['non_cached_input_tokens'] is not None
    return {'checks':checks, 'usage':usage, 'turn_seconds': [r['duration_seconds'] for r in rows]}


def run_pair(directory, order):
    directory.mkdir(parents=True, exist_ok=False)
    (directory/'config.json').write_text(json.dumps(CONFIG, indent=2), encoding='utf-8')
    report = {'order':order, 'workload':'flower-v1'}
    with tempfile.TemporaryDirectory() as workspace:
        for policy in order:
            report[policy] = run_case(directory, workspace, policy)
            if not all(report[policy]['checks'].values()):
                break
        # Windows can briefly keep a child process's working directory open.
        time.sleep(1)
    report['passed'] = all(p in report and all(report[p]['checks'].values()) for p in order)
    if report['passed']:
        comparison = compare(report['preferred']['usage'], report['adaptive']['usage'])
        report['observed_token_reduction_percent'] = comparison['observed_token_reduction_percent']
        report['non_cached_input_reduction_percent'] = comparison['non_cached_input_reduction_percent']
    (directory/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True, help='Use signed-in Codex usage')
    parser.add_argument('--output', type=Path, required=True, help='New directory for private logs and report')
    parser.add_argument('--adaptive-first', action='store_true', help='Reverse order for a repeated pair')
    args = parser.parse_args()
    order = ['preferred','adaptive']
    if args.adaptive_first:
        order.reverse()
    try:
        report = run_pair(args.output, order)
    except FileExistsError:
        parser.error('Output already exists. Choose a fresh directory.')
    except RuntimeError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
