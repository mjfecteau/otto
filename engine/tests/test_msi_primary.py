import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
import brains
from run_pool import RunPool
REPLY=json.dumps({'choices':[{'message':{'role':'assistant','content':'ready'}}]})
class MSIPrimaryTests(unittest.TestCase):
    def config(self):return {'base_url':'http://100.64.0.1:11434/v1','model':'msi-model','location_label':'MSI bridge','api_key':'','connect_timeout_secs':2,'timeout_secs':120,'max_retries':0,'fallback':{'base_url':'http://127.0.0.1:11437/v1','model':'mac-model','location_label':'This Mac','max_retries':0,'api_key':'synthetic-key-must-not-travel'}}
    def test_msi_is_tried_before_the_mac(self):
        notes=[]
        with patch.object(brains,'_post_json_once',return_value=(200,REPLY)) as post:
            b=brains.Brain('local',self.config());b.route_logger=notes.append;self.assertEqual(b.chat([],[])['content'],'ready')
            self.assertIn('100.64.0.1',post.call_args.args[0]);self.assertEqual(post.call_count,1);self.assertEqual(b.last_location,'MSI bridge');self.assertTrue(any('LOCAL REQUEST: MSI bridge' in n for n in notes))
    def test_dead_msi_uses_mac_and_never_carries_a_key(self):
        notes=[]
        with patch.object(brains,'_post_json_once',side_effect=[OSError('unreachable'),(200,REPLY),(200,REPLY)]) as post:
            b=brains.Brain('local',self.config());b.route_logger=notes.append;b.chat([],[]);b.chat([],[])
            self.assertIn('127.0.0.1:11437',post.call_args.args[0]);self.assertEqual(post.call_args.args[2]['Authorization'],'Bearer none');self.assertEqual(b.last_route,'this_mac');self.assertEqual(b.last_location,'This Mac');self.assertEqual(post.call_count,3);self.assertTrue(any('LOCAL FALLBACK:' in n and 'This Mac' in n for n in notes))
    def test_auth_failure_does_not_silently_downgrade(self):
        with patch.object(brains,'_post_json_once',return_value=(401,'unauthorized')) as post:
            with self.assertRaises(brains.BrainError):brains.Brain('local',self.config()).chat([],[])
            self.assertEqual(post.call_count,1)
    def test_connect_limit_does_not_limit_generation_read_time(self):
        connection=MagicMock();connection.getresponse.return_value.status=200;connection.getresponse.return_value.read.return_value=b'{}'
        with patch.object(brains.http.client,'HTTPConnection',return_value=connection) as ctor:
            status,_=brains._post_json_once('http://127.0.0.1:11437/v1/chat/completions',b'{}',{},120,connect_timeout=2)
            self.assertEqual(status,200);self.assertEqual(ctor.call_args.kwargs['timeout'],2);connection.sock.settimeout.assert_called_once_with(120)
    def test_chat_and_action_have_separate_output_limits(self):
        cfg=self.config();cfg.update(max_tokens=4096,chat_max_tokens=512)
        with patch.object(brains,'_post_json_once',return_value=(200,REPLY)) as post:
            b=brains.Brain('local',cfg);b.chat([],[]);self.assertEqual(json.loads(post.call_args.args[1])['max_tokens'],512)
            b.chat([],[{'type':'function','function':{'name':'fixture'}}]);self.assertEqual(json.loads(post.call_args.args[1])['max_tokens'],4096)
    def test_route_card_follows_actual_fallback(self):
        class Process:
            stdout=iter(['LOCAL REQUEST: MSI bridge (configured primary).\n','LOCAL FALLBACK: preferred local endpoint unavailable; using This Mac (no frontier provider).\n','=== AGENT ===\n','ready\n'])
            def wait(self):return 0
        with tempfile.TemporaryDirectory() as d:
            pool=RunPool(Path(d),lambda ids:[],lambda:False,popen=lambda *a,**k:Process());r=pool.start('Run the synthetic fixture.','local',None);rid=r['info']['id'];until=time.monotonic()+2
            while pool.running(rid) and time.monotonic()<until:time.sleep(.01)
            self.assertEqual(pool.poll(0,rid)['brain_location'],'This Mac')

class CancelledAttachmentTests(unittest.TestCase):
    def test_cancellation_prevents_attachment_preparation_and_transmission(self):
        token=brains.CancelToken();token.cancel();b=brains.Brain('local',{'base_url':'http://127.0.0.1:11437/v1','model':'fixture','api_key':''})
        with patch.object(brains.attachment_store,'messages_for_brain',side_effect=AssertionError('No attachment may be loaded or sent')):
            with self.assertRaises(brains.BrainCancelled):b.chat([{'role':'user','content':'Stop','attachments':['a'*32]}],[],token)
