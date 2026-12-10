import os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import runtime_paths
class RuntimePathsTests(unittest.TestCase):
 def test_frozen_workers_dispatch_inside_the_bundled_runtime(self):
  with patch.object(sys,'frozen',True,create=True):
   self.assertEqual(runtime_paths.worker_command('agent','--run-id','fixture'),[sys.executable,'agent','--run-id','fixture'])
   self.assertEqual(runtime_paths.document_command('pdf_writer',Path('/tmp/spec.json')),[sys.executable,'pdf_writer','/tmp/spec.json'])
   with self.assertRaises(ValueError):runtime_paths.worker_command('../outside')
 def test_private_profile_and_immutable_assets_are_separate(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'OTTO_DATA_DIR':d,'OTTO_ASSET_DIR':'/immutable/assets'}):
   self.assertEqual(runtime_paths.data_root(),Path(d).resolve());self.assertEqual(runtime_paths.asset_path('voice.js'),Path('/immutable/assets/voice.js'))
 def test_source_workers_remain_real_python_scripts(self):
  with patch.object(sys,'frozen',False,create=True):
   command=runtime_paths.worker_command('agent');self.assertEqual(command[0],sys.executable);self.assertEqual(Path(command[1]),runtime_paths.SOURCE_ROOT/'agent.py')
