"""Offline comparison of recorded token usage; not a billing or quality benchmark."""
import argparse
import json
from pathlib import Path
from optimizer import summarize


def metrics(path):
    s = summarize(path)
    b = s['token_breakdown']
    n = s['known_usage_turns']
    complete = s['turns'] == n and n > 0 and not s['invalid_records']
    counts = {k: v['observed'] if complete and v['turns_with_data'] == n else None for k, v in b.items()}
    inp, cached = counts['inputTokens'], counts['cachedInputTokens']
    valid = inp is not None and cached is not None and 0 <= cached <= inp
    return {'file': str(path), 'turns': s['turns'], 'known_usage_turns': n,
            'invalid_records':s['invalid_records'], 'unsuccessful_turns':s['unsuccessful_turns'],
            'context':s['context'],
            'local_actions': s['local_actions'], 'observed_tokens': s['observed_tokens'] if complete else None,
            'input_tokens': inp, 'cached_input_tokens': cached,
            'non_cached_input_tokens': inp-cached if valid else None,
            'output_tokens': counts['outputTokens'],
            'cache_ratio_percent': round(100*cached/inp, 2) if valid and inp else None}


def compare(base, other):
    def reduction(key):
        a,b = base[key],other[key]
        return round(100*(a-b)/a, 2) if a and b is not None else None
    matched = base['turns'] == other['turns'] and base['local_actions'] == other['local_actions'] and base['turns'] > 0
    comparable = matched and not any(m.get('unsuccessful_turns') or m.get('invalid_records') for m in (base,other))
    return {'baseline':base, 'candidate':other, 'same_recorded_action_counts':matched,
            'observed_token_reduction_percent': reduction('observed_tokens') if comparable else None,
            'non_cached_input_reduction_percent': reduction('non_cached_input_tokens') if comparable else None,
            'note':'Validate identical tasks and output quality separately. Cache state may differ; these are observed token counts, not prices or subscription usage.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('baseline',type=Path); p.add_argument('candidate',type=Path)
    a=p.parse_args()
    for path in (a.baseline,a.candidate):
        if not path.is_file(): p.error(f'Log not found: {path}')
    print(json.dumps(compare(metrics(a.baseline),metrics(a.candidate)),indent=2))

if __name__=='__main__': main()
