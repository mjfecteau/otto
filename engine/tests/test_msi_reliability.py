"""Exercise the production entry point and actual loop; never touch production data."""
import contextlib
import copy
import http.server
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import approvals
import brains
import changes
import tools


def call(name, args, cid=None):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}


def message(*calls, text=None):
    return {"role": "assistant", "content": text, "tool_calls": list(calls)} if calls else {"role": "assistant", "content": text or "Done."}


def assert_protocol(messages):
    pending = []
    seen = set()
    for m in messages:
        if m['role'] == 'assistant' and m.get('tool_calls'):
            assert not pending, pending
            for tc in m['tool_calls']:
                assert tc['id'] and tc['id'] not in seen, tc
                seen.add(tc['id']); pending.append(tc['id'])
        elif m['role'] == 'tool':
            assert m['tool_call_id'] in pending, (m, pending)
            pending.remove(m['tool_call_id'])
            json.loads(m['content'])
        else:
            assert not pending, (m, pending)
    assert not pending, pending


class ScriptBrain:
    def __init__(self, responses=(), name='local', enabled=True):
        self.responses = list(responses)
        self.name = name; self.model = name + '-model'; self.model_hard = 'hard-model'
        self.enabled = enabled; self.calls = []; self.local_fallback = None

    def chat(self, messages, defs, cancel=None):
        assert_protocol(messages)
        self.calls.append((copy.deepcopy(messages), defs))
        response = self.responses.pop(0) if self.responses else message(text='Done.')
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(messages, defs, cancel)
        return copy.deepcopy(response)


class Gate:
    def __init__(self, decision=True):
        self.decision = decision; self.asked = []
    def ask(self, *args):
        self.asked.append(args)
        return self.decision


