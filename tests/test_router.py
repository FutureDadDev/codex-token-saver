import unittest
import json
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from router import classify, choose, Rpc, run_turn

CONFIG = json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())

def model(name, efforts, default):
    return {'model':name,'supportedReasoningEfforts':[{'reasoningEffort':e} for e in efforts], 'defaultReasoningEffort':default}

class RouterTests(unittest.TestCase):
    def test_simple(self):
        for text in ['Palitan mo yung text', 'magpalit lang ng text', 'Change the button text to Save', 'Fix typo' ]:
            with self.subTest(text=text):
                self.assertEqual(classify(text)[0], 'low')
    def test_medium(self):
        for text in ['Add an animation', 'Fix a rendering bug', 'gumawa ng page', 'unknown request']:
            self.assertEqual(classify(text)[0],'medium')
    def test_risk(self):
        for text in ['Change the text and fix RLS','Database migration','Palitan ang text sa login','Change text across all files','Fix race condition']:
            self.assertEqual(classify(text)[0],'high')
    def test_followup(self):
        self.assertEqual(classify('sige proceed','high')[0],'high')
        self.assertEqual(classify('continue','low')[0],'low')
        self.assertEqual(classify('change the title','high')[0],'low')
    def test_long(self):
        self.assertEqual(classify('Change text '+('a'*2000))[0],'high')
    def test_catalog(self):
        self.assertEqual(choose('low',CONFIG,[model('gpt-6-luna',['low','high'],'high')]),('gpt-6-luna','low'))
    def test_catalog_fallback(self):
        self.assertEqual(choose('low',CONFIG,[model('gpt-6.2-sol',['medium'],'medium')]),('gpt-6.2-sol','medium'))
    def test_no_model(self):
        with self.assertRaises(RuntimeError): choose('high',CONFIG,[model('gpt-6-luna',['low'],'low')])
    def test_luna_only_live_catalog_routes(self):
        luna={**model('gpt-6-luna',['low','medium','high','xhigh','max'],'medium'), 'inputModalities':['text','image'], 'isDefault':True}
        legacy={**luna, 'model':'gpt-5.6-luna','isDefault':False}
        for tier,effort in [('low','low'),('medium','medium'),('visual','medium'),('high','high')]:
            with self.subTest(tier=tier):
                self.assertEqual(choose(tier,CONFIG,[luna,legacy],image=tier=='visual'),('gpt-6-luna',effort))
    def test_legacy_only_catalog(self):
        self.assertEqual(choose('medium',CONFIG,[model('gpt-5.6-luna',['medium'],'medium')]),('gpt-5.6-luna','medium'))
    def test_default_model_fallback(self):
        m={**model('future-model',['low','medium','high'],'medium'),'isDefault':True,'inputModalities':['text','image']}
        self.assertEqual(choose('high',CONFIG,[m]),('future-model','high'))
        self.assertEqual(choose('visual',CONFIG,[m],image=True),('future-model','medium'))
    def test_default_incompatible_or_hidden(self):
        m={**model('future-model',['low'],'low'),'isDefault':True,'inputModalities':['text']}
        with self.assertRaises(RuntimeError): choose('high',CONFIG,[m])
        with self.assertRaises(RuntimeError): choose('visual',CONFIG,[m],image=True)
        with self.assertRaises(RuntimeError): choose('low',CONFIG,[{**m,'hidden':True}])
    def test_high_max_effort(self):
        self.assertEqual(choose('high',CONFIG,[model('gpt-6-luna',['max'],'max')]),('gpt-6-luna','max'))
    def test_rpc_queue_and_denial(self):
        stream = [{'method':'item/commandExecution/requestApproval','id':99,'params':{}},{'method':'turn/started','params':{}},{'id':1,'result':{'ok':True}}]
        proc = SimpleNamespace(stdin=io.StringIO(),stdout=io.StringIO('\n'.join(map(json.dumps,stream))+'\n'))
        rpc = Rpc(proc)
        self.assertEqual(rpc.call('test',{}),{'ok':True})
        self.assertEqual(rpc.event()['method'],'turn/started')
        self.assertIn('Interactive server requests',proc.stdin.getvalue())
    def test_turn_switch(self):
        class Fake:
            calls=[]
            def call(self,m,p):
                self.calls.append(p)
                self.events=iter([{'method':'thread/tokenUsage/updated','params':{'threadId':'same','turnId':'t','tokenUsage':{'last':{'totalTokens':10}}}}, {'method':'turn/completed','params':{'threadId':'same','turn':{'id':'t','status':'completed'}}}])
                return {'turn':{'id':'t'}}
            def event(self):return next(self.events)
        rpc=Fake()
        run_turn(rpc,'same','change text','gpt-6-luna','low',Path.cwd())
        result=run_turn(rpc,'same','fix auth','gpt-6.3-astra','high',Path.cwd(),True)
        self.assertEqual([p['model'] for p in rpc.calls],['gpt-6-luna','gpt-6.3-astra'])
        self.assertEqual([p['threadId'] for p in rpc.calls],['same','same'])
        self.assertEqual(rpc.calls[0]['sandboxPolicy']['type'],'readOnly')
        self.assertFalse(rpc.calls[1]['sandboxPolicy']['networkAccess'])
        self.assertEqual(result['token_usage']['last']['totalTokens'],10)
