import hashlib,importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('update_engine',Path(__file__).with_name('update_engine.py'));u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u)
class UpdateTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.payload=self.root/'payload';self.dest=self.root/'Otto';self.payload.mkdir();self.dest.mkdir();self.manifest={}
  for name in u.FILES:
   (self.payload/name).write_text('new '+name);(self.dest/name).write_text('old '+name)
   self.manifest[name]={'sha256':u.digest(self.payload/name),'accepted':[u.digest(self.dest/name)]}
  (self.dest/'auth.json').write_text('private-account');(self.dest/'config.json').write_text('private-settings');(self.dest/'chats').mkdir();(self.dest/'chats/history.json').write_text('preserved history');self.save()
 def tearDown(self):self.tmp.cleanup()
 def save(self):(self.payload/'update-manifest.json').write_text(json.dumps(self.manifest))
 def test_update_preserves_private_files_and_is_idempotent(self):
  r=u.update(self.payload,self.dest);self.assertEqual(set(r['changed']),u.FILES);self.assertTrue(r['restart_required'])
  self.assertEqual((self.dest/'auth.json').read_text(),'private-account');self.assertEqual((self.dest/'config.json').read_text(),'private-settings');self.assertEqual((self.dest/'chats/history.json').read_text(),'preserved history')
  for name in u.FILES:self.assertEqual((Path(r['backup'])/name).read_text(),'old '+name)
  self.assertEqual(u.update(self.payload,self.dest)['changed'],[]);self.assertFalse(u.update(self.payload,self.dest)['restart_required'])
 def test_modified_source_refuses_entire_update(self):
  (self.dest/'agent.py').write_text('custom source')
  with self.assertRaises(ValueError):u.update(self.payload,self.dest)
  self.assertEqual((self.dest/'tools.py').read_text(),'old tools.py')
 def test_corrupt_payload_and_unexpected_path_refuse_without_writes(self):
  (self.payload/'agent.py').write_text('corrupt')
  with self.assertRaises(ValueError):u.update(self.payload,self.dest)
  self.assertEqual((self.dest/'tools.py').read_text(),'old tools.py')
  self.manifest['../config.json']=self.manifest.pop('agent.py');self.save()
  with self.assertRaises(ValueError):u.update(self.payload,self.dest)
 def test_replace_failure_rolls_back_prior_code(self):
  original=u.os.replace;calls=0
  def replace(a,b):
   nonlocal calls
   calls+=1
   if calls==2:raise OSError('synthetic disk failure')
   return original(a,b)
  with patch.object(u.os,'replace',side_effect=replace):
   with self.assertRaises(OSError):u.update(self.payload,self.dest)
  for name in u.FILES:self.assertEqual((self.dest/name).read_text(),'old '+name)
  self.assertEqual(list(self.dest.glob('.otto-*')),[])
 def test_staging_failure_preserves_code_and_cleans_temporary_files(self):
  with patch.object(u.os,'fsync',side_effect=OSError('synthetic disk full')):
   with self.assertRaises(OSError):u.update(self.payload,self.dest)
  for name in u.FILES:self.assertEqual((self.dest/name).read_text(),'old '+name)
  self.assertEqual(list(self.dest.glob('.otto-*')),[])
 def test_symlink_destination_is_preserved(self):
  (self.dest/'agent.py').unlink();(self.dest/'agent.py').symlink_to(self.dest/'auth.json')
  with self.assertRaises(ValueError):u.update(self.payload,self.dest)
  self.assertEqual((self.dest/'auth.json').read_text(),'private-account')
if __name__=='__main__':unittest.main(verbosity=2)