class Log:
    def __init__(self): self.lines = []
    def log(self, s): self.lines.append(s)


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='otto-test-', dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(changes, 'ROOT', str(self.root)); self.root_patch.start()
        changes._session = {'stamp': None, 'records': []}
        self.state = agent.RunState(); self.gate = Gate(); self.log = Log()
        self.args = SimpleNamespace(tag='routine', model=None, brain=None)

    def tearDown(self):
        changes._session = {'stamp': None, 'records': []}
        self.root_patch.stop(); self.tmp.cleanup()

    def run_script(self, responses, frontier=(), enabled=False, cap=10, auto=True):
        local = ScriptBrain(responses); fb = ScriptBrain(frontier, 'frontier', enabled)
        bstate = dict(brain=local, name='local', escalated=False, timeout_noted=False)
        messages = [{'role':'system','content':'Test safely.'},{'role':'user','content':'Do the task.'}]
        final = agent.run_loop(messages, self.state, bstate, dict(local=local, frontier=fb),
                               self.args, self.gate, self.log, cap, auto, 1)
        assert_protocol(messages)
        return final, messages, bstate, local, fb

    def test_mixed_batch_executes_reads_and_defers_all_consequences(self):
        target = str(self.root/'result.txt')
        self.run_script([message(call('write_file',dict(path=target,content='placeholder')),
                                 call('edit_file',dict(path=target,old_text='a',new_text='b')),
                                 call('delete_file',dict(path=target)),
                                 call('send_message',dict(channel='email',to='test',body='no')),
                                 call('read_file',dict(path=str(self.root/'missing'))))], cap=1)
        self.assertFalse(Path(target).exists()); self.assertFalse(self.gate.asked)
        self.assertEqual(len(self.state.pending_actions), 4)
        self.assertFalse(self.state.failures.get('write_file:'+json.dumps(dict(path=target,content='placeholder'),sort_keys=True)))

    def test_deferred_write_requires_fresh_call_and_readback(self):
        p = str(self.root/'out.txt')
        final, msgs, *_ = self.run_script([
            message(call('read_file',dict(path=str(self.root/'missing'))),call('write_file',dict(path=p,content='placeholder'))),
            message(call('write_file',dict(path=p,content='real data'))),
            message(text='Finished early'),
            message(call('read_file',dict(path=p))), message(text='Verified')])
        self.assertEqual(Path(p).read_text(),'real data')
        self.assertEqual(final,'Verified'); self.assertFalse(self.state.pending_writes)
        self.assertFalse(self.state.pending_actions)
        self.assertTrue(any('VERIFY' in s for s in self.log.lines))
        self.assertTrue(any('GATHER_FIRST' in m.get('content','') for m in msgs if m['role']=='tool'))

    def test_overwrite_requires_successful_read_not_search(self):
        p=self.root/'keep.txt'; p.write_text('keep')
        r=agent.execute_tool('write_file',dict(path=str(p),content='lose'), self.gate,self.state)
        self.assertIn('READ_BEFORE_OVERWRITE',r['error']); self.assertEqual(p.read_text(),'keep')
        agent.execute_tool('search_files',dict(path=str(p),pattern='keep'),self.gate,self.state)
        self.assertFalse(agent.execute_tool('write_file',dict(path=str(p),content='lose'),self.gate,self.state)['ok'])
        agent.execute_tool('read_file',dict(path=str(p)),self.gate,self.state)
        self.assertTrue(agent.execute_tool('write_file',dict(path=str(p),content='new'),self.gate,self.state)['ok'])
        self.assertIn(str(p),self.state.pending_writes)
        # A write is not a read; a second overwrite needs another inspection.
        self.assertFalse(agent.execute_tool('write_file',dict(path=str(p),content='again'),self.gate,self.state)['ok'])

    def test_new_or_empty_files_can_be_written(self):
        for name in ['new','empty']:
            p=self.root/name
            if name=='empty': p.touch()
            self.assertTrue(agent.execute_tool('write_file',dict(path=str(p),content='ok'),self.gate,self.state)['ok'])

    def test_malformed_native_arguments_return_errors_and_valid_protocol(self):
        for args in ['{"path": bad}', '[]', '', 'null']:
            final,msgs,*_=self.run_script([message(call('write_file',args,cid='reused'))],cap=1)
            result=json.loads(next(m['content'] for m in msgs if m['role']=='tool'))
            self.assertTrue(result['parse_error']); self.assertFalse(result['ok'])
            self.assertIn('JSON',result['error'])

    def test_unique_ids_across_steps_and_duplicate_provider_ids(self):
        _,msgs,*_=self.run_script([
            message(call('list_dir',dict(path=str(self.root)),'same'),call('list_dir',dict(path=str(self.root)),'same')),
            message(call('list_dir',dict(path=str(self.root)),'same')), message()])
        ids=[tc['id'] for m in msgs for tc in m.get('tool_calls',[])]
        self.assertEqual(ids,['call-1-1','call-1-2','call-2-1'])

    def test_text_fallback_synthesizes_assistant_tool_envelope(self):
        _,msgs,*_=self.run_script([message(text=json.dumps(dict(tool='list_dir',args=dict(path=str(self.root))))),message()])
        self.assertEqual(msgs[2]['tool_calls'][0]['id'],'call-1-1')

    def test_malformed_text_fallback_is_explicit_error(self):
        _,msgs,*_=self.run_script([message(text='<tool_call>{"name":"read_file","arguments": BAD}</tool_call>')],cap=1)
        self.assertTrue(json.loads(msgs[3]['content'])['parse_error'])

    def test_truncated_text_tool_calls_and_empty_string_args_are_errors(self):
        for text in ['<tool_call>{"name":"read_file","arguments":</tool_call>',
                     '{"tool":"read_file","args":',
                     '{"tool":"read_file","args":""}']:
            parsed=agent.fallback_tool_calls(text)
            self.assertTrue(parsed); self.assertTrue(parsed[0][2])

    def test_plan_preexit_nudge_then_completion(self):
        final,*_=self.run_script([message(call('update_plan',dict(steps=[dict(step='check',status='pending')]))),
                                 message(text='Too early'),
                                 message(call('update_plan',dict(steps=[dict(step='check',status='done')]))),message(text='Complete')])
        self.assertEqual(final,'Complete'); self.assertTrue(any('VERIFY' in s for s in self.log.lines))

    def test_repeated_early_finish_reports_unverified_writes(self):
        p=str(self.root/'unchecked')
        final,*_=self.run_script([message(call('write_file',dict(path=p,content='x'))),message(),message(),message()])
        self.assertIn('Unresolved:',final); self.assertIn(p,final)

    def test_max_steps_gets_tools_disabled_wrap_and_final_log(self):
        final,_,_,local,_=self.run_script([message(call('list_dir',dict(path=str(self.root)))),message(text='<think>hidden</think>Stopped cleanly')],cap=1)
        self.assertEqual(final,'Stopped cleanly'); self.assertIsNone(local.calls[-1][1])
        self.assertTrue(any(s.startswith('STEP 2 FINAL (') for s in self.log.lines))

    def test_wrap_never_executes_extra_tool_requests(self):
        p=str(self.root/'must-not-exist')
        final,*_=self.run_script([message(call('list_dir',dict(path=str(self.root)))),message(call('write_file',dict(path=p,content='no')))],cap=1)
        self.assertFalse(Path(p).exists()); self.assertIn('No further tools ran',final)

    def test_brain_failure_still_has_deterministic_report(self):
        final,*_=self.run_script([brains.BrainError('persistent'),brains.BrainError('still offline')])
        self.assertIn('Final summary unavailable',final)

    def test_empty_wrap_still_reports(self):
        final,*_=self.run_script([message(call('list_dir',dict(path=str(self.root)))),{'role':'assistant','content':''}],cap=1)
        self.assertIn('no final summary',final)

    def test_not_approved_never_counts_as_failure_or_escalates(self):
        self.gate=Gate(False)
        tc=call('delete_file',dict(path=str(self.root/'nothing')))
        _,_,bstate,*_=self.run_script([message(tc),message(tc),message()],enabled=True)
        self.assertFalse(self.state.failures); self.assertEqual(bstate['name'],'local')
        self.assertEqual(len(self.gate.asked),1)  # Mac denies once and closes that exact call; no re-prompt

    def test_denylist_refusals_never_count_as_failure_or_prompt(self):
        tc=call('run_shell',dict(command='rm -rf /'))
        _,_,bstate,*_=self.run_script([message(tc),message(tc),message()],enabled=True)
        self.assertFalse(self.state.failures); self.assertEqual(bstate['name'],'local'); self.assertFalse(self.gate.asked)

    def test_same_error_twice_nudges_and_escalates(self):
        tc=call('read_file',dict(path=str(self.root/'missing')))
        final,msgs,bstate,_,fb=self.run_script([message(tc),message(tc)],frontier=[message(text='Recovered')],enabled=True)
        self.assertEqual(final,'Recovered'); self.assertEqual(bstate['name'],'frontier')
        self.assertTrue(any('RECOVERY:' in m.get('content','') for m in msgs))
        self.assertEqual(fb.model,'frontier-model')

    def test_loop_breaker_without_frontier(self):
        tc=call('read_file',dict(path=str(self.root/'missing')))
        _,msgs,bstate,*_=self.run_script([message(tc),message(tc),message()])
        self.assertEqual(bstate['name'],'local'); self.assertTrue(any('RECOVERY:' in m.get('content','') for m in msgs))

    def test_failure_keys_do_not_collide_after_120_chars(self):
        base='a'*130
        for suffix in ['x','y']:
            self.assertFalse(agent._record_failure(self.state,'read_file',dict(path=base+suffix),dict(ok=False,error='missing')))
        self.assertEqual(len(self.state.failures),2)

    def test_persistent_local_brain_error_escalates_to_frontier(self):
        self.args.model='local-only-name'
        final,_,bstate,_,fb=self.run_script([brains.BrainError('exhausted retries')],frontier=[message(text='Frontier recovered')],enabled=True)
        self.assertEqual(final,'Frontier recovered'); self.assertEqual(bstate['name'],'frontier')
        self.assertEqual(fb.model,'frontier-model')

    def test_hard_tag_selects_hard_frontier_model(self):
        self.args.tag='hard'
        self.run_script([brains.BrainError('offline')],frontier=[message()],enabled=True)
        # No API request is made by these scripted brains.
        self.assertTrue(any('ESCALATION:' in s for s in self.log.lines))

    def test_compaction_keeps_protocol_json_and_full_transcript(self):
        result=dict(ok=True,path='example',content='x'*20000)
        messages=[{'role':'system','content':'sys'},{'role':'user','content':'task'},
                  message(call('read_file',dict(path='example'),'call-1-1')),
                  dict(role='tool',tool_call_id='call-1-1',content=agent._tool_blob(result))]
        messages += [message(text='continued') for _ in range(8)]
        original=copy.deepcopy(messages); compact=agent._compact_messages(messages)
        self.assertEqual(messages,original); self.assertTrue(json.loads(compact[3]['content'])['compacted'])
        self.assertLess(len(compact[3]['content']),1200); assert_protocol(compact)
        self.assertTrue(json.loads(messages[3]['content'])['truncated'])

    def test_invalid_argument_types_report_errors_without_crashing(self):
        for name, args in [('run_shell',dict(command=None)),('write_file',dict(path=3,content=[])),('edit_file',dict(path=[],old_text='x',new_text='y'))]:
            self.assertFalse(agent.execute_tool(name,args,self.gate,self.state)['ok'])
        self.run_script([message(call('read_file',dict(path=str(self.root/'missing'))),call('write_file',dict(path=[],content='x')))],cap=1)

    def test_context_budget_removes_whole_old_exchanges(self):
        msgs=[dict(role='system',content='sys'),dict(role='user',content='task')]
        for i in range(60):
            msgs.extend([message(call('write_file',dict(path='example',content='x'*3000),'call-%d-1'%i)),
                         dict(role='tool',tool_call_id='call-%d-1'%i,content=json.dumps(dict(ok=True,output='z'*3000)))])
        compact=agent._compact_messages(msgs); assert_protocol(compact)
        self.assertLess(len(json.dumps(compact)),53000)
        self.assertEqual(len(msgs),122)
        self.assertTrue(any('Earlier exchanges compacted' in m.get('content','') for m in compact))

    def test_read_file_truncation_is_visible_and_ranges_work(self):
        p=self.root/'long'; p.write_text('A'*21000+'\nEND\n')
        r=tools.read_file(str(p)); self.assertTrue(r['truncated']); self.assertIn('truncated',r['content'])
        r=tools.read_file(str(p),2,2); self.assertEqual(r['content'],'END\n'); self.assertFalse(r['truncated'])

    def test_edit_file_change_capture_and_revert_contract(self):
        p=self.root/'file'; p.write_text('alpha\nbeta\n')
        changes.begin('20261205-230001')
        r=agent.execute_tool('edit_file',dict(path=str(p),old_text='beta',new_text='BETA'),self.gate,self.state)
        self.assertTrue(r['ok']); recs=changes.run_changes('20261205-230001')
        self.assertEqual(recs[0]['tool'],'edit_file'); self.assertTrue(recs[0]['revertable'])
        self.assertTrue(changes.revert_one('20261205-230001',recs[0]['id'])['ok']); self.assertEqual(p.read_text(),'alpha\nbeta\n')

    def test_ambiguous_edit_rejected_and_replace_all_explicit(self):
        p=self.root/'file'; p.write_text('x x')
        self.assertFalse(tools.edit_file(str(p),'x','y')['ok']); self.assertEqual(p.read_text(),'x x')
        self.assertTrue(tools.edit_file(str(p),'x','y',True)['ok']); self.assertEqual(p.read_text(),'y y')

    def test_new_tools_preserve_home_boundary_and_brakes(self):
        outside=self.root/'link'; outside.symlink_to('/etc/hosts')
        self.assertTrue(tools.edit_file(str(outside),'localhost','other')['refused'])
        for name in ['edit_file','write_file','search_files','read_file']:
            self.assertFalse(tools.needs_approval(name,{}))
        for name in ['delete_file','send_message']:
            self.assertTrue(tools.needs_approval(name,{}))
        for command in ['rm -rf /','mkfs.ext4 /dev/sda','shutdown -h now','dd if=x of=/dev/sda']:
            self.assertTrue(tools.would_deny('run_shell',dict(command=command)))
        self.assertTrue(tools.needs_approval('run_shell',dict(command='rm /tmp/specific')))

    def test_search_is_readonly_and_skips_binary_and_ignored_dirs(self):
        (self.root/'a.txt').write_text('needle\n'); (self.root/'binary').write_bytes(b'\x00needle')
        (self.root/'.git').mkdir(); (self.root/'.git'/'ignored').write_text('needle')
        r=tools.search_files('needle',str(self.root)); self.assertEqual(r['count'],1)
        self.assertEqual((self.root/'a.txt').read_text(),'needle\n')

    def test_strip_closed_and_unclosed_think_blocks(self):
        self.assertEqual(brains.strip_thinking('<THINK>secret</THINK>Answer'),'Answer')
        self.assertEqual(brains.strip_thinking('Answer<think>secret'),'Answer')

    @patch('connections.local_paths', return_value={'primary':True,'fallback':False})
    def test_cli_logs_and_report_marker_are_server_compatible(self, _transport):
        local=ScriptBrain([message(text='Final from CLI')]); fb=ScriptBrain(name='frontier',enabled=False)
        cfg=agent.load_config(); cfg['brains']={'local':{},'frontier':{}}
        cfg['mcp_servers'] = {}
        cfg['routing'] = {'default':'local','router':False}
        cfg['spend'] = {'daily_budget_usd':None}
        old=os.getcwd(); out=io.StringIO()
        try:
            with patch.object(agent,'ROOT',str(self.root)),patch.object(agent,'load_config',return_value=cfg), \
                 patch.object(agent,'Brain',side_effect=lambda name,cfg: local if name=='local' else fb), \
                 patch.object(sys,'argv',['agent.py','--brain','local','test']),contextlib.redirect_stdout(out):
                self.assertEqual(agent.main(),0)
        finally: os.chdir(old)
        text=out.getvalue(); self.assertIn('START brain=local model=',text)
        self.assertIn('STEP 1 FINAL (',text); self.assertIn('=== AGENT ===\nFinal from CLI',text)


