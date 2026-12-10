"""Chromium's fake microphone exercises capture/send/discard without live audio."""
import json, threading, unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]
class VoiceUITests(unittest.TestCase):
    def test_microphone_is_explicit_and_discard_does_not_send(self):
        posts=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def reply(self,body,mime='application/json'):
                raw=body if isinstance(body,bytes) else json.dumps(body).encode();self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                if self.path=='/':return self.reply((ROOT/'index.html').read_bytes(),'text/html')
                if self.path=='/voice.js':return self.reply((ROOT/'voice.js').read_bytes(),'application/javascript')
                if self.path=='/api/voice/status':return self.reply({'enabled':True,'key_configured':True,'model':'synthetic-mock'})
                if self.path.startswith('/api/history'):return self.reply([])
                if self.path.startswith('/api/status'):return self.reply({'frontier_enabled':False,'running':False,'active_runs':[],'work_location':'Synthetic host','inference_location':'Rented synthetic host'})
                return self.reply({'projects':[],'assign':{},'models':[],'pending':[],'changes':[],'items':[],'briefing':{'count':0}})
            def do_POST(self):
                posts.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.reply({'ok':True,'audio':'','transcript':'Synthetic voice reply.'})
        http=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=http.serve_forever);thread.start()
        try:
            with sync_playwright() as play:
                browser=play.chromium.launch(headless=True,args=['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
                try:
                    context=browser.new_context(permissions=['microphone']);page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                    page.goto('http://127.0.0.1:'+str(http.server_port));page.locator('#voiceButton').click()
                    expect(page.locator('#voiceRecord')).to_be_enabled();self.assertEqual(posts,[])
                    page.locator('#voiceRecord').click();expect(page.locator('#voiceStatus')).to_have_text('Recording locally — nothing sent.')
                    page.wait_for_timeout(250);page.locator('#voiceFinish').click();expect(page.locator('#voiceSend')).to_be_enabled()
                    self.assertEqual(posts,[]);page.locator('#voiceCancel').click();self.assertEqual(posts,[])
                    page.locator('#voiceButton').click();page.locator('#voiceRecord').click();expect(page.locator('#voiceStatus')).to_have_text('Recording locally — nothing sent.')
                    page.wait_for_timeout(250);page.locator('#voiceFinish').click();page.locator('#voiceSend').click()
                    expect(page.locator('#voiceTranscript')).to_have_text('Synthetic voice reply.')
                    self.assertEqual(len(posts),1);self.assertTrue(posts[0]['consent']);self.assertGreater(len(posts[0]['audio']),100)
                    page.locator('#voiceCancel').click();self.assertFalse(errors,errors)
                finally:browser.close()
        finally:http.shutdown();http.server_close();thread.join()
