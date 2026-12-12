import contextlib,copy,http.client,io,json,os,sys,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import MagicMock,patch
RUNTIME=Path(__file__).resolve().parents[1]/'runtime';sys.path.insert(0,str(RUNTIME))
import session_context as sc,model_transport as mt,agent,brains,server
class ContextTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);(self.root/'logs').mkdir();self.stamp='20261212-120000'
 def tearDown(self):self.tmp.cleanup()
 def save(self,messages):p=self.root/'logs'/('transcript-'+self.stamp+'.json');p.write_text(json.dumps(messages));return p
 def test_new_chat_reads_no_saved_history(self):self.assertEqual(sc.load_context(self.root),[])
 def test_rejects_paths_missing_history_and_invalid_json(self):
  for value in ['../auth','/etc/passwd','20261212-120000.json',{},'20261212-120001']:
   with self.assertRaises(sc.ContextError):sc.load_context(self.root,value)
  self.save([]).write_text('not JSON')
  with self.assertRaises(sc.ContextError):sc.load_context(self.root,self.stamp)
 def test_rejects_symlink_even_to_a_valid_json_file(self):
  p=self.root/'outside';p.write_text('[]');(self.root/'logs'/('transcript-'+self.stamp+'.json')).symlink_to(p)
  with self.assertRaises(sc.ContextError):sc.load_context(self.root,self.stamp)
 def test_retains_unicode_and_final_answers_but_never_old_system_or_tools(self):
  p=self.save([{'role':'system','content':'secret instruction'},{'role':'user','content':'Équipe 7429'},{'role':'assistant','content':'Working','tool_calls':[{'function':{'name':'write_file'}}]},{'role':'tool','content':'private tool data'},{'role':'assistant','content':'Done.'}]);original=p.read_bytes()
  self.assertEqual(sc.load_context(self.root,self.stamp),[{'role':'user','content':'Équipe 7429'},{'role':'assistant','content':'Done.'}]);self.assertEqual(p.read_bytes(),original)
 def test_separate_parent_selection_isolated(self):
  self.save([{'role':'user','content':'alpha'}]);other=self.root/'logs/transcript-20261212-120001.json';other.write_text('[{"role":"user","content":"beta"}]')
  self.assertNotIn('beta',str(sc.load_context(self.root,self.stamp)))
 def test_history_is_bounded_by_whole_exchanges(self):
  self.save([{'role':role,'content':str(i)} for i in range(12) for role in ['user','assistant']]);m=sc.load_context(self.root,self.stamp);self.assertEqual(len(m),16);self.assertEqual(m[0]['content'],'4')
  self.assertEqual(len(sc.load_context(self.root,self.stamp,max_chars=4)),2)
 def test_oversized_latest_exchange_requires_explicit_new_chat(self):
  self.save([{'role':'user','content':'x'*25}])
  with self.assertRaises(sc.ContextError):sc.load_context(self.root,self.stamp,max_chars=24)
 def test_only_explicit_retry_inherits_the_previous_action(self):
  past=[{'role':'user','content':'Create result.json.'},{'role':'assistant','content':'Failed.'}]
  self.assertIn('Create result.json.',sc.effective_task('Try again.',past));self.assertEqual(sc.effective_task('What happened?',past),'What happened?')
 def test_runtime_facts_separate_app_from_inference_and_exclude_credentials(self):
  original=[{'role':'system','content':'Current instructions'}];cfg={'machine_label':'Mac app','brains':{'local':{'base_url':'http://user:password@100.64.0.5:11434/v1?secret=hidden','location':'MSI EdgeXpert','api_key':'never-send-this'}}}
  messages=sc.contextual_messages(original,cfg,'local','fixture');self.assertIn('MSI EdgeXpert',messages[0]['content']);self.assertIn('Mac app',messages[0]['content'])
  for secret in ['password','never-send-this','secret=hidden']:self.assertNotIn(secret,messages[0]['content'])
  self.assertEqual(original[0]['content'],'Current instructions')
 def test_log_reservation_never_overwrites_prior_log(self):
  stamp,path,f=sc.reserve_log(self.root/'logs');f.write('preserve');f.close();stamp2,path2,f2=sc.reserve_log(self.root/'logs');f2.close();self.assertNotEqual(stamp,stamp2);self.assertEqual(path.read_text(),'preserve')