class TransportTests(unittest.TestCase):
    def test_retry_transient_http_and_timeout_but_not_auth(self):
        cfg=dict(base_url='http://unused',model='test',max_retries=2)
        payload=json.dumps({'choices':[{'message':message(text='recovered')} ]})
        for first in [(503,'busy'), socket.timeout('temporary timeout'), OSError('reset')]:
            with self.subTest(first=first):
                with patch.object(brains,'_post_json_once',side_effect=[first,(200,payload)]) as post:
                    self.assertEqual(brains.Brain('local',cfg).chat([],[])['content'],'recovered')
                    self.assertEqual(post.call_count,2)
        with patch.object(brains,'_post_json_once',return_value=(401,'unauthorized')) as post:
            with self.assertRaises(brains.BrainError): brains.Brain('local',cfg).chat([],[])
            self.assertEqual(post.call_count,1)

    def test_persistent_transient_failure_has_bounded_retries(self):
        with patch.object(brains,'_post_json_once',return_value=(503,'busy')) as post:
            with self.assertRaises(brains.BrainError):
                brains.Brain('local',dict(base_url='http://unused',model='test',max_retries=1)).chat([],[])
            self.assertEqual(post.call_count,2)

    def test_cancel_before_attach_prevents_request(self):
        token=brains.CancelToken(); token.cancel()
        with patch.object(brains,'_post_json_once') as post:
            with self.assertRaises(brains.BrainCancelled):
                brains.Brain('local',dict(base_url='http://unused',model='test')).chat([],[],token)
            post.assert_not_called()

    def test_real_socket_cancel_before_headers_and_during_close_body(self):
        for headers_first in [False,True]:
            with self.subTest(headers_first=headers_first):
                started=threading.Event(); release=threading.Event(); disconnected=threading.Event()
                class Handler(http.server.BaseHTTPRequestHandler):
                    def log_message(self,*args): pass
                    def do_POST(self):
                        self.rfile.read(int(self.headers.get('Content-Length','0')))
                        if headers_first:
                            self.send_response(200); self.send_header('Connection','close'); self.end_headers()
                            self.wfile.write(b'{'); self.wfile.flush()
                        started.set()
                        self.connection.settimeout(2)
                        try:
                            if self.connection.recv(1)==b'': disconnected.set()
                        except OSError: pass
                        release.wait(1)
                server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
                server.daemon_threads=True
                threading.Thread(target=server.serve_forever,daemon=True).start()
                try:
                    b=brains.Brain('local',dict(base_url='http://127.0.0.1:%d'%server.server_port,model='test',timeout_secs=4))
                    token=brains.CancelToken(); thread,box=agent._start_chat(b,[],[],token)
                    self.assertTrue(started.wait(2)); time.sleep(.05); token.cancel(); thread.join(1)
                    self.assertFalse(thread.is_alive()); self.assertIsInstance(box.get('err'),brains.BrainCancelled)
                    self.assertTrue(disconnected.wait(1),'server did not observe client disconnect')
                finally: release.set(); server.shutdown(); server.server_close()

    def test_auto_timeout_cancels_local_before_frontier_starts(self):
        ended=threading.Event()
        def slow(messages,defs,cancel):
            cancel.wait(2); ended.set(); raise brains.BrainCancelled('cancelled')
        local=ScriptBrain([slow]); fb=ScriptBrain(name='frontier')
        def recovered(messages,defs,cancel):
            self.assertTrue(ended.is_set()); return message(text='recovered')
        fb.responses=[recovered]
        state=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        result=agent._call_brain(state,[],[],True,.05,dict(local=local,frontier=fb),SimpleNamespace(model=None,tag='routine'),Log())
        self.assertEqual(result['content'],'recovered'); self.assertEqual(state['name'],'frontier')

    def test_disabled_frontier_waits_for_local_after_auto_timeout(self):
        def slow(messages,defs,cancel):
            time.sleep(.05); self.assertFalse(cancel.cancelled); return message(text='local completed')
        local=ScriptBrain([slow]); fb=ScriptBrain(name='frontier',enabled=False)
        state=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        result=agent._call_brain(state,[],[],True,.01,dict(local=local,frontier=fb),SimpleNamespace(model=None,tag='routine'),Log())
        self.assertEqual(result['content'],'local completed'); self.assertFalse(fb.calls)

    def test_explicit_local_timeout_is_not_overridden(self):
        local=ScriptBrain([message(text='local')]); fb=ScriptBrain(name='frontier')
        state=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        self.assertEqual(agent._call_brain(state,[],[],False,.01,dict(local=local,frontier=fb),SimpleNamespace(model=None,tag='routine'),Log())['content'],'local')
        self.assertFalse(fb.calls)

