import json
import unittest
from unittest.mock import patch
import brains

REPLY=json.dumps({'choices':[{'message':{'role':'assistant','content':'ready'}}]})
class StandaloneBrainTests(unittest.TestCase):
    def config(self):
        return dict(base_url='http://127.0.0.1:11437/v1',model='llama3.1:8b',location_label='This Mac',max_retries=0,
                    fallback=dict(base_url='http://100.64.0.1:11434/v1',model='msi-model',location_label='MSI bridge',max_retries=0))
    def test_mac_is_always_tried_first(self):
        with patch.object(brains,'_post_json_once',return_value=(200,REPLY)) as post:
            brain=brains.Brain('local',self.config())
            self.assertEqual(brain.chat([],[])['content'],'ready')
            self.assertEqual(post.call_count,1)
            self.assertTrue(post.call_args.args[0].startswith('http://127.0.0.1:11437/'))
            self.assertEqual(brain.last_route,'primary')
    def test_dead_mac_falls_back_only_to_msi_and_notes_switch(self):
        notes=[]
        with patch.object(brains,'_post_json_once',side_effect=[OSError('unreachable'),(200,REPLY),(200,REPLY)]) as post:
            brain=brains.Brain('local',self.config());brain.route_logger=notes.append
            self.assertEqual(brain.chat([],[])['content'],'ready')
            self.assertEqual(brain.last_route,'msi_bridge')
            self.assertTrue(any('LOCAL FALLBACK:' in note and 'MSI bridge' in note for note in notes))
            self.assertTrue(post.call_args.args[0].startswith('http://100.64.0.1:11434/'))
            brain.chat([],[])
            self.assertEqual(post.call_count,3)
    def test_cancel_does_not_start_a_fallback(self):
        token=brains.CancelToken();token.cancel()
        with patch.object(brains,'_post_json_once') as post:
            with self.assertRaises(brains.BrainCancelled):brains.Brain('local',self.config()).chat([],[],token)
            post.assert_not_called()
    def test_auth_failure_is_not_hidden_by_bridge_fallback(self):
        with patch.object(brains,'_post_json_once',return_value=(401,'unauthorized')) as post:
            with self.assertRaises(brains.BrainError):brains.Brain('local',self.config()).chat([],[])
            self.assertEqual(post.call_count,1)
    def test_no_provider_key_is_carried_to_the_msi_bridge(self):
        cfg=self.config();cfg['fallback']['api_key']='synthetic-test-only'
        with patch.object(brains,'_post_json_once',side_effect=[OSError('dead'),(200,REPLY)]) as post:
            brains.Brain('local',cfg).chat([],[])
            self.assertEqual(post.call_args.args[2]['Authorization'],'Bearer none')

if __name__=='__main__':unittest.main()