class Response(io.BytesIO):
 def __enter__(self):return self
 def __exit__(self,*args):self.close()
class TransportTests(unittest.TestCase):
 def request(self,**kwargs):return mt.request_json('http://fixture.invalid/chat',{'model':'fixture'},{},**kwargs)
 def test_disconnect_recovers_without_executing_any_tools(self):
  retry=MagicMock()
  with patch.object(mt.urllib.request,'urlopen',side_effect=[http.client.RemoteDisconnected('gone'),Response(b'{"answer":15}')]) as open_,patch.object(mt.time,'sleep'):
   self.assertEqual(self.request(on_retry=retry),{'answer':15});self.assertEqual(open_.call_count,2);retry.assert_called_once()
 def test_persistent_disconnect_has_exactly_three_attempts(self):
  with patch.object(mt.urllib.request,'urlopen',side_effect=http.client.RemoteDisconnected('gone')) as open_,patch.object(mt.time,'sleep'):
   with self.assertRaises(mt.TransportError) as error:self.request()
   self.assertEqual(open_.call_count,3);self.assertEqual(error.exception.attempts,3)
 def test_missing_model_is_not_retried_or_switched_to_another_provider(self):
  error=urllib.error.HTTPError('http://fixture',404,'Missing',{},io.BytesIO(b'model not found'))
  with patch.object(mt.urllib.request,'urlopen',side_effect=error) as open_:
   with self.assertRaises(mt.TransportError) as raised:self.request()
  self.assertEqual(open_.call_count,1);self.assertEqual(raised.exception.kind,'missing_model');self.assertIn('selected model',mt.user_error(raised.exception))
 def test_permission_errors_are_not_retried(self):
  with patch.object(mt.urllib.request,'urlopen',side_effect=urllib.error.HTTPError('http://fixture',403,'Denied',{},io.BytesIO(b'denied'))) as open_:
   with self.assertRaises(mt.TransportError):self.request()
  self.assertEqual(open_.call_count,1)
 def test_unavailable_service_can_recover_and_retry_after_is_capped(self):
  error=urllib.error.HTTPError('http://fixture',503,'Unavailable',{'Retry-After':'900'},io.BytesIO(b'unavailable'))
  with patch.object(mt.urllib.request,'urlopen',side_effect=[error,Response(b'{}')]),patch.object(mt.time,'sleep') as sleep:
   self.assertEqual(self.request(),{});self.assertLessEqual(sleep.call_args.args[0],3)
 def test_invalid_json_is_an_explicit_response_error(self):
  with patch.object(mt.urllib.request,'urlopen',return_value=Response(b'not json')):
   with self.assertRaises(mt.TransportError) as raised:self.request()
  self.assertEqual(raised.exception.kind,'response')
 def test_total_deadline_stops_retries(self):
  with patch.object(mt.time,'monotonic',side_effect=[0,0,121]),patch.object(mt.urllib.request,'urlopen',side_effect=ConnectionError('down')) as open_:
   with self.assertRaises(mt.TransportError):self.request(timeout=600)
  self.assertEqual(open_.call_count,1)
class AgentTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);(self.root/'logs').mkdir()
 def tearDown(self):self.tmp.cleanup()
 def run_agent(self,task,reply,parent=None,tag=None):
  class Brain:
   calls=[]
   def __init__(self,name,cfg):self.name=name;self.enabled=name=='local';self.model='fixture';self.model_hard=None
   def chat(self,messages,tools):
    self.calls.append((self.name,copy.deepcopy(messages),copy.deepcopy(tools)))
    if isinstance(reply,Exception):raise reply
    return {'role':'assistant','content':reply}
  log=MagicMock();log.stamp='20261212-120001';log.transcript_path='transcript-20261212-120001.json';argv=['agent.py','--brain','local',task]
  if parent:argv+=['--parent-run',parent]
  if tag:argv+=['--tag',tag]
  output=io.StringIO()
  with patch.object(agent,'ROOT',str(self.root)),patch.object(agent,'Brain',Brain),patch.object(agent,'load_memory',return_value=''),patch.object(agent,'load_config',return_value={'brains':{'local':{},'frontier':{}},'max_steps':3}),patch.object(agent,'Logger',return_value=log),patch.object(agent.changes,'begin'),patch.object(agent.approvals,'Gate'),patch.object(agent.os,'chdir'),patch.object(sys,'argv',argv),patch.object(sys.stdin,'isatty',return_value=False),patch.object(agent,'execute_tool',side_effect=AssertionError('No tools requested')),contextlib.redirect_stdout(output):code=agent.main()
  return code,Brain.calls,log,output.getvalue()
 def test_followup_receives_selected_chat_with_no_old_system_or_tool_calls(self):
  (self.root/'logs/transcript-20261212-120000.json').write_text(json.dumps([{'role':'system','content':'not current instructions'},{'role':'user','content':'Parcel lime-7429'},{'role':'assistant','content':'Noted.'}]))
  code,calls,log,out=self.run_agent('What was the parcel number?','7429','20261212-120000');self.assertEqual(code,0);self.assertEqual([m['content'] for m in calls[0][1][1:]],['Parcel lime-7429','Noted.','What was the parcel number?']);self.assertEqual(calls[0][2],[])
 def test_new_chat_does_not_receive_other_chat_content(self):
  (self.root/'logs/transcript-20261212-120000.json').write_text('[{"role":"user","content":"secret parcel"}]');code,calls,_,_=self.run_agent('What is a parcel?','A package.');self.assertNotIn('secret parcel',str(calls))
 def test_model_error_is_a_visible_incomplete_answer_and_failure_exit(self):
  code,calls,log,out=self.run_agent('What is a parcel?',brains.BrainError('down'));self.assertEqual(code,1);self.assertIn('could not reconnect',out);self.assertIn('=== AGENT ===',out);self.assertEqual(log.save_transcript.call_args.args[0][-1]['role'],'assistant')
 def test_missing_model_error_is_actionable(self):
  code,_,_,out=self.run_agent('What is a parcel?',brains.BrainError('HTTP404','missing_model'));self.assertEqual(code,1);self.assertIn('selected model is unavailable',out)
class ServerTests(unittest.TestCase):
 def test_invalid_parent_never_launches_a_process(self):
  manager=server.RunManager()
  with patch.object(server.subprocess,'Popen') as launch:
   self.assertFalse(manager.start('Hello','local',None,'../auth')['ok']);launch.assert_not_called()
 def test_process_failure_without_report_has_an_honest_message(self):
  manager=server.RunManager();proc=MagicMock();proc.stdout=io.StringIO('broken\n');proc.returncode=1;manager.proc=proc;manager._pump(proc);self.assertTrue(manager.info['failed']);self.assertIn('could not complete',manager.report)
 def test_old_pump_cannot_overwrite_a_new_run(self):
  manager=server.RunManager();proc=MagicMock();proc.stdout=io.StringIO('=== AGENT ===\nstale');proc.returncode=0;manager.proc=object();manager.report='new';manager._pump(proc);self.assertEqual(manager.report,'new')
 def test_completed_run_records_its_actual_stamp(self):
  manager=server.RunManager();proc=MagicMock();proc.stdout=io.StringIO('END transcript=transcript-20261212-120000.json\n=== AGENT ===\nDone.');proc.returncode=0;manager.proc=proc;manager._pump(proc);self.assertEqual(manager.info['stamp'],'20261212-120000');self.assertEqual(manager.report,'Done.')
 def test_history_labels_the_current_followup(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'logs';p.mkdir();(p/'transcript-20261212-120000.json').write_text(json.dumps([{'role':'user','content':'First'},{'role':'assistant','content':'Reply'},{'role':'user','content':'Follow-up'},{'role':'assistant','content':'Latest'}]))
   with patch.object(server,'ROOT',tmp),patch.object(server,'_load_projects',return_value={'assign':{}}):history=server.history()
   self.assertEqual(history[0]['task'],'Follow-up');self.assertEqual(history[0]['report'],'Latest')
if __name__=='__main__':unittest.main(verbosity=2)