class RefusalRecoveryTests(unittest.TestCase):
    """Denylist refusal must steer the run back to the user's request:
    never repeat the refused call, never end by only reporting it."""
    PROTECTED = '/etc/otto-refusal-probe'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='otto-test-', dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(changes, 'ROOT', str(self.root)); self.root_patch.start()
        changes._session = {'stamp': None, 'records': []}
        self.state = agent.RunState(); self.gate = Gate(); self.log = Log()
        self.args = SimpleNamespace(tag='routine', model=None, brain=None)

    def tearDown(self):
        changes._session = {'stamp': None, 'records': []}
        self.root_patch.stop(); self.tmp.cleanup()

    def run_task(self, responses, task='are you improved?', cap=10):
        local = ScriptBrain(responses); fb = ScriptBrain((), 'frontier', False)
        bstate = dict(brain=local, name='local', escalated=False, timeout_noted=False)
        messages = [{'role':'system','content':'Test safely.'},{'role':'user','content':task}]
        with patch.object(agent.conversation, 'answer', return_value=None):
            final = agent.run_loop(messages, self.state, bstate, dict(local=local, frontier=fb),
                                   self.args, self.gate, self.log, cap, True, 1)
        assert_protocol(messages)
        return final, messages

    def tool_results(self, messages):
        return [json.loads(m['content']) for m in messages if m['role']=='tool']

    def test_refused_write_steers_back_is_never_repeated_and_still_answers(self):
        attempt = call('write_file', dict(path=self.PROTECTED, content='x'))
        answer = 'Yes - the loop rebuild, MCP and browser tools, and a refreshed project briefing all landed today.'
        final, msgs = self.run_task([message(attempt), message(attempt), message(text=answer)])
        self.assertEqual(final, answer)
        results = self.tool_results(msgs)
        self.assertTrue(results[0]['refused']); self.assertNotIn('already_refused', results[0])
        self.assertTrue(results[1]['already_refused'])
        self.assertFalse(Path(self.PROTECTED).exists())
        self.assertTrue(self.state.refused_calls); self.assertFalse(self.state.failures)
        self.assertFalse(self.gate.asked)
        notes = [m.get('content','') for m in msgs if m['role']=='user']
        self.assertTrue(any('REFUSAL:' in n and 'are you improved?' in n for n in notes))

    def test_refusal_only_ending_is_nudged_into_answering(self):
        attempt = call('write_file', dict(path=self.PROTECTED, content='x'))
        refusal_only = 'The write_file call was refused due to a denylist rule. I will not repeat the call.'
        answer = 'Yes - I am improved: the rebuilt loop, MCP tools and browser tools are live, and my briefing was refreshed today.'
        final, msgs = self.run_task([message(attempt), message(text=refusal_only), message(text=answer)])
        self.assertEqual(final, answer)
        self.assertTrue(any('REFUSAL-RECOVERY' in s for s in self.log.lines))
        notes = [m.get('content','') for m in msgs if m['role']=='user']
        self.assertTrue(any('only reports the refused/failed call' in n and 'are you improved?' in n for n in notes))

    def test_workspace_task_still_succeeds_and_protected_write_still_refused(self):
        r = agent.execute_tool('write_file', dict(path=self.PROTECTED, content='x'), self.gate, self.state)
        self.assertFalse(r['ok']); self.assertTrue(r['refused'])
        self.assertFalse(Path(self.PROTECTED).exists())
        p = str(self.root/'note.txt')
        final, _ = self.run_task([
            message(call('write_file', dict(path=p, content='hello'))),
            message(call('read_file', dict(path=p))),
            message(text='Saved and verified.')], task='Save a note and check it.')
        self.assertEqual(final, 'Saved and verified.')
        self.assertEqual(Path(p).read_text(), 'hello')
        self.assertFalse(self.state.pending_writes)

    def test_refusal_followed_by_real_work_is_not_nudged(self):
        p = str(self.root/'note.txt')
        summary = 'Done. The protected write was refused by the denylist, but your note is saved and verified.'
        final, _ = self.run_task([
            message(call('write_file', dict(path=self.PROTECTED, content='x'))),
            message(call('write_file', dict(path=p, content='real'))),
            message(call('read_file', dict(path=p))),
            message(text=summary)], task='Save a note and check it.')
        self.assertEqual(final, summary)
        self.assertFalse(any('REFUSAL-RECOVERY' in s for s in self.log.lines))


