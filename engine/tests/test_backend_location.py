import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import brains
import conversation
from run_pool import RunPool

class BackendLocationTests(unittest.TestCase):
    def test_loopback_proxy_does_not_claim_on_device(self):
        for host in ('127.0.0.1', 'localhost', '[::1]', '100.64.0.1'):
            status=brains.backend_status({'brains':{'local':{'base_url':'http://'+host+':11434/v1'}}})
            self.assertIn('unverified', status['inference_location'])
            self.assertIn('rented host', status['data_boundary'])
            self.assertNotIn(host, json.dumps(status))
    def test_explicit_rented_host_is_reported_without_endpoint_credentials(self):
        status=brains.backend_status({'brains':{'local':{'base_url':'http://secret:password@localhost:11434/v1?key=hidden','location_label':'Rented GB10 via MSI tunnel','data_boundary':'Audio and prompts leave the workstation.'}}})
        self.assertEqual(status['inference_location'],'Rented GB10 via MSI tunnel')
        self.assertNotIn('password',json.dumps(status))
        self.assertNotIn('hidden',json.dumps(status))
    def test_work_host_is_separate_from_inference_host(self):
        with patch('platform.system',return_value='Linux'):
            status=brains.backend_status({'brains':{'local':{'location_label':'Rented GB10'}}})
            self.assertEqual(status['work_location'],'This Linux machine')
            self.assertEqual(status['inference_location'],'Rented GB10')
    def test_builtin_greeting_does_not_claim_model_inference(self):
        with tempfile.TemporaryDirectory() as d:
            pool=RunPool(Path(d),lambda ids:[],lambda:False)
            result=pool.start('hello','local',None)
            self.assertEqual(pool.poll(0,result['info']['id'])['brain_location'],'Built-in reply (no model)')
    def test_photo_answer_does_not_promise_private_on_device_processing(self):
        answer=conversation.answer('Where do photos go when I select Local?',Path('.'))
        self.assertIn('rented host',answer)
        self.assertIn('Settings',answer)
