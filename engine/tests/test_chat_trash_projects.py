import json,tempfile,unittest,threading,time,hashlib
from pathlib import Path
from unittest.mock import patch
import server,chat_history,chat_trash
from run_pool import RunPool
from test_run_pool import FakeProcess
class ChatTrashTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.pool=RunPool(self.root,lambda ids:[],lambda:False)
 def tearDown(self):self.tmp.cleanup()
 def test_whole_linked_chat_is_reversible_without_changing_originals(self):
  a=self.pool.start('hello','local',None)['info']['id'];b=self.pool.start('thanks','local',None,parent_id=a)['info']['id'];other=self.pool.start('who are you?','local',None)['info']['id'];before={p.name:p.read_bytes() for p in (self.root/'logs').glob('transcript-*.json')}
  self.assertTrue(self.pool.delete_chat(b)['ok']);self.assertEqual([x['stamp'] for x in chat_history.history(self.root,lambda ids:[])],[other]);trash=chat_history.history(self.root,lambda ids:[],trash=True);self.assertEqual(len(trash),1);self.assertEqual(len(trash[0]['messages']),4)
  self.assertIsNone(chat_history.parent_record(self.root,b));self.assertFalse(self.pool.start('continue','local',None,parent_id=b)['ok']);self.assertEqual(self.pool.poll(0,b)['status'],'deleted');self.assertTrue(self.pool.restore_chat(a)['ok']);self.assertEqual(len(chat_history.history(self.root,lambda ids:[])),2);self.assertIsNotNone(chat_history.parent_record(self.root,b));self.assertEqual(before,{p.name:p.read_bytes() for p in (self.root/'logs').glob('transcript-*.json')})
 def test_running_chat_cannot_be_deleted(self):
  procs=[]
  def factory(cmd,**kw):p=FakeProcess(cmd[cmd.index('--run-id')+1]);procs.append(p);return p
  pool=RunPool(self.root,lambda ids:[],lambda:False,popen=factory);rid=pool.start('Run synthetic task.','local',None)['info']['id'];end=time.monotonic()+2
  while not procs and time.monotonic()<end:time.sleep(.01)
  self.assertFalse(pool.delete_chat(rid)['ok']);self.assertFalse(chat_trash.deleted(self.root,rid));pool.stop(rid)
  while pool.running() and time.monotonic()<end:time.sleep(.01)
 def test_trash_survives_manager_restart(self):
  rid=self.pool.start('hello','local',None)['info']['id'];self.pool.delete_chat(rid);new=RunPool(self.root,lambda ids:[],lambda:False);self.assertFalse(new.start('continue','local',None,parent_id=rid)['ok']);self.assertTrue(new.restore_chat(rid)['ok'])
 def test_invalid_id_and_corrupt_trash_fail_without_removing_originals(self):
  self.assertFalse(self.pool.delete_chat('../../auth.json')['ok']);rid=self.pool.start('hello','local',None)['info']['id'];(self.root/'chat-trash.json').write_text('broken')
  with self.assertRaises(ValueError):chat_history.history(self.root,lambda ids:[])
  self.assertTrue((self.root/'logs'/('transcript-'+rid+'.json')).exists())
class ProjectStoreTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.patch=patch.object(server,'PROJECTS_FILE',str(self.root/'projects.json'));self.patch.start()
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def test_descriptions_and_duplicate_validation(self):
  p=server.projects_create(' Website ','A better personal site.');self.assertTrue(p['ok']);self.assertEqual(p['project']['description'],'A better personal site.');self.assertFalse(server.projects_create('website')['ok']);self.assertFalse(server.projects_create('x'*61)['ok']);self.assertFalse(server.projects_create('Next','x'*501)['ok']);self.assertTrue(server.projects_rename(p['project']['id'],'Portfolio','New purpose')['ok']);self.assertEqual(server._load_projects()['projects'][0]['description'],'New purpose')
 def test_failed_atomic_save_preserves_existing_project_store(self):
  server.projects_create('Original');old=(self.root/'projects.json').read_bytes()
  with patch.object(server.os,'replace',side_effect=OSError('synthetic disk failure')):
   with self.assertRaises(OSError):server.projects_create('New')
  self.assertEqual((self.root/'projects.json').read_bytes(),old)
 def test_project_assignment_failure_never_starts_worker(self):
  called=[];pool=RunPool(self.root,lambda ids:[],lambda:False,popen=lambda *a,**k:called.append(True))
  def fail(info):raise OSError('synthetic failure')
  result=pool.start('Write a file.','local',None,on_created=fail);self.assertFalse(result['ok']);self.assertFalse(called);self.assertFalse(pool.running())
 def test_create_project_and_file_existing_chat_is_atomic(self):
  with patch.object(server,'ROOT',str(self.root)):
   pool=RunPool(self.root,lambda ids:[],lambda:False);rid=pool.start('hello','local','llama3.2:3b')['info']['id'];created=server.projects_create('From chat','Purpose',rid);self.assertTrue(created['ok']);self.assertEqual(server._load_projects()['assign'][rid],created['project']['id']);before=(self.root/'projects.json').read_bytes();self.assertFalse(server.projects_create('Invalid','','../../auth.json')['ok']);self.assertEqual((self.root/'projects.json').read_bytes(),before)
 def test_selected_model_survives_history_and_followup(self):
  pool=RunPool(self.root,lambda ids:[],lambda:False);rid=pool.start('hello','local','llama3.2:3b')['info']['id'];row=chat_history.history(self.root,lambda ids:[])[0];self.assertEqual(row['requested_model'],'llama3.2:3b');new=RunPool(self.root,lambda ids:[],lambda:False);result=new.start('thanks','auto',None,parent_id=rid);self.assertEqual(result['info']['model'],'llama3.2:3b');self.assertEqual(result['info']['brain'],'local')
