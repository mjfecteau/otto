import contextlib,io,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import agent,connections,router
class ConnectionRecoveryTests(unittest.TestCase):
 def test_no_local_service_stops_before_models_or_tools(self):
  cfg={'brains':{'local':{'base_url':'http://127.0.0.1:1','model':'unavailable'},'frontier':{'base_url':'http://invalid','model':'fixture'}},'routing':{'router':False},'max_steps':2}
  previous=os.getcwd()
  try:
   with tempfile.TemporaryDirectory() as root,patch.object(agent,'ROOT',root),patch.object(agent,'load_config',return_value=cfg),patch.object(agent,'Brain',side_effect=AssertionError('Unavailable Local must stop before any model')),patch('connections.local_paths',return_value={'primary':False,'fallback':False}),patch('sys.argv',['agent.py','--brain','local','What is 2 + 2?']),contextlib.redirect_stdout(io.StringIO()) as out:
    self.assertEqual(agent.main(),2);self.assertIn('saved your task',out.getvalue());self.assertIn('not sent this task',out.getvalue())
    files=list((Path(root)/'logs').glob('transcript-*.json'));self.assertEqual(len(files),1);self.assertIn('What is 2 + 2',files[0].read_text())
  finally:os.chdir(previous)
 def test_closed_endpoint_returns_false(self):
  self.assertFalse(connections.reachable({'base_url':'http://127.0.0.1:1/v1'},timeout=.05))
 def test_cold_primary_selects_available_warm_fallback(self):
  import io
  with patch.object(connections,'reachable',return_value=True),patch.object(connections.urllib.request,'urlopen',return_value=io.BytesIO(b'{"models":[]}')):
   paths=connections.local_paths({'base_url':'http://example.invalid/v1','model':'cold','fallback':{'base_url':'http://127.0.0.1:11437/v1'}})
  self.assertTrue(paths['prefer_warm_fallback'])
 def test_explicit_audit_keeps_report_files_without_semantic_model(self):
  task='Audit https://example.com and save the report as audit.md.'
  with patch.object(router,'embed_classify',side_effect=AssertionError('Public audit must not warm an unrelated model')),patch.object(router,'llm_classify',side_effect=AssertionError('No classifier needed')):
   self.assertEqual(router.classify(task,{'routing':{'router':True,'explicit_first':True}})[:2],('browser-task','explicit-public-web'))
  chosen=router.explicit_task_tools(task,{'browser_open','browser_read','write_file','read_file','delete_file','stocks__get_quote'})
  self.assertIn('write_file',chosen);self.assertNotIn('delete_file',chosen);self.assertNotIn('stocks__get_quote',chosen)
 def test_explicit_public_route_never_overrides_private_keywords(self):
  self.assertEqual(router.classify('Audit https://example.com using private medical records',{'routing':{'router':True,'explicit_first':True}})[0],'private')
