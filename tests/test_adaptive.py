import json
import tempfile
import unittest
from pathlib import Path
from router import choose, main
from optimizer import parse_local_request
from benchmark import metrics, compare
from unittest.mock import patch
from test_router import CONFIG, model

class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.catalog=[{**model(n,['low','medium','high'],'medium'),'inputModalities':['text','image']} for n in ['gpt-6-luna','gpt-6.2-sol','gpt-6.3-astra']]
    def test_retain_eligible(self):
        self.assertEqual(choose('medium',CONFIG,self.catalog,current='gpt-6-luna',sticky=True),('gpt-6-luna','medium'))
    def test_high_preference(self):
        self.assertEqual(choose('high',CONFIG,self.catalog,current='gpt-6-luna',sticky=True),('gpt-6.3-astra','high'))
    def test_preferred_mode(self):
        self.assertEqual(choose('medium',CONFIG,self.catalog,current='gpt-6-luna'),('gpt-6.2-sol','medium'))
    def test_missing_effort(self):
        self.catalog[0]=model('gpt-6-luna',['low'],'low')
        self.assertEqual(choose('medium',CONFIG,self.catalog,current='gpt-6-luna',sticky=True),('gpt-6.2-sol','medium'))
    def test_hidden_model(self):
        self.catalog[0]['hidden']=True
        self.assertEqual(choose('medium',CONFIG,self.catalog,current='gpt-6-luna',sticky=True),('gpt-6.2-sol','medium'))
    def test_image_capability(self):
        self.catalog[0]['inputModalities']=['text']
        self.assertEqual(choose('visual',CONFIG,self.catalog,current='gpt-6-luna',sticky=True,image=True),('gpt-6.2-sol','medium'))
    def test_not_eligible(self):
        self.assertEqual(choose('low',CONFIG,self.catalog,current='gpt-6.3-astra',sticky=True),('gpt-6-luna','low'))
    def test_exact_grammar(self):
        self.assertEqual(parse_local_request('Replace "Hello" with "Welcome" in "demo.txt"'),('demo.txt','Hello','Welcome'))
        self.assertIsNone(parse_local_request('Replace "Hello" with "Welcome" in "demo.txt" and deploy'))
    def test_local_no_process(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'demo.txt'; p.write_text('Hello'); log=Path(d)/'usage.jsonl'
            args=['router.py','--auto-local','--workspace',d,'--log',str(log),'Replace "Hello" with "Welcome" in "demo.txt"']
            with patch('sys.argv',args), patch('router.subprocess.Popen') as proc:
                self.assertEqual(main(),0); proc.assert_not_called(); self.assertEqual(p.read_text(),'Hello')
            with patch('sys.argv',args+['--write']), patch('router.subprocess.Popen') as proc:
                self.assertEqual(main(),0); proc.assert_not_called(); self.assertEqual(p.read_text(),'Welcome')
            self.assertEqual(metrics(log)['local_actions'],1)
    def test_incomplete_benchmark(self):
        with tempfile.TemporaryDirectory() as d:
            a=Path(d)/'a'; b=Path(d)/'b'
            a.write_text(json.dumps({'turn':'1','usage_delta':{'totalTokens':100,'inputTokens':90,'cachedInputTokens':10,'outputTokens':10}})+'\n')
            b.write_text(json.dumps({'turn':'2','usage_delta':{'totalTokens':50,'inputTokens':45,'cachedInputTokens':25,'outputTokens':5}})+'\n')
            c=compare(metrics(a),metrics(b)); self.assertEqual(c['observed_token_reduction_percent'],50); self.assertEqual(c['non_cached_input_reduction_percent'],75)
            b.write_text(json.dumps({'turn':'2','usage_delta':None})+'\n')
            self.assertIsNone(compare(metrics(a),metrics(b))['observed_token_reduction_percent'])
