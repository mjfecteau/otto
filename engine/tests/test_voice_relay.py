"""Synthetic provider and real authenticated HTTP checks; no paid API calls."""
from http.client import HTTPConnection
import base64, json, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import server, voice_relay

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); (self.root/'config.example.json').write_text(json.dumps({'voice':{'enabled':True}}))
        self.body={'consent':True,'audio':base64.b64encode(b'\0\0'*2400).decode()}
    def test_roundtrip_closes_transport_and_keeps_key_server_side(self):
        class Session:
            def __init__(s,key,**kwargs): self.assertEqual(key,'synthetic-provider-key');s.closed=False;self.session=s
            def start(s): pass
            def configure(s): pass
            def push_audio(s,data): self.assertEqual(data,b'\0\0'*2400)
            def commit_audio(s): pass
            def create_response(s): pass
            def collect_response(s,**kwargs): return {'done':True,'audio':b'\1\0'*100,'transcript':'Synthetic reply'}
            def stop(s): s.closed=True
        with patch('voice_live.resolve_api_key',return_value='synthetic-provider-key'):
            result=voice_relay.turn(self.root,self.body,Session)
        self.assertTrue(result['ok']);self.assertTrue(self.session.closed)
        self.assertEqual(result['transcript'],'Synthetic reply');self.assertNotIn('synthetic-provider-key',json.dumps(result))
        self.assertEqual(base64.b64decode(result['audio']),b'\1\0'*100)
    def test_invalid_audio_or_missing_consent_cannot_contact_provider(self):
        with patch('voice_live.resolve_api_key',side_effect=AssertionError('No key or provider needed')):
            for body in ({}, {'consent':False,'audio':self.body['audio']},{'consent':True,'audio':'???'}, {'consent':True,'audio':base64.b64encode(b'x'*720002).decode()}):
                self.assertFalse(voice_relay.turn(self.root,body)['ok'])
    def test_disabled_voice_cannot_contact_provider(self):
        (self.root/'config.example.json').write_text('{"voice":{"enabled":false}}')
        with patch('voice_live.resolve_api_key',side_effect=AssertionError('Voice disabled')):
            self.assertFalse(voice_relay.turn(self.root,self.body)['ok'])
    def test_provider_errors_are_redacted_and_slot_released(self):
        def fail(*a,**k): raise RuntimeError('Bearer secret-account-token')
        with patch('voice_live.resolve_api_key',return_value='synthetic-key'):
            for _ in range(2):
                result=voice_relay.turn(self.root,self.body,fail)
                self.assertNotIn('secret-account-token',json.dumps(result));self.assertIn('provider unavailable',result['error'])
    def test_concurrent_turn_is_rejected(self):
        voice_relay._SLOT.acquire()
        try:
            with patch('voice_live.resolve_api_key',return_value='synthetic-key'):
                self.assertIn('Another voice turn',voice_relay.turn(self.root,self.body)['error'])
        finally:voice_relay._SLOT.release()
    def test_authenticated_same_origin_and_bounded_http(self):
        with patch.object(server,'password_is_set',return_value=True),patch.object(server,'_session_valid',side_effect=lambda t:t=='fixture'),patch.object(server.voice_relay,'turn',return_value={'ok':True,'audio':'','transcript':'Fixture'}) as turn:
            http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever);thread.start();origin='http://127.0.0.1:'+str(http.server_port)
            try:
                def request(cookie='pa_session=fixture',site=origin,raw=None):
                    headers={'Content-Type':'application/json','Origin':site,'Cookie':cookie}
                    return urllib.request.urlopen(urllib.request.Request(origin+'/api/voice/turn',data=raw or json.dumps(self.body).encode(),headers=headers))
                for cookie,site,code in [('',origin,401),('pa_session=fixture','https://other.invalid',403),('pa_session=fixture','',403)]:
                    with self.assertRaises(urllib.error.HTTPError) as error:request(cookie,site)
                    self.assertEqual(error.exception.code,code)
                turn.assert_not_called()
                with request() as response:self.assertTrue(json.load(response)['ok'])
                self.assertEqual(turn.call_count,1)
                connection=HTTPConnection('127.0.0.1',http.server_port)
                try:
                    connection.putrequest('POST','/api/voice/turn');connection.putheader('Origin',origin);connection.putheader('Cookie','pa_session=fixture');connection.putheader('Content-Length',str(voice_relay.MAX_BODY+1));connection.endheaders()
                    response=connection.getresponse();self.assertEqual(response.status,413);response.read()
                finally:connection.close()
                self.assertEqual(turn.call_count,1)
            finally:http.shutdown();http.server_close();thread.join()
