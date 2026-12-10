import contextlib,io,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import agent,conversation,mcp_client,tools
from run_pool import RunPool
from test_capabilities import fake_spec
from test_reliability import ScriptBrain,message
class FastChatTests(unittest.TestCase):
 def test_exact_typo_greeting_never_starts_an_engine(self):
  with tempfile.TemporaryDirectory() as root:
   def forbidden(*args,**kwargs):raise AssertionError('Greeting started an engine')
   pool=RunPool(root,lambda ids:[],lambda:True,popen=forbidden)
   for brain in ['auto','local','frontier']:
    before=time.monotonic();result=pool.start('hi otoo',brain,None)
    self.assertEqual(result['status'],'completed');self.assertLess(time.monotonic()-before,.5)
 def test_greeting_shortcut_cannot_swallow_work(self):
  for task in ['hi otto, build a website','hi otoo and delete a file','hello otto. Read notes.txt.']:self.assertIsNone(conversation.answer(task,agent.ROOT))
 def test_general_chat_skips_optional_routing_but_private_and_tool_tasks_do_not(self):
  for task in ['What is 2 + 2?','Explain CSS variables simply.','Tell me a joke']:self.assertTrue(conversation.basic_chat(task),task)
  for task in ['What is my password? Do not use any tools.','Read notes.txt','What is the AAPL stock price?','Weather in Bangui','Can you build a website with a contact form?']:self.assertFalse(conversation.basic_chat(task),task)
 def test_capability_replies_are_narrow_and_training_requires_evidence(self):
  self.assertIn('what should it do',conversation.answer('can you create a website',agent.ROOT))
  self.assertIsNone(conversation.answer('Can you create a website? Put it in /tmp/demo.',agent.ROOT))
  with tempfile.TemporaryDirectory() as root:self.assertIn('data collection only',conversation.answer('Can you fine tune models?',root))
  self.assertIn('approval-gated',conversation.answer('Can you fine tune models?',agent.ROOT))
 def test_math_cli_does_not_classify_or_initialize_tools(self):
  cfg={'brains':{'local':{'base_url':'http://invalid','model':'fixture'},'frontier':{'base_url':'http://invalid','model':'fixture'}},'routing':{'default':'local','router':True},'mcp_servers':{},'max_steps':2}
  local=ScriptBrain([message(text='2 + 2 equals 4.')]);frontier=ScriptBrain([message(text='2 + 2 equals 4.')],name='frontier')
  with tempfile.TemporaryDirectory() as root,patch.object(agent,'ROOT',root),patch.object(agent,'load_config',return_value=cfg),patch.object(agent,'Brain',side_effect=lambda name,cfg:local if name=='local' else frontier),patch('router.classify',side_effect=AssertionError('Basic chat invoked classifier')),patch.object(tools,'init_capabilities',side_effect=AssertionError('Basic chat started tools')),patch('sys.argv',['agent.py','--brain','frontier','--model','fixture','What is 2 + 2?']),contextlib.redirect_stdout(io.StringIO()) as output:
   previous=os.getcwd()
   try:self.assertEqual(agent.main(),0);self.assertIn('2 + 2 equals 4',output.getvalue());self.assertEqual(frontier.calls[0][1],[])
   finally:os.chdir(previous)
class LazyMCPTests(unittest.TestCase):
 def test_cached_servers_start_only_when_their_own_tool_is_called(self):
  with tempfile.TemporaryDirectory() as root:
   cache=Path(root)/'cache.json';cfg={'one':fake_spec(require_approval=False),'two':fake_spec(require_approval=False)};first=mcp_client.MCPRegistry(cfg)
   try:first.start_cached(cache)
   finally:first.stop_all()
   second=mcp_client.MCPRegistry(cfg)
   with patch.object(second.servers['one'],'start',wraps=second.servers['one'].start) as start_one,patch.object(second.servers['two'],'start',side_effect=AssertionError('Unrelated server started')):
    status=second.start_cached(cache);self.assertTrue(all(v['lazy'] for v in status.values()));start_one.assert_not_called()
    try:self.assertTrue(second.dispatch('one__echo',{'text':'lazy worked'})['ok']);start_one.assert_called_once();self.assertIsNone(second.servers['two'].proc)
    finally:second.stop_all()
   self.assertNotIn('hunter2-do-not-print',cache.read_text());self.assertEqual(cache.stat().st_mode&0o777,0o600)
 def test_cached_metadata_keeps_current_approval_policy(self):
  with tempfile.TemporaryDirectory() as root:
   cache=Path(root)/'cache.json';first=mcp_client.MCPRegistry({'fake':fake_spec(require_approval=False)})
   try:first.start_cached(cache)
   finally:first.stop_all()
   second=mcp_client.MCPRegistry({'fake':fake_spec(require_approval=True,tool_require_approval={'echo':False})})
   try:
    with patch.object(second.servers['fake'],'start',side_effect=AssertionError('Unexpected handshake')):second.start_cached(cache)
    self.assertFalse(second.approval_map()['fake__echo']);self.assertTrue(second.approval_map()['fake__add'])
   finally:second.stop_all()
 def test_corrupt_cache_rediscovers(self):
  with tempfile.TemporaryDirectory() as root:
   cache=Path(root)/'cache.json';cache.write_text('{"version":1,"servers":[]}');registry=mcp_client.MCPRegistry({'fake':fake_spec()})
   try:self.assertTrue(registry.start_cached(cache)['fake']['ok'])
   finally:registry.stop_all()
