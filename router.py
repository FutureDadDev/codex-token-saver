"""Local pre-turn router for Codex app-server (Python 3.10+)."""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import queue
import threading
from optimizer import replace_exact, parse_local_request, delta_usage, totals, ZERO, summarize, context_sample
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TIERS = ('low', 'visual', 'medium', 'high')
INPUT_PROMPT = '\nYou (/quit, /new, /low, /visual, /medium, /high): '
LIMITED_CONFIG = {'features.shell_tool':False, 'features.view_image':False, 'features.apps':False,
                  'features.skill_mcp_dependency_install':False, 'web_search':'disabled'}
VISION = re.compile(r'\b(screenshot|mockup|image analysis|visual analysis|analy[sz]e (?:the |this )?(?:image|photo|screenshot)|larawan)\b', re.I)
ESCALATE = '[ROUTER:ESCALATE]'
POLICY = 'Keep the task narrowly scoped; follow project instructions and verify proportionately. If complexity exceeds the selected route, stop before widening scope and end the final answer with [ROUTER:ESCALATE] on its own line. Do not retry or switch models yourself.'
RISK = re.compile(r'\b(auth(?:entication|orization)?|oauth|rls|security|permission[s]?|password[s]?|secret[s]?|credential[s]?|token rotation|payment[s]?|billing|invoice[s]?|migration[s]?|database|schema|production|deploy(?:ment)?|race condition|deadlock|concurrency|architecture|architectural|refactor|multi[- ]tenant|cross[- ]service|data loss|delete|drop|wipe|encrypt(?:ion)?|webhook[s]?|login|supabase|critical|vulnerabilit\w*|exploit|root cause|rollback)\b', re.I)
MULTI = re.compile(r'\b(all files|entire|whole|across|multiple|everywhere|codebase|end.to.end|buong|lahat|sabay|pati|and then|at saka|tsaka)\b', re.I)
BUILD = re.compile(r'\b(implement|build|create|add|fix(?! (?:a |the )?typo\b)|debug|investigate|integrate|feature|logic|function|api|endpoint|test[s]?|bug|error|broken|crash|gawa|gumawa|ayusin|dagdagan|idagdag|hindi gumagana)\b', re.I)
SIMPLE = re.compile(r'\b(typo|spelling|grammar|copy edit|copyedit|rewrite|rephrase|translate|formatting|whitespace|rename (?:the )?(?:label|heading|button text)|(?:change|replace|edit|update|correct) (?:the |this |a )?(?:text|label|heading|title|caption|copy|wording|button text|placeholder|color|colour|font size)|(?:palitan|palit|baguhin|i-edit|edit|itama|magpalit) (?:lang |mo |yung |ang |ng |ito )*(?:text|teksto|label|title|caption|kulay|color|wording|heading|font))\b', re.I)
FOLLOW = re.compile(r'^(?:continue|proceed|go ahead|go|do it|same|next|fix it|try again|sige|ituloy|tuloy|yan|ito|oo|yes|gawin mo|ulitin)\b', re.I)

def classify(prompt, previous=None):
    p = ' '.join(prompt.lower().split())
    if RISK.search(p) or re.search(r'\b(?:rm\s+-rf|git\s+reset\s+--hard|force[- ]push|format disk|chmod|sudo|privilege escalation|data breach|financial transaction)\b',p):
        return 'high', 'sensitive domain or complex operation'
    if MULTI.search(p):
        return 'high', 'broad or multi-step scope'
    if len(p) > 1500:
        return 'high', 'long or dense request; conservative route'
    if VISION.search(p) and not re.search(r'\b(build|implement|create|integrate|gawa|gumawa)\b',p):
        return 'visual', 'visual reasoning task'
    if re.fullmatch(r'(?:try again|fix it|still broken|hindi pa rin gumagana|ulitin)[.! ]*', p):
        return 'high' if previous in ('medium','high','visual') else 'medium', 'failed attempt; escalate conservatively'
    if BUILD.search(p):
        return 'medium', 'implementation, debugging or testing'
    if SIMPLE.search(p) and len(p) <= 400:
        return 'low', 'explicit bounded text or presentation edit'
    if FOLLOW.search(p) and previous:
        return previous, 'continuation inherits previous task tier'
    return 'medium', 'uncertain scope; avoid cheap-model guessing'

