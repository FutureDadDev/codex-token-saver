"""Local deterministic actions and telemetry helpers. No inference calls."""
import os, stat, tempfile, json, re
from pathlib import Path

ALLOWED={'.txt','.md','.rst'}
BLOCKED={'.git','.codex','.agents','.claude','node_modules','vendor','.venv','logs'}

# Deliberately narrow, unambiguous grammar; not general natural-language parsing.
_LOCAL_REQUEST = re.compile(r'\s*(replace|change) "([^"\r\n]+)" (with|to) "([^"\r\n]*)" in "([^"\r\n]+)"\s*\.?\s*', re.I)

def parse_local_request(prompt):
    match = _LOCAL_REQUEST.fullmatch(prompt)
    if not match:
        return None
    verb, old, connector, new, path = match.groups()
    if (verb.lower(), connector.lower()) not in (('replace','with'), ('change','to')):
        raise ValueError('Use "replace ... with" or "change ... to" for local edits.')
    return path, old, new

def replace_exact(root, relative, old, new, apply=False):
    root=Path(root).resolve(strict=True)
    rel=Path(relative)
    if rel.anchor or ':' in str(rel) or not rel.parts or any(x in ('..','.') or x.startswith('.') or x.lower() in BLOCKED for x in rel.parts):
        raise ValueError('Use a non-hidden workspace-relative path without traversal.')
    path=root/rel
    for part in [path,*path.parents]:
        if part==root: break
        s=part.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0x400):
            raise ValueError('Symlinks and reparse points are not supported.')
    if path.resolve(strict=True)!=path or not path.is_file() or path.suffix.lower() not in ALLOWED or path.name.lower() in ('agents.md','claude.md','skill.md','security.md'):
        raise ValueError('Local replacement supports ordinary .txt/.md/.rst documents only.')
    if path.stat().st_nlink!=1 or path.stat().st_size>2_000_000:
        raise ValueError('Hardlinks and files above 2 MB are not supported.')
    raw=path.read_bytes(); before=raw.decode('utf-8')
    first = before.find(old)
    if '\0' in before or not old or old==new or first<0 or before.find(old, first+1)>=0:
        raise ValueError('Require a nonempty unique exact match, a changed value, and plain UTF-8 text.')
    after=before.replace(old,new,1).encode('utf-8')
    if len(after)>2_000_000 or b'\0' in after: raise ValueError('Invalid replacement.')
    if apply:
        fd,tmp=tempfile.mkstemp(prefix='.router-',dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as f: f.write(after); f.flush(); os.fsync(f.fileno())
            os.chmod(tmp,stat.S_IMODE(path.stat().st_mode))
            if path.read_bytes()!=raw: raise ValueError('File changed since preview; retry manually.')
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    return {'engine':'local','status':'applied' if apply else 'preview','matches':1,'model_tokens':0,'path':str(rel)}

def totals(usage):
    t=(usage or {}).get('total') or {}
    return {k:v for k,v in t.items() if isinstance(v,int) and not isinstance(v,bool) and v>=0}

def delta_usage(usage, baseline):
    current=totals(usage)
    if baseline is None or 'totalTokens' not in current or 'totalTokens' not in baseline: return None
    if any(current[k]<baseline[k] for k in current.keys()&baseline.keys()): return None
    return {k:v-baseline[k] for k,v in current.items() if k in baseline}

ZERO={k:0 for k in ('totalTokens','inputTokens','cachedInputTokens','outputTokens','reasoningOutputTokens')}

def valid_count(value):
    return type(value) is int and value >= 0

def context_sample(usage):
    """Last model call only. Turn deltas may include several calls."""
    if not isinstance(usage, dict) or not isinstance(usage.get('last'), dict):
        return None, None
    size = usage['last'].get('inputTokens')
    window = usage.get('modelContextWindow')
    if not valid_count(size):
        return None, None
    return size, round(100 * size / window, 2) if valid_count(window) and window else None

def summarize(path):
    result={'turns':0,'local_actions':0,'known_usage_turns':0,'unknown_usage_turns':0,'observed_tokens':0,'by_model':{}}
    result.update(invalid_records=0, unsuccessful_turns=0)
    context = result['context'] = dict(samples=0, peak_input_tokens=None, peak_window_percent=None,
                                       adjacent_pairs=0, largest_input_change=None)
    previous = {}
    result['token_breakdown']={k:{'observed':0,'turns_with_data':0} for k in ZERO if k!='totalTokens'}
    if not Path(path).exists(): return result
    with Path(path).open(encoding='utf-8') as f:
        for line in f:
            try: r=json.loads(line)
            except ValueError: r=None
            if not isinstance(r,dict) or not (r.get('turn') or r.get('engine')=='local'):
                result['invalid_records']+=1
                previous.clear()
                continue
            if r.get('engine')=='local':
                if r.get('status')=='applied': result['local_actions']+=1
                elif r.get('status')!='preview': result['invalid_records']+=1
                continue
            result['turns']+=1
            if r.get('status','completed')!='completed': result['unsuccessful_turns']+=1
            thread = r.get('thread')
            size, percent = context_sample(r.get('token_usage'))
            if size is not None:
                context['samples']+=1
                context['peak_input_tokens']=max(context['peak_input_tokens'] or 0,size)
                if percent is not None:
                    context['peak_window_percent']=max(context['peak_window_percent'] or 0,percent)
            if isinstance(thread,str) and thread:
                prior = previous.get(thread)
                if prior is not None and size is not None:
                    change = size-prior
                    if not context['adjacent_pairs'] or change>context['largest_input_change']:
                        context['largest_input_change']=change
                    context['adjacent_pairs']+=1
                previous[thread]=size
            model=r.get('reported_model') or r.get('requested_model') or 'unknown'
            if not isinstance(model,str):
                result['invalid_records']+=1
                model='unknown'
            group=result['by_model'].setdefault(model,{'turns':0,'known_tokens':0,'unknown_turns':0})
            group['turns']+=1
            delta=r.get('usage_delta')
            if not isinstance(delta,dict): delta={}
            for key, entry in result['token_breakdown'].items():
                v=delta.get(key)
                if valid_count(v):
                    entry['observed']+=v; entry['turns_with_data']+=1
            n=delta.get('totalTokens')
            if valid_count(n):
                result['known_usage_turns']+=1; result['observed_tokens']+=n; group['known_tokens']+=n
            else: result['unknown_usage_turns']+=1; group['unknown_turns']+=1
    return result
