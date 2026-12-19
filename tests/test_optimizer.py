import unittest, tempfile, json, io, contextlib, subprocess, sys
from pathlib import Path
from optimizer import replace_exact, totals, delta_usage, ZERO, summarize
from router import classify, route, choose, run_turn, Rpc
from test_router import CONFIG, model

class OptimizerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.file=self.root/'README.md'; self.file.write_bytes(b'Hello\r\nWorld\r\n')
    def test_preview(self):
        self.assertEqual(replace_exact(self.root,'README.md','Hello','Hi')['status'],'preview')
        self.assertEqual(self.file.read_bytes(),b'Hello\r\nWorld\r\n')
    def test_apply_crlf(self):
        self.assertEqual(replace_exact(self.root,'README.md','Hello','Hi',True)['model_tokens'],0)
        self.assertEqual(self.file.read_bytes(),b'Hi\r\nWorld\r\n')
    def test_duplicate(self):
        self.file.write_text('hello hello')
        with self.assertRaises(ValueError): replace_exact(self.root,'README.md','hello','hi',True)
        self.assertEqual(self.file.read_text(),'hello hello')
    def test_no_match(self):
        with self.assertRaises(ValueError): replace_exact(self.root,'README.md','missing','hi',True)
    def test_path_escape(self):
        for p in ('../README.md',str(self.file),'.git/config'):
            with self.subTest(p=p), self.assertRaises(ValueError): replace_exact(self.root,p,'Hello','Hi')
    def test_sensitive_file(self):
        (self.root/'AGENTS.md').write_text('Hello')
        with self.assertRaises(ValueError): replace_exact(self.root,'AGENTS.md','Hello','Hi',True)
    def test_code_not_local(self):
        (self.root/'app.ts').write_text('Hello')
        with self.assertRaises(ValueError): replace_exact(self.root,'app.ts','Hello','Hi',True)
    def test_symlink(self):
        try: (self.root/'link.md').symlink_to(self.file)
        except OSError: self.skipTest('Symlinks not supported')
        with self.assertRaises(ValueError): replace_exact(self.root,'link.md','Hello','Hi',True)
    def test_hardlink(self):
        try: (self.root/'link.md').hardlink_to(self.file)
        except OSError: self.skipTest('Hardlinks not supported')
        with self.assertRaises(ValueError): replace_exact(self.root,'README.md','Hello','Hi',True)
    def test_utf8_required(self):
        self.file.write_bytes(b'\xffHello')
        with self.assertRaises(ValueError): replace_exact(self.root,'README.md','Hello','Hi',True)
    def test_usage_delta(self):
        a={'total':{'totalTokens':300,'inputTokens':200},'last':{'totalTokens':50}}
        self.assertEqual(delta_usage(a,{'totalTokens':100,'inputTokens':80}),{'totalTokens':200,'inputTokens':120})
        self.assertIsNone(delta_usage(a,None)); self.assertIsNone(delta_usage(a,{'totalTokens':301}))
    def test_stats_no_double_count(self):
        p=self.root/'usage.jsonl'; rows=[{'turn':'a','requested_model':'x','usage_delta':{'totalTokens':40}}, {'turn':'b','requested_model':'x','usage_delta':{'totalTokens':70}}, {'turn':'c','requested_model':'y','usage_delta':None},{'engine':'local','status':'applied'}]
        p.write_text('\n'.join(map(json.dumps,rows)))
        r=summarize(p); self.assertEqual(r['observed_tokens'],110);self.assertEqual(r['unknown_usage_turns'],1);self.assertEqual(r['local_actions'],1)
    def test_token_breakdown(self):
        p=self.root/'usage.jsonl'
        rows=[{'turn':'a','usage_delta':{'totalTokens':100,'inputTokens':90,'cachedInputTokens':70,'outputTokens':10,'reasoningOutputTokens':3}}, {'turn':'b','usage_delta':{'totalTokens':20}}, {'turn':'c','usage_delta':None}]
        p.write_text('\n'.join(map(json.dumps,rows)))
        result=summarize(p)
        self.assertEqual(result['observed_tokens'],120)
        self.assertEqual(result['token_breakdown']['cachedInputTokens'],{'observed':70,'turns_with_data':1})
        self.assertEqual(result['token_breakdown']['reasoningOutputTokens'],{'observed':3,'turns_with_data':1})
    def test_visual(self):
        self.assertEqual(classify('Analyze the screenshot')[0],'visual')
        self.assertEqual(classify('Build a page from the mockup')[0],'medium')
        self.assertEqual(route('what do you see?',image=True)[0],'visual')
    def test_risk_floor(self):
        self.assertEqual(route('Fix authentication',override='low')[0],'high')
        self.assertEqual(route('Fix database migration with screenshot',image=True)[0],'high')
    def test_failed_attempt(self):
        self.assertEqual(classify('try again','low')[0],'medium')
        self.assertEqual(classify('hindi pa rin gumagana','medium')[0],'high')
    def test_high_effort_floor(self):
        with self.assertRaises(RuntimeError): choose('high',CONFIG,[model('gpt-6.3-astra',['low'],'low')])
    def test_image_capability(self):
        terra={**model('gpt-6.1-terra',['medium'],'medium'),'inputModalities':['text']}
        sol={**model('gpt-6.2-sol',['medium'],'medium'),'inputModalities':['text','image']}
        self.assertEqual(choose('visual',CONFIG,[terra,sol],image=True)[0],'gpt-6.2-sol')
    def test_interrupt(self):
        class Fake:
            def __init__(self): self.calls=[]; self.events=iter([
                {'method':'thread/tokenUsage/updated','params':{'threadId':'other','turnId':'t','tokenUsage':{'total':{'totalTokens':9999}}}},
                {'method':'thread/tokenUsage/updated','params':{'threadId':'same','turnId':'t','tokenUsage':{'total':{'totalTokens':101}}}},
                {'method':'turn/completed','params':{'threadId':'same','turn':{'id':'t','status':'interrupted'}}}])
            def call(self,m,p): self.calls.append((m,p)); return {'turn':{'id':'t'}} if m=='turn/start' else {}
            def event(self): return next(self.events)
        f=Fake(); r=run_turn(f,'same','task','x','low',self.root,baseline=ZERO,limit=100)
        self.assertEqual([x[0] for x in f.calls],['turn/start','turn/interrupt']);self.assertEqual(r['usage_delta']['totalTokens'],101);self.assertTrue(r['budget_interrupt_requested'])
    def test_escalation_marker_and_tools(self):
        class Fake:
            def call(self,m,p): return {'turn':{'id':'t'}}
            def event(self): return next(self.events)
        f=Fake(); f.events=iter([{'method':'item/started','params':{'threadId':'same','turnId':'t','item':{'type':'commandExecution'}}},{'method':'item/completed','params':{'threadId':'same','turnId':'t','item':{'type':'agentMessage','phase':'final_answer','text':'Need more work\n[ROUTER:ESCALATE]'}}},{'method':'turn/completed','params':{'threadId':'same','turn':{'id':'t','status':'completed'}}}])
        r=run_turn(f,'same','task','x','low',self.root); self.assertTrue(r['escalate']);self.assertTrue(r['tool_seen'])
    def test_rpc_subprocess(self):
        script='import json,sys\nfor line in sys.stdin:\n m=json.loads(line)\n if "id" in m: print(json.dumps({"id":m["id"],"result":{"method":m["method"]}}),flush=True)\n'
        p=subprocess.Popen([sys.executable,'-u','-c',script],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            rpc=Rpc(p);rpc.initialize();self.assertEqual(rpc.call('test',{})['method'],'test')
        finally:
            p.stdin.close();p.wait(timeout=5);p.stdout.close()
