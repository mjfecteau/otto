import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import rag,tools,agent
class RAGTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.docs=self.root/'documents';self.docs.mkdir();self.store=patch.object(rag,'STORE',self.root/'indexes');self.store.start();self.addCleanup(self.store.stop);self.addCleanup(self.tmp.cleanup)
 def build(self):
  (self.docs/'guide.md').write_text('The Counter Reset button sets the value to zero.\nThe developer credit is Developed by 914 Labs.\n')
  return rag.index({'source_path':str(self.docs)})['id']
 def test_retrieval_returns_exact_source_hash_and_line(self):
  uid=self.build();answer=rag.answer({'index_id':uid,'question':'What does Reset set the Counter value to?'})
  self.assertFalse(answer['abstained']);self.assertIn('zero',answer['answer']);self.assertEqual(answer['citations'][0]['line'],1);self.assertEqual(answer['citations'][0]['sha256'],rag._digest(self.docs/'guide.md'))
 def test_unanswerable_query_abstains_without_a_model(self):
  uid=self.build()
  with patch('brains.Brain',side_effect=AssertionError('No model is needed for an absent fact')):
   answer=rag.answer({'index_id':uid,'question':'Who is the chief executive of LunarBank?'})
  self.assertTrue(answer['abstained']);self.assertEqual(answer['citations'],[])
 def test_stale_source_never_becomes_a_current_citation(self):
  uid=self.build();(self.docs/'guide.md').write_text('Changed content')
  answer=rag.answer({'index_id':uid,'question':'Counter Reset value'})
  self.assertTrue(answer['abstained']);self.assertTrue(answer['stale_sources'])
 def test_sensitive_files_and_links_are_not_ingested(self):
  (self.docs/'notes.txt').write_text('Safe ordinary text.');(self.docs/'api.key').write_text('Private synthetic file.');(self.docs/'normal.txt').write_text('sk-syntheticCredentialValue0123456789');(self.docs/'link.txt').symlink_to(self.docs/'notes.txt')
  result=rag.index({'source_path':str(self.docs)});self.assertEqual(result['source_count'],1)
 def test_runtime_history_cannot_be_indexed(self):
  p=self.root/'logs';p.mkdir();(p/'chat.txt').write_text('Synthetic history')
  with self.assertRaises(ValueError):rag.index({'source_path':str(p)})
 def test_fabricated_quote_or_id_is_rejected(self):
  hit={'id':'one','text':'The counter resets to zero.','source':'guide.md','line':1,'sha256':'hash'}
  for evidence in [{'id':'missing','quote':'The counter resets to zero.'},{'id':'one','quote':'The counter resets to 999.'}]:
   with self.assertRaises(ValueError):rag.select_quotes({'evidence':[evidence]},[hit])
 def test_provider_answer_is_gated_and_private_hits_cannot_reach_frontier(self):
  uid=self.build();rag.register_tools(tools,brain_name='frontier')
  try:
   result=tools.call_tool('rag_search',{'index_id':uid,'question':'Counter Reset'});self.assertTrue(result['refused'])
   self.assertTrue(tools.needs_approval('rag_answer_frontier',{}))
  finally:tools.unregister_dynamic_tools(['rag_index','rag_search','rag_answer','rag_list','rag_answer_frontier'])
 def test_invalid_index_id_cannot_be_a_path(self):
  with self.assertRaises(ValueError):rag.search({'index_id':'../../auth.json','question':'test'})
