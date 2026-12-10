import json,unittest
from unittest.mock import Mock
import agent,browser_tools
class PageReadingTests(unittest.TestCase):
 def test_page_reads_have_resumable_offsets_and_section_selection(self):
  session=browser_tools.BrowserSession();page=Mock();page.url='https://example.com';page.title.return_value='Fixture';text='x'*8500+'Pricing $12/month';page.inner_text.side_effect=lambda selector:text if selector=='body' else 'Pricing $12/month';session._page=page
  first=session.read();self.assertEqual(len(first['content']),4000);self.assertEqual(first['next_offset'],4000)
  second=session.read(start_offset=first['next_offset']);third=session.read(start_offset=second['next_offset']);self.assertIsNone(third['next_offset']);self.assertEqual(first['content']+second['content']+third['content'],text)
  self.assertEqual(session.read(selector='#pricing')['content'],'Pricing $12/month')
 def test_large_tool_output_keeps_usable_evidence_within_budget(self):
  text='Evidence Ω quote " \\ '*2000
  value=json.loads(agent._tool_blob({'ok':True,'content':text,'start_offset':100,'next_offset':100+len(text)}))
  self.assertTrue(value['ok']);self.assertTrue(value['truncated']);prefix=value['content'].split('\n... [truncated;',1)[0];self.assertTrue(text.startswith(prefix));self.assertGreater(len(prefix),2000);self.assertEqual(value['next_offset'],100+len(prefix));self.assertLessEqual(len(json.dumps(value,ensure_ascii=False)),9000)
 def test_frontier_context_keeps_bounded_web_evidence_and_original_coverage(self):
  result={'ok':True,'url':'https://example.com','selector':'body','start_offset':0,'next_offset':6000,'content':'Evidence '*650}
  messages=[{'role':'system','content':'fixture'},{'role':'user','content':'Audit the page'},{'role':'assistant','tool_calls':[{'id':'one','type':'function','function':{'name':'browser_read','arguments':'{}'}}]},{'role':'tool','tool_call_id':'one','content':json.dumps(result)}]+[{'role':'assistant','content':'fixture'} for _ in range(20)]
  kept=agent._compact_messages(messages,preserve_web=True);self.assertEqual(json.loads(kept[3]['content'])['content'],result['content'])
  compact=agent._compact_messages(messages);self.assertEqual(json.loads(compact[3]['content'])['next_offset'],6000);self.assertLess(len(compact[3]['content']),1200)
