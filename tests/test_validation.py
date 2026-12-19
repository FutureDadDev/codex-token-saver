import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from benchmark import compare, metrics
from live_benchmark import CONFIG, FIRST, SECOND, TASKS, evaluate, run_pair
from optimizer import context_sample, parse_local_request, replace_exact, summarize
import router
from test_router import model


class ValidationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root/'log.jsonl'

    def test_local_rejects_overlaps_and_unpaired_grammar(self):
        path = self.root/'file.txt'
        path.write_bytes(b'aaa')
        for request in ('Replace "aa" with "b" in "file.txt"', 'Replace "a" to "b" in "file.txt"',
                        'Change "aaa" with "b" in "file.txt"'):
            args = ['router.py','--auto-local','--write','--workspace',str(self.root),'--log',str(self.log),request]
            with patch('sys.argv',args), patch('router.subprocess.Popen') as proc:
                with self.assertRaises(ValueError):
                    router.main()
                proc.assert_not_called()
            self.assertEqual(path.read_bytes(),b'aaa')
            self.assertFalse(self.log.exists())
        self.assertEqual(parse_local_request('Change "a" to "" in "file.txt".'), ('file.txt','a',''))

    def test_rooted_and_stream_paths(self):
        for name in ('/root.txt','doc.txt:stream.txt','C:relative.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace_exact(self.root,name,'a','b')

    def test_reparse_point_rejected(self):
        path = self.root/'file.txt'
        path.write_bytes(b'hello')
        with patch.object(Path,'lstat') as info:
            info.return_value.st_mode = path.stat().st_mode
            info.return_value.st_file_attributes = 0x400
            with self.assertRaisesRegex(ValueError,'reparse'):
                replace_exact(self.root,path.name,'hello','bye',True)
        self.assertEqual(path.read_bytes(),b'hello')

    def test_growth_requires_adjacent_samples_per_thread(self):
        rows = []
        for thread, size in [('a',10),('b',900),('a',25),('a',None),('a',800)]:
            usage = {'last':{'inputTokens':size}, 'modelContextWindow':1000, 'total':{'inputTokens':9999}}
            rows.append({'turn':str(len(rows)), 'thread':thread, 'token_usage':usage})
        self.log.write_text('\n'.join(map(json.dumps, rows)))
        self.assertEqual(summarize(self.log)['context'], dict(samples=4,peak_input_tokens=900,
                         peak_window_percent=90,adjacent_pairs=1,largest_input_change=15))
        self.assertEqual(context_sample({'last':{'inputTokens':1},'modelContextWindow':0}), (1,None))
        self.assertEqual(context_sample({'last':{'inputTokens':True}}), (None,None))

    def test_incomplete_or_unsuccessful_logs(self):
        row = {'turn':'a','status':'completed','usage_delta':{'totalTokens':100}}
        self.log.write_text(json.dumps(row))
        base = metrics(self.log)
        for bad in (json.dumps(row)+'\n{',json.dumps(row)+'\n[]',json.dumps(dict(row,status='failed')),
                    json.dumps(dict(row,usage_delta={'totalTokens':-1})),
                    json.dumps(dict(row,usage_delta={'totalTokens':False}))):
            with self.subTest(bad=bad):
                self.log.write_text(bad)
                self.assertIsNone(compare(base,metrics(self.log))['observed_token_reduction_percent'])

    def test_window_warning_and_web_tool_observation(self):
        events = [
            ('item/started',{'item':{'type':'webSearch'}}),
            ('thread/tokenUsage/updated',{'tokenUsage':{'last':{'inputTokens':800},'modelContextWindow':1000}}),
            ('turn/completed',{'turn':{'id':'t','status':'completed'}}),
        ]
        class Server:
            def call(self, method, params):
                if method != 'turn/start':
                    raise AssertionError('Monitoring must not start additional work')
                return {'turn':{'id':'t'}}

            def event(self):
                method, details = events.pop(0)
                return {'method':method,'params':{'threadId':'x','turnId':'t',**details}}

        warning = io.StringIO()
        with contextlib.redirect_stderr(warning):
            record = router.run_turn(Server(),'x','prompt',FIRST,'low',self.root)
        self.assertTrue(record['tool_seen'])
        self.assertIn('800 tokens',warning.getvalue())

    def test_limited_profile_conflicts_before_startup(self):
        for flags in (['--limited-tools','--write'],['--limited-tools','--image','x'],
                      ['--limited-tools','--resume','x'], ['--ephemeral','--resume','x']):
            with patch('sys.argv',['router.py',*flags]), patch('router.subprocess.Popen') as proc, \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                router.main()
            proc.assert_not_called()

    def simulate(self, policy, reset=False):
        config = self.root/'config.json'
        config.write_text(json.dumps(CONFIG))
        args = ['router.py','--workspace',str(self.root),'--log',str(self.log),'--config',str(config),
                '--ephemeral','--limited-tools','--routing',policy]
        prompts = [p for p, _ in TASKS] + ['/quit']
        if reset:
            prompts.insert(1,'/new')
        starts, turns, events = [], [], []

        def call(method, params):
            if method == 'thread/start':
                starts.append(params)
                return {'thread':{'id':str(len(starts)), 'ephemeral':True},'sandbox':{'type':'readOnly'}}
            self.assertEqual(method,'turn/start')
            turns.append(params)
            turn = {'id':str(len(turns)), 'status':'completed'}
            events.append({'method':'turn/completed','params':{'threadId':params['threadId'],'turn':turn}})
            return {'turn':turn}

        class FakeServer:
            def __init__(self, process):
                self.call = call

            def initialize(self):
                pass

            def models(self):
                return [model(name,['low','medium','high'],'medium') for name in (FIRST, SECOND)]

            def event(self, timeout):
                return events.pop(0)

        with patch.object(router,'Rpc', FakeServer), patch('router.shutil.which',return_value='codex'), \
                patch('router.subprocess.Popen'), patch('sys.argv',args), patch('builtins.input',side_effect=prompts), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(router.main(),0)
        self.assertEqual(len(starts),2 if reset else 1)
        for start in starts:
            self.assertTrue(start['ephemeral'])
            self.assertEqual(start['sandbox'],'read-only')
            self.assertIs(start['config']['features.shell_tool'],False)
            self.assertEqual(start['config']['web_search'],'disabled')
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([t['model'] for t in turns], [r['requested_model'] for r in rows])
        return rows

    def test_automatic_retention_and_quality_gate(self):
        rows = self.simulate('adaptive')
        answers = [a for _, a in TASKS]
        self.assertTrue(all(evaluate('adaptive',rows,answers).values()))
        self.assertFalse(evaluate('adaptive',rows,answers[:-1])['exact_answers'])
        rows[0]['tool_seen'] = True
        self.assertFalse(evaluate('adaptive',rows,answers)['no_observed_tools'])

    def test_automatic_preferred(self):
        self.assertTrue(all(evaluate('preferred',self.simulate('preferred'),[a for _, a in TASKS]).values()))

    def test_reset_clears_stickiness(self):
        rows = self.simulate('adaptive',reset=True)
        self.assertNotEqual(rows[0]['thread'],rows[1]['thread'])
        self.assertEqual(rows[1]['requested_model'],SECOND)
        self.assertFalse(rows[1]['retained_over_preference'])

    def test_failed_quality_stops_comparison_and_preserves_logs(self):
        with patch('live_benchmark.run_case',return_value={'checks':{'exact_answers':False}}) as run, \
                patch('live_benchmark.time.sleep'):
            output = self.root/'case'
            report = run_pair(output,['preferred','adaptive'])
            self.assertFalse(report['passed'])
            self.assertNotIn('observed_token_reduction_percent',report)
            with self.assertRaises(FileExistsError):
                run_pair(output,['preferred','adaptive'])
            run.assert_called_once()