class ClaimPathAnnounceTests(unittest.TestCase):
    """Fix-2 guards: paths are used exactly as given, success claims need
    a real read-back, and announcing an action is not doing it."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='otto-test-', dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(changes, 'ROOT', str(self.root)); self.root_patch.start()
        changes._session = {'stamp': None, 'records': []}
        self.state = agent.RunState(); self.gate = Gate(); self.log = Log()
        self.args = SimpleNamespace(tag='routine', model=None, brain=None)

    def tearDown(self):
        changes._session = {'stamp': None, 'records': []}
        self.root_patch.stop(); self.tmp.cleanup()

    def run_task(self, responses, task, cap=10):
        local = ScriptBrain(responses); fb = ScriptBrain((), 'frontier', False)
        bstate = dict(brain=local, name='local', escalated=False, timeout_noted=False)
        messages = [{'role':'system','content':'Test safely.'},{'role':'user','content':task}]
        with patch.object(agent.conversation, 'answer', return_value=None):
            final = agent.run_loop(messages, self.state, bstate, dict(local=local, frontier=fb),
                                   self.args, self.gate, self.log, cap, True, 1)
        assert_protocol(messages)
        return final, messages, local

    def notes(self, messages):
        return [m.get('content','') for m in messages if m['role']=='user']

    def test_tool_results_carry_canonical_absolute_path(self):
        p = self.root/'sub'/'note.txt'
        r = agent.execute_tool('write_file', dict(path=str(p), content='x'), self.gate, self.state)
        self.assertTrue(r['ok']); self.assertEqual(r['path'], str(p))
        self.assertTrue(os.path.isabs(r['path']))
        r = agent.execute_tool('read_file', dict(path=str(p)), self.gate, self.state)
        self.assertTrue(r['ok']); self.assertEqual(r['path'], str(p))

    def test_path_mismatch_note_fires_on_relativized_write(self):
        wanted = str(self.root/'note.txt')
        wrong = str(self.root/'personal-agent'/'note.txt')
        task = 'Write the note to %s with the content hello.' % wanted
        final, msgs, _ = self.run_task([
            message(call('write_file', dict(path=wrong, content='hello'))),
            message(call('write_file', dict(path=wanted, content='hello'))),
            message(call('read_file', dict(path=wanted))),
            message(text='Written to the requested path and read back.')], task=task)
        self.assertEqual(final, 'Written to the requested path and read back.')
        self.assertEqual(Path(wanted).read_text(), 'hello')
        self.assertTrue(any('PATH MISMATCH' in n and wanted in n and wrong in n
                            for n in self.notes(msgs)))
        self.assertTrue(any('PATH MISMATCH' in s for s in self.log.lines))

    def test_verification_claim_nudged_without_readback(self):
        p = str(self.root/'note.txt')
        final, msgs, _ = self.run_task([
            message(call('write_file', dict(path=p, content='hello'))),
            message(text='The file %s was written and verified.' % p),
            message(call('read_file', dict(path=p))),
            message(text='Read back: the file contains hello.')],
            task='Save the note.')
        self.assertEqual(final, 'Read back: the file contains hello.')
        self.assertTrue(any('CLAIM-CHECK' in s for s in self.log.lines))
        self.assertTrue(any('CLAIM-CHECK' in n and p in n for n in self.notes(msgs)))

    def test_honest_write_and_readback_is_not_nudged(self):
        p = str(self.root/'note.txt')
        summary = 'Saved and verified: the note is at the requested path.'
        final, _, local = self.run_task([
            message(call('write_file', dict(path=p, content='hello'))),
            message(call('read_file', dict(path=p))),
            message(text=summary)], task='Save the note.')
        self.assertEqual(final, summary)
        self.assertEqual(len(local.calls), 3)
        self.assertFalse(any('CLAIM-CHECK' in s for s in self.log.lines))
        self.assertFalse(any('ANNOUNCED-ACTION' in s for s in self.log.lines))

    def test_announcement_nudge_fires_on_unexecuted_announcement(self):
        p = self.root/'existing.txt'; p.write_text('data')
        final, msgs, _ = self.run_task([
            message(call('read_file', dict(path=str(p)))),
            message(text='I will proceed with that now.'),
            message(call('read_file', dict(path=str(p)))),
            message(text='Acted, then finished.')], task='Read the file, then act on it.')
        self.assertEqual(final, 'Acted, then finished.')
        self.assertTrue(any('ANNOUNCED-ACTION' in s for s in self.log.lines))
        self.assertTrue(any('ANNOUNCED-ACTION' in n for n in self.notes(msgs)))

    def test_normal_completed_summary_is_not_nudged(self):
        p = str(self.root/'note.txt')
        summary = 'All done. The note was saved with the requested content and read back above.'
        final, _, local = self.run_task([
            message(call('write_file', dict(path=p, content='hello'))),
            message(call('read_file', dict(path=p))),
            message(text=summary)], task='Save the note.')
        self.assertEqual(final, summary)
        self.assertEqual(len(local.calls), 3)
        self.assertFalse(any('CLAIM-CHECK' in s or 'ANNOUNCED-ACTION' in s
                             for s in self.log.lines))


if __name__=='__main__': unittest.main(verbosity=2)
