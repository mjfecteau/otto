import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import artifacts,agent,tools,file_tasks
from test_reliability import ScriptBrain,Gate,Log,message,call,call
class PDFDeliveryTests(unittest.TestCase):
 def test_real_pdf_creation_opens_renders_and_returns_immutable_link(self):
  with tempfile.TemporaryDirectory() as d,patch.object(artifacts,'ROOT',Path(d)):
   result=artifacts.create_pdf({'title':'Synthetic PDF delivery test','sections':[{'heading':'Project Cedar','body':'Budget: USD 1250. Owner: Jordan.\n\nThe venue is undecided.'}]});self.assertTrue(result['ok'],result);self.assertTrue(result['checks']['rendered_all_pages']);path,receipt=artifacts.resolve_artifact(result['id']);self.assertTrue(path.read_bytes().startswith(b'%PDF-'));self.assertEqual(receipt['name'],'document.pdf');path.write_bytes(b'changed')
   with self.assertRaises(ValueError):artifacts.resolve_artifact(result['id'])
 def test_claim_without_file_cannot_finish_pdf_request(self):
  b=ScriptBrain([message(text='Done, I saved your PDF.') for _ in range(4)]);m=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Create a PDF from these notes.'}]
  a=agent.run_loop(m,agent.RunState(),{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False);self.assertIn('not produced a verified PDF',a)
 def test_pdf_tool_is_scoped_to_attached_source_ids(self):
  file_tasks.register();state=agent.RunState();state.allowed_attachment_ids={'a'*32}
  with patch.object(tools,'call_tool',side_effect=AssertionError('Unattached source may not be used')):
   result=agent.execute_tool('create_pdf',{'title':'Report','sections':[],'source_attachment_id':'b'*32},Gate(),state)
  self.assertTrue(result['refused'])
 def test_wrong_artifact_format_cannot_satisfy_pdf_request(self):
  b=ScriptBrain([message(text='Here is your PDF.') for _ in range(4)]);state=agent.RunState();state.verified_artifacts=[{'name':'presentation.pptx','download_url':'/api/artifacts/'+'a'*32}];messages=[{'role':'system','content':'Synthetic.'},{'role':'user','content':'Create a PDF.'}]
  answer=agent.run_loop(messages,state,{'brain':b,'name':'local','escalated':False,'timeout_noted':False},{'local':b,'frontier':ScriptBrain(enabled=False)},SimpleNamespace(brain='local'),Gate(),Log(),5,False);self.assertIn('not produced a verified PDF',answer)
 def test_source_pdf_is_not_mistaken_for_pdf_output(self):
  import file_delivery
  self.assertEqual(file_delivery.requested_kind('Create a PowerPoint from this PDF.'),'presentation.pptx');self.assertEqual(file_delivery.requested_kind('Convert this PDF into a PowerPoint.'),'presentation.pptx');self.assertEqual(file_delivery.requested_kind('Export this PowerPoint to PDF.'),'document.pdf')
 def test_extra_save_must_be_explicit_and_positive(self):
  import file_delivery
  self.assertFalse(file_delivery.extra_save_requested('Create a PDF. Do not save it to my Desktop.'));self.assertFalse(file_delivery.extra_save_requested('Create a PDF and offer a download link.'));self.assertTrue(file_delivery.extra_save_requested('Create a PDF and save it to my Desktop.'))
 def test_unrequested_extra_write_is_refused_without_touching_files(self):
  state=agent.RunState();state.original_request='Create a PDF; do not save a copy to my Desktop.'
  with patch.object(tools,'call_tool',side_effect=AssertionError('Extra write must not execute')):
   result=agent.execute_tool('write_file',{'path':str(Path.home()/'Desktop/UNREQUESTED.pdf'),'content':'bad'},Gate(),state)
  self.assertIn('ARTIFACT_DELIVERY',result['error'])
 def test_download_offer_does_not_authorize_a_visible_launch(self):
  import conversation
  self.assertFalse(conversation.visible_launch_requested('Create a PDF and offer a download link. Do not open it.'));self.assertFalse(conversation.visible_launch_requested('Rewrite: Please open the file.'));self.assertFalse(conversation.visible_launch_requested('How do I open Chrome?'));self.assertTrue(conversation.visible_launch_requested('Create a PDF and open it for me.'))
 def test_json_encoded_array_uses_only_schema_directed_json_decoding(self):
  file_tasks.register();log=Log();raw=message(call('create_pdf',{'title':'Cedar','sections':json.dumps([{'heading':'Facts','body':'Jordan owns Cedar.'}])}));calls=agent._parse_tool_calls(raw,1,log);self.assertIsInstance(calls[0][2]['sections'],list);self.assertIsNone(agent._validate_tool_args('create_pdf',calls[0][2]));self.assertIn('normal validation and approval',log.lines[0]);self.assertEqual(json.loads(raw['tool_calls'][0]['function']['arguments'])['sections'][0]['heading'],'Facts')
 def test_invalid_structured_argument_and_approval_flag_are_never_coerced(self):
  file_tasks.register();raw=message(call('create_pdf',{'title':'Cedar','sections':'not JSON','approved':'true'}));calls=agent._parse_tool_calls(raw,1);self.assertEqual(calls[0][2]['sections'],'not JSON');self.assertEqual(calls[0][2]['approved'],'true');self.assertIn('must be array',agent._validate_tool_args('create_pdf',calls[0][2]))
