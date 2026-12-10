import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import agent
import attachments
import brains
import vision
from test_reliability import ScriptBrain,Log

class VisionPrivacyTests(unittest.TestCase):
    def test_wrong_frontmost_app_is_refused_without_capturing(self):
        with patch.object(Path,'is_file',return_value=True),patch.object(vision.subprocess,'check_output',return_value=json.dumps({'application':'Other app','window_id':123,'title':'Unrelated page'}).encode()),patch.object(vision.subprocess,'run') as capture:
            result=vision.screenshot_frontmost('Otto Staging')
        self.assertFalse(result['ok']);self.assertTrue(result['refused'])
        capture.assert_not_called()
    def test_credential_window_is_refused_without_capturing(self):
        with patch.object(Path,'is_file',return_value=True),patch.object(vision.subprocess,'check_output',return_value=json.dumps({'application':'TextEdit','window_id':123,'title':'.openai-key'}).encode()),patch.object(vision.subprocess,'run') as capture:
            result=vision.screenshot_frontmost('TextEdit')
        self.assertFalse(result['ok']);self.assertTrue(result['refused'])
        capture.assert_not_called()
    def test_public_provider_hosts_are_refused_for_local_vision(self):
        for url in ['https://api.openai.com/v1','https://api.anthropic.com','https://generativelanguage.googleapis.com','https://example.com']:
            self.assertFalse(vision.private_endpoint(url))
        for url in ['http://127.0.0.1:11437/v1','http://100.64.0.1:11434/v1']:
            self.assertTrue(vision.private_endpoint(url))
    def test_refusal_happens_before_reading_or_sending_image(self):
        with patch.object(vision,'_vision_request') as request,patch.object(vision,'prepare_image') as prepare:
            with self.assertRaises(ValueError):vision.describe_local('/nonexistent/photo.png','describe',{'base_url':'https://api.openai.com/v1'})
            request.assert_not_called();prepare.assert_not_called()
    def test_explicit_local_error_never_escalates_to_frontier(self):
        local=ScriptBrain([brains.BrainError('private vision unavailable')]);frontier=ScriptBrain(name='frontier')
        state=dict(brain=local,name='local',escalated=False,timeout_noted=False)
        with self.assertRaises(brains.BrainError):
            agent._call_brain(state,[{'role':'user','content':'Describe my photo.'}],[],False,1,dict(local=local,frontier=frontier),SimpleNamespace(brain='local',model=None,tag='routine'),Log())
        self.assertFalse(frontier.calls)
    def test_frontier_transport_rejects_local_only_context(self):
        brain=brains.Brain('frontier',dict(base_url='https://api.openai.com/v1',model='fixture'))
        with patch.object(brains,'_post_json_once') as post:
            with self.assertRaises(brains.BrainError):brain.chat([{'role':'user','content':'private','local_only':True}],[])
            post.assert_not_called()
    def test_local_vision_uses_bounded_context_and_releases_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            image=Path(tmp)/'fixture.png';image.write_bytes(b'fixture')
            with patch.object(vision,'prepare_image',return_value=image),patch.object(vision,'_vision_request',return_value={'message':{'content':'A fixture image.'}}) as request:
                result=vision.describe_local(image,'unique fixture question',{'base_url':'http://100.64.0.1:11434/v1','model':'qwen2.5vl:7b'})
            url,payload=request.call_args.args
            self.assertEqual(url,'http://100.64.0.1:11434/api/chat')
            self.assertEqual(payload['model'],'qwen2.5vl:7b')
            self.assertEqual(payload['options']['num_ctx'],4096)
            self.assertEqual(payload['keep_alive'],0)
            self.assertEqual(result,'A fixture image.')
    def test_heic_is_prepared_locally(self):
        self.assertTrue(vision.is_image('photo.HEIC'))
        with tempfile.TemporaryDirectory() as tmp:
            image=Path(tmp)/'photo.heic';image.write_bytes(b'fixture')
            def conversion(argv,**kwargs):
                Path(argv[-1]).write_bytes(b'\x89PNG\r\n\x1a\n')
                return SimpleNamespace(returncode=0)
            with patch.object(vision.sys,'platform','darwin'),patch.object(vision.subprocess,'run',side_effect=conversion) as run:
                out=vision.prepare_image(image)
            self.assertEqual(run.call_args.args[0][0],'/usr/bin/sips')
            self.assertTrue(out.is_file());self.assertEqual(out.stat().st_mode&0o777,0o600)
    def test_provider_error_cannot_echo_a_configured_secret(self):
        synthetic='sk-synthetic-fixture-not-a-real-key'
        brain=brains.Brain('frontier',dict(base_url='https://fixture.invalid',model='fixture',api_key=synthetic,max_retries=0))
        with patch.object(brains,'_post_json_once',return_value=(401,'Incorrect API key: '+synthetic)):
            with self.assertRaises(brains.BrainError) as error:brain.chat([],[])
        self.assertNotIn(synthetic,str(error.exception))
        self.assertIn('[redacted]',str(error.exception))

    def test_linux_image_conversion_uses_real_pillow_and_bounds_dimensions(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            image=Path(tmp)/'synthetic.jpg';Image.new('RGB',(2000,1000),(120,80,40)).save(image)
            with patch.object(vision.sys,'platform','linux'),patch.object(vision.subprocess,'run',side_effect=AssertionError('No macOS binaries on Linux')):
                out=vision.prepare_image(image)
            with Image.open(out) as converted:
                self.assertEqual(converted.format,'PNG');self.assertEqual(converted.size,(1568,784))
            self.assertEqual(out.stat().st_mode&0o777,0o600)

if __name__=='__main__':unittest.main()
