import unittest
from types import SimpleNamespace
import agent,conversation
from test_reliability import ScriptBrain,Gate,Log,message
class MemoryContextTests(unittest.TestCase):
 def test_light_chat_retains_memory_and_origin_context(self):
  def verify(messages,defs,cancel):
   context=messages[0]['content'];self.assertIn('Jordan',context);self.assertIn('previous-source',context);self.assertEqual(defs,[]);return message(text='Matthew owns it.')
  brain=ScriptBrain([verify]);messages=[{'role':'system','content':'Identity\n--- MEMORY ---\nProject Cedar is owned by Jordan, budget USD 1250.\n--- PREVIOUS CHAT CONTEXT ---\nprevious-source'},{'role':'user','content':'Who owns Project Cedar?'}]
  answer=agent.run_loop(messages,agent.RunState(),{'brain':brain,'name':'local','escalated':False,'timeout_noted':False},{'local':brain,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),3,False)
  self.assertIn('Jordan',answer);self.assertNotIn('Matthew owns',answer)
 def test_owner_evidence_matches_named_project_and_never_uses_assistant_claims(self):
  m=[{'role':'system','content':'Project Birch is owned by Matthew. Project Cedar is owned by Jordan.'},{'role':'assistant','content':'Project Cedar is owned by Otto.'}]
  self.assertEqual(conversation.ownership_fact('Who owns Project Cedar?',m)['owner'],'Jordan');self.assertIsNone(conversation.ownership_fact('Who owns Project Maple?',m));m.append({'role':'user','content':'Project Cedar is owned by Alex.'});self.assertIsNone(conversation.ownership_fact('Who owns Project Cedar?',m))
 def test_rewrite_cannot_change_recipient_request_to_sender_promise(self):
  brain=ScriptBrain([message(text='I will ensure the report is submitted by the end of this week.'),message(text='Could you please send the report by Friday?')]);messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Rewrite professionally: Please send the report by Friday.'}]
  answer=agent.run_loop(messages,agent.RunState(),{'brain':brain,'name':'local','escalated':False,'timeout_noted':False},{'local':brain,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),4,False);self.assertEqual(answer,'Could you please send the report by Friday?');self.assertEqual(len(brain.calls),2)
 def test_incorrect_rewrite_is_not_accepted_after_repair(self):
  brain=ScriptBrain([message(text='I will send the report next week.')]*3);messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Rewrite professionally: Please send the report by Friday.'}]
  answer=agent.run_loop(messages,agent.RunState(),{'brain':brain,'name':'local','escalated':False,'timeout_noted':False},{'local':brain,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),4,False);self.assertIn('not accepted',answer)
 def test_polite_first_person_request_remains_valid(self):
  brain=ScriptBrain([message(text='I would appreciate it if you could send the report by Friday.')]);messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Rewrite professionally: Please send the report by Friday.'}]
  answer=agent.run_loop(messages,agent.RunState(),{'brain':brain,'name':'local','escalated':False,'timeout_noted':False},{'local':brain,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),4,False);self.assertIn('I would appreciate',answer);self.assertEqual(len(brain.calls),1)
