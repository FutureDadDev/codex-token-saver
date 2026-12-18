"""Local deterministic actions and telemetry helpers. No inference calls."""
import os, stat, tempfile, json, re
from pathlib import Path

ALLOWED={'.txt','.md','.rst'}
BLOCKED={'.git','.codex','.agents','.claude','node_modules','vendor','.venv','logs'}

def replace_exact(root, relative, old, new, apply=False):
    root=Path(root).resolve(strict=True)
    rel=Path(relative)
    if rel.is_absolute() or rel.drive or not rel.parts or any(x in ('..','.') or x.startswith('.') or x.lower() in BLOCKED for x in rel.parts):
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
    if '\0' in before or not old or old==new or before.count(old)!=1:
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

def summarize(path):
    result={'turns':0,'local_actions':0,'known_usage_turns':0,'unknown_usage_turns':0,'observed_tokens':0,'by_model':{}}
    if not Path(path).exists(): return result
    with Path(path).open(encoding='utf-8') as f:
        for line in f:
            try: r=json.loads(line)
            except ValueError: continue
            if r.get('engine')=='local':
                if r.get('status')=='applied': result['local_actions']+=1
                continue
            if not r.get('turn'): continue
            result['turns']+=1
            group=result['by_model'].setdefault(r.get('reported_model') or r.get('requested_model') or 'unknown',{'turns':0,'known_tokens':0,'unknown_turns':0})
            group['turns']+=1
            n=(r.get('usage_delta') or {}).get('totalTokens')
            if isinstance(n,int):
                result['known_usage_turns']+=1; result['observed_tokens']+=n; group['known_tokens']+=n
            else: result['unknown_usage_turns']+=1; group['unknown_turns']+=1
    return result
