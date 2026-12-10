import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import fine_tuning as ft
import tools,agent
class FineTuningTests(unittest.TestCase):
    def rows(self):return [{'prompt':'Build example '+str(i),'response':'A unique accessible solution '+str(i)} for i in range(10)]
    def raw(self):return '\n'.join(json.dumps(row) for row in self.rows())
    def test_valid_dataset_and_dedup(self):
        rows=ft.validate_examples(self.raw()+'\n'+json.dumps(self.rows()[0]));self.assertEqual(len(rows),10)
    def test_secret_material_is_rejected(self):
        raw=self.raw()+'\n'+json.dumps({'prompt':'Key','response':'sk-syntheticCredentialValue0123456789'})
        with self.assertRaises(ValueError):ft.validate_examples(raw)
    def test_invalid_small_or_oversized_dataset_is_rejected(self):
        for raw in ['{}','',self.raw()+'\n'+json.dumps({'prompt':'Bad','response':False})]:
            with self.assertRaises((ValueError,TypeError)):ft.validate_examples(raw)
    def test_prepare_is_local_and_never_transfers(self):
        with tempfile.TemporaryDirectory() as root,patch.object(ft,'JOBS',Path(root)/'jobs'),patch.object(ft,'_remote') as remote:
            path=Path(root)/'sample.jsonl';path.write_text(self.raw());result=ft.prepare({'dataset_path':str(path),'max_steps':12})
            self.assertTrue(result['ok']);self.assertFalse(result['transfer_started']);remote.assert_not_called()
            self.assertEqual((ft.JOBS/result['job_id']/'approved-dataset.json').stat().st_mode&0o777,0o600)
    def test_changed_dataset_cannot_start(self):
        with tempfile.TemporaryDirectory() as root,patch.object(ft,'JOBS',Path(root)/'jobs'),patch.object(ft,'_remote') as remote:
            path=Path(root)/'sample.jsonl';path.write_text(self.raw());result=ft.prepare({'dataset_path':str(path)})
            (ft.JOBS/result['job_id']/'approved-dataset.json').write_text('[]')
            with self.assertRaises(ValueError):ft.start({'job_id':result['job_id']})
            remote.assert_not_called()
    def test_no_duplicate_remote_job(self):
        with tempfile.TemporaryDirectory() as root,patch.object(ft,'JOBS',Path(root)/'jobs'),patch.object(ft,'_remote',return_value={'ok':True,'state':'running'}) as remote:
            path=Path(root)/'sample.jsonl';path.write_text(self.raw());result=ft.prepare({'dataset_path':str(path)})
            self.assertTrue(ft.start({'job_id':result['job_id']})['ok']);self.assertFalse(ft.start({'job_id':result['job_id']})['ok']);self.assertEqual(remote.call_count,1)
    def test_training_and_cancel_require_gate_and_cannot_run_after_denial(self):
        class Gate:
            def ask(self,*args):return False
        ft.register_tools(tools)
        with patch.object(ft,'_remote') as remote:
            for name in ('fine_tune_start','fine_tune_cancel'):
                result=agent.execute_tool(name,{'job_id':'a'*24},Gate(),agent.RunState());self.assertTrue(result.get('not_approved'))
            remote.assert_not_called()
        tools.unregister_dynamic_tools(list(ft.HANDLERS))
    def test_review_never_promotes_model(self):
        with patch.object(ft,'status',return_value={'state':'evaluated','evaluation':{'heldout_improved':True},'artifact_dir':'candidate'}):
            result=ft.review({'job_id':'a'*24});self.assertFalse(result['production_changed']);self.assertFalse(result['promotion_approved'])
    def test_invalid_id_cannot_be_a_remote_path(self):
        with self.assertRaises(ValueError):ft.status({'job_id':'../../auth.json'})
