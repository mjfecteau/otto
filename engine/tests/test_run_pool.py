import json,threading,time,tempfile,unittest
from pathlib import Path
from run_pool import RunPool
import chat_history,changes

class FakeProcess:
    def __init__(self,run_id):self.id=run_id;self.release=threading.Event();self.code=0;self.stdout=self.stream()
    def stream(self):
        yield 'START brain=local model=fixture\n'
        self.release.wait(5)
        yield '=== AGENT ===\n';yield 'result:'+self.id+'\n'
    def wait(self):return self.code
    def terminate(self):self.code=-15;self.release.set()
class PoolTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.processes={};self.commands={};self.lock=threading.Lock()
        def popen(cmd,**kwargs):
            rid=cmd[cmd.index('--run-id')+1];proc=FakeProcess(rid)
            with self.lock:self.processes[rid]=proc;self.commands[rid]=cmd
            return proc
        self.pool=RunPool(self.root,lambda ids:[{'id':i,'name':'fixture.txt'} for i in ids],lambda:True,popen=popen)
    def tearDown(self):
        for proc in list(self.processes.values()):proc.release.set()
        self.wait(lambda:not self.pool.running())
        self.tmp.cleanup()
    def wait(self,test):
        deadline=time.monotonic()+3
        while not test() and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(test())
    def start(self,task='Synthetic task',parent=None,brain='local'):
        r=self.pool.start(task,brain,None,parent_id=parent);self.assertTrue(r['ok'],r);return r['info']['id']
    def test_parallel_cap_queue_and_unique_ids(self):
        ids=[self.start('task '+str(i)) for i in range(5)]
        self.wait(lambda:len(self.processes)==3)
        self.assertEqual(len(set(ids)),5);self.assertTrue(all(changes.valid_stamp(i) for i in ids))
        self.assertEqual(sum(j['status']=='running' for j in self.pool.jobs.values()),3)
        self.processes[ids[0]].release.set();self.wait(lambda:len(self.processes)==4)
        self.assertEqual(sum(j['status']=='running' for j in self.pool.jobs.values()),3)
        for p in list(self.processes.values()):p.release.set()
        self.wait(lambda:len(self.processes)==5)
        self.processes[ids[-1]].release.set()
    def test_poll_and_stop_never_cross_into_another_run(self):
        a=self.start('first');b=self.start('second');self.wait(lambda:len(self.processes)==2)
        self.pool.stop(a);self.wait(lambda:not self.pool.running(a))
        self.assertTrue(self.pool.running(b));self.assertEqual(self.pool.poll(0,a)['status'],'stopped')
        self.assertNotIn('result:'+b,'\n'.join(self.pool.poll(0,a)['lines']))
    def test_selected_mac_model_uses_the_mac_endpoint_and_survives_followup(self):
        first=self.pool.start('Synthetic local task','local','llama3.1:8b',local_source='mac')['info']['id']
        self.wait(lambda:first in self.commands)
        command=self.commands[first];self.assertEqual(command[command.index('--local-source')+1],'mac')
        self.processes[first].release.set();self.wait(lambda:not self.pool.running(first))
        second=self.start('Continue this local task',parent=first,brain='auto')
        self.wait(lambda:second in self.commands)
        command=self.commands[second];self.assertEqual(command[command.index('--local-source')+1],'mac')

    def test_followup_waits_and_receives_private_context(self):
        parent=self.start('Explain Unreal');child=self.start('or Unity?',parent=parent,brain='auto')
        self.wait(lambda:parent in self.processes);self.assertNotIn(child,self.processes)
        self.processes[parent].release.set();self.wait(lambda:child in self.processes)
        cmd=self.commands[child];self.assertIn('--brain',cmd);self.assertEqual(cmd[cmd.index('--brain')+1],'local')
        context=Path(cmd[cmd.index('--context-file')+1]);content=json.loads(context.read_text())
        self.assertEqual(content[-1]['question'],'Explain Unreal');self.assertIn(parent,content[-1]['answer'])
        self.assertEqual(context.stat().st_mode&0o777,0o600)
        self.assertEqual(self.pool.jobs[child]['info']['origin_id'],parent)
    def test_cancelled_parent_does_not_start_its_followup(self):
        parent=self.start();child=self.start('dependent',parent=parent)
        self.wait(lambda:parent in self.processes);self.pool.stop(parent)
        self.wait(lambda:self.pool.jobs[child]['status']=='blocked');self.assertNotIn(child,self.processes)
    def test_new_followup_can_discuss_failed_parent_without_losing_context(self):
        parent=self.start('Build the weather demo')
        self.wait(lambda:parent in self.processes)
        self.processes[parent].code=1;self.processes[parent].release.set()
        self.wait(lambda:not self.pool.running(parent))
        child=self.start('Why could you not complete that task?',parent=parent)
        self.wait(lambda:child in self.processes)
        cmd=self.commands[child];rows=json.loads(Path(cmd[cmd.index('--context-file')+1]).read_text())
        self.assertEqual(rows[-1]['question'],'Build the weather demo')
        self.assertEqual(rows[-1]['status'],'failed')
        self.assertIn('result:'+parent,rows[-1]['answer'])
        self.assertEqual(self.pool.jobs[child]['info']['origin_id'],parent)

    def test_light_chat_is_available_even_when_three_tasks_are_busy(self):
        for i in range(3):self.start('busy '+str(i))
        self.wait(lambda:len(self.processes)==3)
        chat=self.start('hello');self.assertEqual(self.pool.poll(0,chat)['status'],'completed')
        self.assertEqual(len(self.processes),3);self.assertIn('Matthew',self.pool.poll(0,chat)['report'])
    def test_completed_chat_survives_manager_restart(self):
        parent=self.start('who are you?')
        restarted=RunPool(self.root,lambda ids:[],lambda:True,popen=self.pool.popen)
        result=restarted.start('Continue the conversation','auto',None,parent_id=parent)
        self.assertTrue(result['ok'],result)
        rid=result['info']['id'];self.wait(lambda:rid in self.processes);self.processes[rid].release.set()
        self.wait(lambda:not restarted.running())
    def test_history_is_not_cut_at_twenty_and_never_alters_transcripts(self):
        logs=self.root/'logs';logs.mkdir(exist_ok=True)
        for i in range(25):
            rid='20261206-1200'+str(i).zfill(2)
            (logs/('transcript-'+rid+'.json')).write_text(json.dumps([{'role':'user','content':'question '+str(i)},{'role':'assistant','content':'answer '+str(i)}]))
        before={p.name:p.read_bytes() for p in logs.iterdir()}
        rows=chat_history.history(self.root,lambda ids:[])
        self.assertEqual(len(rows),25);self.assertEqual({p.name:p.read_bytes() for p in logs.iterdir()},before)
    def test_linked_turns_render_as_one_persistent_conversation(self):
        first=self.start('hello');second=self.start('who are you?',parent=first)
        rows=chat_history.history(self.root,lambda ids:[])
        self.assertEqual(len(rows),1);self.assertEqual(len(rows[0]['messages']),4)
        self.assertEqual(rows[0]['last_run_id'],second)
    def test_invalid_parent_cannot_become_a_file_path(self):
        r=self.pool.start('test','local',None,parent_id='../../auth.json')
        self.assertFalse(r['ok']);self.assertFalse(self.processes)
    def test_cancelled_queued_tasks_and_blocked_followups_survive_reload(self):
        for i in range(3):self.start('busy '+str(i))
        self.wait(lambda:len(self.processes)==3)
        queued=self.start('queued fixture');dependent=self.start('dependent fixture',parent=queued)
        self.pool.stop(queued)
        rows=chat_history.history(self.root,lambda ids:[])
        combined=' '.join(m['content'] for r in rows for m in r['messages'])
        self.assertIn('Queued task cancelled',combined);self.assertIn('follow-up was not started',combined)
        self.assertEqual(chat_history.parent_record(self.root,queued)['status'],'stopped')
        self.assertEqual(chat_history.parent_record(self.root,dependent)['status'],'blocked')
    def test_interrupted_saved_run_cannot_be_misreported_completed(self):
        rid=self.start('slow fixture');self.wait(lambda:rid in self.processes)
        recovered=chat_history.parent_record(self.root,rid)
        self.assertEqual(recovered['status'],'failed');self.assertIn('No completion was verified',recovered['report'])
    def test_restart_keeps_more_than_one_prior_turn(self):
        first=self.start('hello');second=self.start('who are you?',parent=first)
        restarted=RunPool(self.root,lambda ids:[],lambda:True,popen=self.pool.popen)
        r=restarted.start('Continue these two turns','local',None,parent_id=second);rid=r['info']['id']
        self.wait(lambda:rid in self.processes)
        cmd=self.commands[rid];rows=json.loads(Path(cmd[cmd.index('--context-file')+1]).read_text())
        self.assertEqual([r['question'] for r in rows],['hello','who are you?'])
        self.processes[rid].release.set();self.wait(lambda:not restarted.running())

if __name__=='__main__':unittest.main(verbosity=2)
