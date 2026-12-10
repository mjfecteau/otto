import hashlib,os,stat,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import task_recovery as tr
from legacy_completion import CompletionChecks

class EditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]);self.path=Path(self.tmp.name)/'page.html';self.path.write_bytes(b'<body>\r\n</body>\r\n');self.old=self.path.read_bytes()
    def tearDown(self):self.tmp.cleanup()
    def read(self):tr.remember_read(str(self.path),self.path.read_bytes().decode())
    def test_read_before_edit_and_stale_reads_are_required(self):
        self.assertFalse(tr.edit_file(str(self.path),'</body>','new')['ok']);self.assertEqual(self.path.read_bytes(),self.old)
        self.read();self.path.write_bytes(b'changed');self.assertFalse(tr.edit_file(str(self.path),'changed','new')['ok']);self.assertEqual(self.path.read_bytes(),b'changed')
    def test_literal_edit_preserves_crlf_unicode_mode_and_verifies(self):
        self.path.chmod(0o640);self.read();r=tr.edit_file(str(self.path),'</body>','<section id="contact">Équipe</section>\r\n</body>')
        self.assertTrue(r['ok']);raw=self.path.read_bytes();self.assertIn(b'\r\n',raw);self.assertIn('Équipe',raw.decode());self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o640);self.assertEqual(r['sha256'],hashlib.sha256(raw).hexdigest())
    def test_missing_ambiguous_identical_and_wrong_counts_preserve_original(self):
        self.path.write_text('two two');self.read()
        for old,new,count in [('absent','x',1),('two','x',1),('two','two',2),('two','x',True)]:
            self.assertFalse(tr.edit_file(str(self.path),old,new,count)['ok']);self.assertEqual(self.path.read_text(),'two two')
        self.assertTrue(tr.edit_file(str(self.path),'two','three',2)['ok'])
    def test_truncated_read_is_not_a_receipt(self):
        tr.remember_read(str(self.path),'<body>',True);self.assertFalse(tr.edit_file(str(self.path),'</body>','x')['ok'])
    def test_failed_atomic_replace_preserves_original(self):
        self.read()
        with patch('file_io.os.replace',side_effect=OSError('synthetic replace failure')):self.assertFalse(tr.edit_file(str(self.path),'</body>','x')['ok'])
        self.assertEqual(self.path.read_bytes(),self.old)
    def test_existing_home_boundary_is_not_expanded(self):
        self.assertTrue(tr.edit_file('/etc/hosts','x','y').get('refused'))
    def test_edit_receipt_requires_actual_matching_readback(self):
        c=CompletionChecks('Repair file',True);self.read();r=tr.edit_file(str(self.path),'</body>','<section id="contact"></section></body>');c.observe('edit_file',{},r);self.assertTrue(c.outstanding())
        c.observe('read_file',{'path':str(self.path)},{'ok':True,'content':self.path.read_bytes().decode(),'truncated':False});self.assertFalse(c.outstanding())

class RecoveryTests(unittest.TestCase):
    def test_identical_failure_executes_at_most_twice(self):
        r=tr.RecoveryState();a={'command':'bad'}
        self.assertIsNone(r.before_call('run_shell',a));r.observe('run_shell',a,{'ok':False,'stderr':'syntax error'})
        self.assertIsNone(r.before_call('run_shell',a));r.observe('run_shell',a,{'ok':False,'stderr':'syntax error'})
        self.assertTrue(r.before_call('run_shell',a)['retry_blocked']);self.assertIsNone(r.before_call('run_shell',{'command':'fixed'}))
    def test_approval_or_refusal_cannot_be_retried(self):
        for key in ['refused','not_approved']:
            r=tr.RecoveryState();r.observe('write_file',{'path':'x'},{'ok':False,key:True});self.assertTrue(r.before_call('write_file',{'path':'x'})['not_approved'])
    def test_failure_advice_changes_strategy_without_bypassing_boundaries(self):
        r=tr.RecoveryState();m=r.observe('run_shell',{'command':'sed bad'},{'ok':False,'stderr':'syntax error'});self.assertIn('edit_file',m);self.assertIn('Never invent success',m);self.assertTrue(r.needs_followup('Done.'))
        r.observe('edit_file',{}, {'ok':True});self.assertFalse(r.needs_followup('Updated.'))
    def test_plan_only_answers_are_not_completed_actions(self):
        for text in ["I'll try a different approach.",'Let me proceed with that.',"Here's the plan: create the file."]:
            self.assertTrue(tr.plan_only(text));self.assertTrue(tr.RecoveryState().needs_followup(text))
        for text in ['I updated the file. Let me know if you need more.','Here is the answer: 4.']:
            self.assertFalse(tr.plan_only(text))
    def test_chat_drafts_are_not_converted_into_tool_actions(self):
        self.assertFalse(tr.RecoveryState(enabled=False).needs_followup('I will write on Tuesday.'))
    def test_verified_work_does_not_trigger_an_unrequested_next_action(self):
        r=tr.RecoveryState();r.observe('edit_file',{}, {'ok':True});self.assertFalse(r.needs_followup("I'll create another page later."))

if __name__=='__main__':unittest.main(verbosity=2)
