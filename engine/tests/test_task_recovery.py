import contextlib,io,json,os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest,tempfile
import agent,conversation
import test_reliability as rel
from test_reliability import ScriptBrain,Log,Gate,message,call,assert_protocol

class ConversationTests(unittest.TestCase):
    def test_identity_does_not_impersonate_matthew(self):
        answer=conversation.answer('who are you?',agent.ROOT)
        self.assertIn('I’m Otto',answer);self.assertIn('not Matthew',answer)
    def test_motivation_offers_concrete_start_without_inventing_progress(self):
        answer=conversation.answer('motivate me',agent.ROOT)
        self.assertIn('ten focused minutes',answer)
        self.assertNotIn('you have already',answer.casefold())
    def test_mixed_action_request_cannot_take_light_path(self):
        self.assertIsNone(conversation.category('are you improved? Write a file to confirm it.'))
    def test_privacy_answer_distinguishes_no_inspection_from_no_access(self):
        answer=conversation.answer('Did you just inspect my API key or environment?',agent.ROOT)
        self.assertIn('haven’t run',answer);self.assertIn('permitted scope',answer)
        self.assertNotIn('do not have the capability',answer)
    def test_missing_briefing_does_not_invent_improvements(self):
        answer=conversation.answer('are you improved?','/nonexistent-otto-fixture')
        self.assertIn('cannot confirm',answer)
    def test_real_entry_point_status_loads_no_model_or_tools(self):
        cwd=os.getcwd()
        try:
            with tempfile.TemporaryDirectory(dir=agent.ROOT) as tmp,patch.object(agent,'ROOT',tmp),patch.object(agent,'load_config',return_value={}):
                Path(tmp,'BUILD-BRIEFING.json').write_text(json.dumps({'verified':['synthetic build checks'],'pending':['unfinished proof']}))
                with patch('sys.argv',['agent.py','--brain','local','are you improved?']),patch.object(agent,'Brain',side_effect=AssertionError('No model needed')),patch.object(agent.toolmod,'init_capabilities',side_effect=AssertionError('No tools needed')),contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(agent.main(),0)
            self.assertIn('tools=0',out.getvalue());self.assertIn('I’m Otto',out.getvalue());self.assertIn('Still unfinished',out.getvalue())
        finally:os.chdir(cwd)

class RecoveryRegressionTests(unittest.TestCase):
    setUp=rel.ReliabilityTests.setUp
    tearDown=rel.ReliabilityTests.tearDown
    run_script=rel.ReliabilityTests.run_script
    def test_refused_tool_still_answers_original_status_question(self):
        local=ScriptBrain([message(call('write_file',dict(path='/etc/otto-fixture',content='no'))),message(text='The write_file call was refused due to a denylist rule. I will not repeat the call.')])
        messages=[{'role':'system','content':'Synthetic test.'},{'role':'user','content':'are you improved?'}]
        bs=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        final=agent.run_loop(messages,self.state,bs,dict(local=local,frontier=ScriptBrain(enabled=False)),self.args,self.gate,self.log,5,False)
        self.assertIn('I’m Otto',final);self.assertIn('Still unfinished',final)
        self.assertTrue(any(json.loads(m['content']).get('refused') for m in messages if m['role']=='tool'))
        assert_protocol(messages)
    def test_errors_and_original_request_are_fed_back(self):
        def check(messages,defs,cancel):
            self.assertTrue(any('No such file' in m.get('content','') for m in messages if m['role']=='tool'))
            self.assertTrue(any('original task is still: Do the task.' in m.get('content','') for m in messages))
            return message(text='Here is the requested answer.')
        final,*_=self.run_script([message(call('read_file',dict(path=str(self.root/'missing')))),check])
        self.assertEqual(final,'Here is the requested answer.')
    def test_third_identical_call_never_executes_even_in_one_batch(self):
        tc=call('read_file',dict(path=str(self.root/'missing')))
        execute=agent.execute_tool
        with patch.object(agent,'execute_tool',wraps=execute) as spy:
            _,messages,*_=self.run_script([message(tc,tc,tc),message(text='The file does not exist; the rest of the task is complete.')])
        self.assertEqual(spy.call_count,2)
        self.assertTrue(any(json.loads(m['content']).get('repeat_blocked') for m in messages if m['role']=='tool'))
    def test_local_recovery_escalates_to_private_msi_not_frontier(self):
        local=ScriptBrain([message(call('write_file',{})),message(call('write_file',{}))])
        local.local_fallback={'base_url':'http://100.64.0.1:11434/v1','model':'msi-model','api_key':'synthetic-not-real'}
        target=str(self.root/'msi-recovered.txt')
        bridge=ScriptBrain([message(call('write_file',dict(path=target,content='recovered'))),message(call('read_file',dict(path=target))),message(text='Recovered on MSI.')]);frontier=ScriptBrain(name='frontier')
        messages=[{'role':'system','content':'Synthetic test.'},{'role':'user','content':'Write the fixture.'}]
        bs=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        with patch.object(agent,'Brain',return_value=bridge) as factory:
            final=agent.run_loop(messages,self.state,bs,dict(local=local,frontier=frontier),SimpleNamespace(brain='local',tag='routine',model=None),self.gate,self.log,6,False)
        self.assertEqual(final,'Recovered on MSI.');self.assertEqual(bs['recovery_route'],'msi_bridge')
        self.assertEqual(Path(target).read_text(),'recovered')
        self.assertEqual(factory.call_args.args[1]['api_key'],'');self.assertFalse(frontier.calls)
        self.assertTrue(any('missing argument: path' in m.get('content','') for m in bridge.calls[0][0]))
    def test_refusal_only_final_is_recentered_for_nonstatus_tasks(self):
        final,*_=self.run_script([message(call('run_shell',dict(command='rm -rf /'))),message(text='The tool call was refused.'),message(text='The allowed summary is ready; the deletion remains prohibited.')])
        self.assertEqual(final,'The allowed summary is ready; the deletion remains prohibited.')
    def test_missing_argument_cannot_end_the_task_as_tool_unavailable(self):
        p=str(self.root/'recovered.txt')
        final,*_=self.run_script([message(call('write_file',{})),message(text='I cannot write because the path argument was missing.'),message(call('write_file',dict(path=p,content='recovered'))),message(call('read_file',dict(path=p))),message(text='The corrected write succeeded and was verified.')])
        self.assertEqual(Path(p).read_text(),'recovered');self.assertIn('corrected write succeeded',final)

if __name__=='__main__':unittest.main()
