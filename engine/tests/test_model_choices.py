import unittest
import model_choices
class ModelChoiceTests(unittest.TestCase):
 def setUp(self):self.cfg={'brains':{'local':{'model':'mistral:test'}},'local_model_options':[{'model':'llama3.2:3b','label':'Llama 3.2 · 3B','description':'Optional lightweight model.'}]}
 def test_default_is_preserved_and_choices_are_public_only(self):
  choices=model_choices.local_choices(self.cfg);self.assertEqual([x['model'] for x in choices],['mistral:test','llama3.2:3b']);self.assertEqual(set(choices[1]),{'model','label','description'})
 def test_only_configured_local_override_is_accepted(self):
  self.assertTrue(model_choices.valid_override(self.cfg,'local','llama3.2:3b'));self.assertFalse(model_choices.valid_override(self.cfg,'frontier','llama3.2:3b'));self.assertFalse(model_choices.valid_override(self.cfg,'auto','llama3.2:3b'));self.assertFalse(model_choices.valid_override(self.cfg,'local','unknown:model'));self.assertTrue(model_choices.valid_override(self.cfg,'auto',None));self.assertFalse(model_choices.valid_override(self.cfg,'local',[]))
 def test_malformed_and_duplicate_models_are_omitted(self):
  self.cfg['local_model_options'] += [None,{'model':'bad\nmodel'},{'model':'llama3.2:3b'}];self.assertEqual(len(model_choices.local_choices(self.cfg)),2)
 def test_selected_experimental_model_can_recover_to_configured_private_default(self):
  import agent
  from types import SimpleNamespace
  from unittest.mock import patch
  from test_reliability import ScriptBrain,Log
  current=ScriptBrain();current.local_recovery={'base_url':'http://100.64.0.1:11434/v1','model':'mistral:test','api_key_env':'DO_NOT_FORWARD','api_key_file':'DO_NOT_FORWARD'};strong=ScriptBrain();state={'brain':current,'name':'local','escalated':False};log=Log()
  with patch.object(agent,'Brain',return_value=strong) as constructor:agent._escalate_tool_recovery(state,{'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),log,'create_pdf')
  self.assertIs(state['brain'],strong);self.assertEqual(state['name'],'local');self.assertNotIn('api_key_env',constructor.call_args.args[1]);self.assertEqual(constructor.call_args.args[1]['api_key'],'');self.assertIn('no frontier provider',log.lines[-1])