def route(prompt, previous=None, override=None, image=False):
    tier, reason = classify(prompt, previous)
    if tier == 'high':
        return tier, reason
    if override:
        return override, 'manual override'
    if image and tier == 'low':
        return 'visual', 'image attachment'
    if image and tier == 'medium' and not BUILD.search(prompt):
        return 'visual', 'image attachment'
    return tier, reason

def choose(tier, config, catalog, image=False, *, current=None, sticky=False):
    available = {m['model']: m for m in catalog if m.get('model') and not m.get('hidden') and 'text' in m.get('inputModalities', ['text','image'])}
    rule = config['tiers'][tier]
    # Configured preferences first; then the account's advertised default.
    candidates = list(dict.fromkeys([*rule['models'], *[name for name, m in available.items() if m.get('isDefault') is True]]))
    # Retain only an explicitly eligible model with the exact requested effort.
    # High-risk tasks and explicit manual overrides use preferred ordering.
    if sticky and tier != 'high' and current in rule['models'] and current in available:
        m = available[current]
        efforts = {x.get('reasoningEffort') for x in m.get('supportedReasoningEfforts', [])}
        if rule['effort'] in efforts and (not image or 'image' in m.get('inputModalities', [])):
            return current, rule['effort']
    for name in candidates:
        if name not in available:
            continue
        model = available[name]
        if image and 'image' not in model.get('inputModalities', []):
            continue
        supported = [x['reasoningEffort'] for x in model.get('supportedReasoningEfforts', []) if 'reasoningEffort' in x]
        effort = rule['effort']
        if effort not in supported:
            effort = model.get('defaultReasoningEffort')
        if effort is not None and effort not in supported and supported:
            effort = supported[0]
        if tier == 'high' and effort not in ('high','xhigh','extraHigh','max'):
            if 'high' in supported: effort='high'
            elif 'xhigh' in supported: effort='xhigh'
            elif 'extraHigh' in supported: effort='extraHigh'
            elif 'max' in supported: effort='max'
            else: continue
        return name, effort
    raise RuntimeError(f'No compatible configured or default {tier} model in Codex catalog. Check --models and edit config.json.')

class Rpc:
    def __init__(self, process):
        self.process = process
        self.seq = 0
        self.pending = []
        self.inbox = queue.Queue()
        def pump():
            try:
                for line in self.process.stdout:
                    self.inbox.put(line)
            finally:
                self.inbox.put(None)
        threading.Thread(target=pump, daemon=True).start()
    def send(self, msg):
        self.process.stdin.write(json.dumps(msg, ensure_ascii=True) + '\n')
        self.process.stdin.flush()
    def read(self, timeout=180):
        deadline=time.monotonic()+timeout
        while True:
            try:
                line=self.inbox.get(timeout=max(0,deadline-time.monotonic()))
            except queue.Empty:
                raise RuntimeError('App-server response timed out; inspect workspace before retrying.')
            if not line:
                raise RuntimeError('Codex app-server closed its output. Check login/version.')
            msg = json.loads(line)
            if 'method' in msg and 'id' in msg:
                # This client never grants approvals or answers input on the user's behalf.
                self.send({'id': msg['id'], 'error': {'code': -32601, 'message': 'Interactive server requests are not supported by this client'}})
                print(f"[router] Denied server request: {msg['method']}", file=sys.stderr)
                continue
            return msg
    def call(self, method, params):
        self.seq += 1
        id_ = self.seq
        self.send({'id': id_, 'method': method, 'params': params})
        deadline=time.monotonic()+180
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0: raise RuntimeError(f'{method}: RPC deadline exceeded')
            msg = self.read(remaining)
            if msg.get('id') == id_:
                if 'error' in msg:
                    raise RuntimeError(f"{method}: {msg['error'].get('message', 'RPC failed')}")
                return msg['result']
            self.pending.append(msg)
    def event(self, timeout=180):
        return self.pending.pop(0) if self.pending else self.read(timeout)
    def initialize(self):
        self.call('initialize', {'clientInfo': {'name':'codex_token_saver','title':'Codex Token Saver','version':'0.3.0-beta'}})
        self.send({'method':'initialized','params':{}})
    def models(self):
        catalog, cursor = [], None
        while True:
            params = {'limit':100, 'includeHidden':False}
            if cursor:
                params['cursor'] = cursor
            result = self.call('model/list', params)
            catalog.extend(result['data'])
            cursor = result.get('nextCursor')
            if not cursor:
                return catalog

def append_log(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'utc':datetime.now(timezone.utc).isoformat(), **record}, ensure_ascii=True) + '\n')

def run_turn(rpc, thread, prompt, model, effort, workspace, write=False, *, image=None, baseline=None, limit=0, guidance=False, idle_timeout=300):
    params = {'threadId':thread, 'input':[{'type':'text','text':prompt}], 'cwd':str(workspace), 'model':model,
              'approvalPolicy':'never', 'serviceTierForTurn':'default',
              'sandboxPolicy': {'type':'workspaceWrite','writableRoots':[str(workspace)],'networkAccess':False} if write else {'type':'readOnly'}}
    if image:
        params['input'].append({'type':'localImage','path':str(image)})
    if guidance:
        params['input'][0]['text'] += '\n\nRouter scope guidance: '+POLICY
    if effort is not None:
        params['effort'] = effort
    result = rpc.call('turn/start', params)
    turn = result['turn']['id']
    usage, actual_model, streamed = None, model, set()
    last_answer, interrupt_sent, tool_seen = '', False, False
    started=time.monotonic()
    while True:
        msg = rpc.event(timeout=idle_timeout) if isinstance(rpc,Rpc) else rpc.event()
        p, method = msg.get('params',{}), msg.get('method')
        if p.get('threadId') != thread or p.get('turnId',turn) != turn:
            continue
        if method == 'item/agentMessage/delta':
            print(p.get('delta',''), end='', flush=True)
            streamed.add(p.get('itemId'))
        elif method == 'item/completed' and p.get('item',{}).get('type') == 'agentMessage':
            item=p['item']
            if item.get('id') not in streamed: print(item.get('text',''), flush=True)
            if item.get('phase') in (None,'final_answer'): last_answer=item.get('text','')
        elif method in ('item/started','item/completed') and p.get('item',{}).get('type') in ('commandExecution','fileChange','mcpToolCall','dynamicToolCall','collabToolCall','collabAgentToolCall','webSearch','imageView','imageGeneration'):
            tool_seen=True
        elif method == 'thread/tokenUsage/updated':
            usage = p.get('tokenUsage')
            delta=delta_usage(usage,baseline)
            if limit and delta and delta.get('totalTokens',0)>=limit and not interrupt_sent:
                interrupt_sent=True
                print('\n[router] Observed token threshold reached; requesting interruption.',file=sys.stderr)
                try: rpc.call('turn/interrupt',{'threadId':thread,'turnId':turn})
                except RuntimeError as e: print(f'[router] Interrupt not acknowledged: {e}',file=sys.stderr)
        elif method == 'model/rerouted':
            actual_model = p.get('toModel',actual_model)
            print(f'\n[router] Service rerouted to {actual_model}',file=sys.stderr)
        elif method == 'turn/completed' and p.get('turn',{}).get('id') == turn:
            print() if streamed else None
            result = p['turn']
            if result.get('status') != 'completed':
                print(f"[router] Turn {result.get('status')}: {result.get('error')}", file=sys.stderr)
            size, percent = context_sample(usage)
            if percent is not None and percent >= 80:
                print(f'[router] Last input used {size} tokens ({percent}% of context window). Consider /new for unrelated work.',file=sys.stderr)
            return {'turn':turn,'status':result.get('status'),'reported_model':actual_model,'token_usage':usage,'usage_delta':delta_usage(usage,baseline),'duration_seconds':round(time.monotonic()-started,3),'escalate':last_answer.rstrip().split('\n')[-1]==ESCALATE,'tool_seen':tool_seen,'budget_interrupt_requested':interrupt_sent}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('prompt', nargs='?')
    parser.add_argument('--workspace', type=Path, default=Path.cwd())
    parser.add_argument('--config', type=Path, default=ROOT/'config.json')
    parser.add_argument('--log', type=Path, default=ROOT/'logs'/'usage.jsonl')
    parser.add_argument('--tier', choices=TIERS)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--models', action='store_true')
    parser.add_argument('--replace', nargs=3, metavar=('FILE','OLD','NEW'), help='Local exact replacement; preview by default')
    parser.add_argument('--apply-local', action='store_true', help='Apply exact replacement (also requires --write)')
    parser.add_argument('--routing', choices=('adaptive','preferred'), default='adaptive', help='Retain an eligible current model, or always follow tier preferences')
    parser.add_argument('--auto-local', action='store_true', help='Recognize exact quoted replacements; preview unless --write; no inference on matching requests')
    parser.add_argument('--stats', action='store_true', help='Summarize observed log usage without Codex')
    parser.add_argument('--resume', help='Explicit saved Codex thread ID')
    parser.add_argument('--limited-tools', action='store_true', help='Fresh read-only thread requesting disabled shell, image viewer, apps, skill MCP installation and web search')
    parser.add_argument('--ephemeral', action='store_true', help='Start fresh threads without saving Codex session history')
    parser.add_argument('--image', type=Path, help='Local image attachment for one-shot prompt')
    parser.add_argument('--token-limit', type=int, default=0, help='Best-effort per-turn observed token threshold; not a hard cap')
    parser.add_argument('--auto-escalate', action='store_true', help='One higher-tier follow-up only in read-only mode with no observed execution tools')
    parser.add_argument('--no-guidance',action='store_true',help='Do not append routing guidance; disables automatic escalation')
    parser.add_argument('--idle-timeout',type=int,default=300)
    parser.add_argument('--write', action='store_true', help='Allow edits inside workspace; default read-only')
    args = parser.parse_args()
    if args.stats:
        print(json.dumps(summarize(args.log),indent=2)); return 0
    if args.token_limit<0 or args.idle_timeout<=0: parser.error('Invalid threshold or timeout')
    if args.limited_tools and (args.write or args.image or args.resume):
        parser.error('--limited-tools requires a fresh, read-only text session')
    if args.ephemeral and args.resume: parser.error('--ephemeral cannot resume a thread')
    if args.auto_escalate and (args.write or args.no_guidance): parser.error('Auto escalation requires read-only mode and routing guidance')
    if args.apply_local and (not args.replace or not args.write or args.dry_run): parser.error('--apply-local requires --replace and --write, without --dry-run')
    if args.replace:
        if args.prompt or args.models or args.resume or args.image: parser.error('Use --replace as a standalone action')
        record=replace_exact(args.workspace,*args.replace,apply=args.apply_local)
        print(json.dumps(record,indent=2))
        if args.apply_local: append_log(args.log,{k:v for k,v in record.items() if k!='path'})
        return 0
    if args.auto_local and args.prompt and not args.image and not args.resume and not args.models and not args.tier:
        local = parse_local_request(args.prompt)
        if local is not None:
            record = replace_exact(args.workspace, *local, apply=args.write and not args.dry_run)
            print(json.dumps(record,indent=2))
            if record['status']=='applied': append_log(args.log,{k:v for k,v in record.items() if k!='path'})
            return 0
    if args.image:
        if not args.prompt: parser.error('--image requires a one-shot prompt')
        args.image=args.image.resolve(strict=True)
        if not args.image.is_file(): parser.error('--image must be a file')
    config = json.loads(args.config.read_text(encoding='utf-8'))
    if args.dry_run:
        if not args.prompt:
            parser.error('--dry-run requires a prompt')
        tier, reason = route(args.prompt,override=args.tier,image=bool(args.image))
        print(json.dumps({'tier':tier,'reason':reason, **config['tiers'][tier]}, indent=2))
        return 0
    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_dir():
        parser.error('--workspace must be a directory')
    executable = shutil.which('codex.exe') or shutil.which('codex')
    if not executable:
        raise RuntimeError('Codex CLI not found on PATH. Install and sign in first.')
    proc = subprocess.Popen([executable,'app-server'],cwd=workspace,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf-8',bufsize=1)
    try:
        rpc = Rpc(proc)
        rpc.initialize()
        catalog = rpc.models()
        if args.models:
            print(json.dumps(catalog, indent=2))
            return 0
        thread, previous, baseline = None, None, ZERO.copy()
        current_model = None
        if args.resume:
            result=rpc.call('thread/resume',{'threadId':args.resume,'excludeTurns':True,'cwd':str(workspace),'approvalPolicy':'never','sandbox':'workspace-write' if args.write else 'read-only'})
            thread=result['thread']['id']; previous='high'; baseline=None
            print(f'[router] Resumed {thread}; first usage delta may be unknown.',file=sys.stderr)
        while True:
            if args.prompt is not None:
                prompt = args.prompt
            else:
                try:
                    prompt = input(INPUT_PROMPT).strip()
                except EOFError:
                    break
                if prompt == '/quit':
                    break
                if not prompt:
                    continue
                if prompt == '/new':
                    thread, previous, baseline = None, None, ZERO.copy()
                    current_model = None
                    print('[router] Next message starts a new thread.')
                    continue
            override = args.tier
            match = re.match(r'^/(low|visual|medium|high)\s+(.+)$', prompt, re.S)
            if match:
                override, prompt = match.groups()
            tier, reason = route(prompt,previous,override,image=bool(args.image))
            preferred_model, preferred_effort = choose(tier, config, catalog, image=bool(args.image))
            model, effort = choose(tier, config, catalog, image=bool(args.image), current=current_model, sticky=args.routing=='adaptive' and not override)
            retained = current_model is not None and model == current_model and model != preferred_model
            if retained:
                print(f'[router] Retaining {model}; preferred {preferred_model} not required by routing policy.',file=sys.stderr)
            elif model != config['tiers'][tier]['models'][0]:
                print(f'[router] Fallback: preferred {config["tiers"][tier]["models"][0]} unavailable or incompatible; using {model}.', file=sys.stderr)
            print(f'[router] {tier.upper()} | {model} | {effort or "default"} | {reason}',file=sys.stderr)
            if thread is None:
                params = {'model':model,'cwd':str(workspace),'approvalPolicy':'never','sandbox':'workspace-write' if args.write else 'read-only'}
                if args.limited_tools: params['config'] = LIMITED_CONFIG.copy()
                if args.ephemeral: params['ephemeral'] = True
                result = rpc.call('thread/start', params)
                if args.limited_tools and result.get('sandbox',{}).get('type') != 'readOnly':
                    raise RuntimeError('Expected a read-only sandbox for limited tools.')
                if args.ephemeral and not result['thread'].get('ephemeral'):
                    raise RuntimeError('App-server did not confirm an ephemeral thread.')
                thread = result['thread']['id']
                print(f'[router] Thread ID: {thread}',file=sys.stderr)
            if args.token_limit and baseline is None: print('[router] Token threshold unavailable until a usage baseline is observed.',file=sys.stderr)
            record = run_turn(rpc, thread, prompt, model, effort, workspace, args.write, image=args.image, baseline=baseline, limit=args.token_limit, guidance=not args.no_guidance,idle_timeout=args.idle_timeout)
            metadata = {'thread':thread,'routing_policy':args.routing,'limited_tools':args.limited_tools,'ephemeral':args.ephemeral}
            append_log(args.log, {**metadata,'tier':tier,'reason':reason,'requested_model':model,'effort':effort,'retained_over_preference':retained, **record})
            baseline=totals(record['token_usage']) or None
            if record['usage_delta'] is None: print('[router] Turn usage delta unavailable; not counted as zero.',file=sys.stderr)
            if record['escalate'] and record['status']=='completed':
                higher={'low':'medium','visual':'high','medium':'high'}.get(tier)
                if args.auto_escalate and not override and higher and not record['tool_seen'] and not record['budget_interrupt_requested'] and not args.token_limit:
                    new_model,new_effort=choose(higher,config,catalog,image=bool(args.image))
                    if (new_model,new_effort)!=(model,effort):
                        print(f'[router] Escalating once to {new_model} ({new_effort})',file=sys.stderr)
                        record=run_turn(rpc,thread,'Continue the previous request using the discovered context. Do not replay tool actions.',new_model,new_effort,workspace,baseline=baseline,guidance=True,idle_timeout=args.idle_timeout)
                        append_log(args.log,{**metadata,'tier':higher,'reason':'bounded escalation','requested_model':new_model,'effort':new_effort,'retained_over_preference':False,**record})
                        baseline=totals(record['token_usage']) or None; tier=higher
                if record['escalate']: print('[router] Stronger route requested. Inspect state before sending a higher-tier follow-up.',file=sys.stderr)
            if record['status'] != 'completed':
                print('[router] No automatic replay: inspect any partial changes before retrying.',file=sys.stderr)
                if args.prompt is not None:
                    return 1
            current_model = record.get('reported_model') if record['status']=='completed' else None
            previous = tier
            if args.prompt is not None:
                break
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()

if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        print(f'[router] {e}',file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print('\n[router] Interrupted; inspect workspace before retrying.',file=sys.stderr)
        sys.exit(130)
