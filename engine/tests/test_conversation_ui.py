"""Real Chromium tests for conversation identity, draft races and history."""
import json,threading,unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from playwright.sync_api import sync_playwright

class ConversationUITests(unittest.TestCase):
    def setUp(self):
        self.posts=[];self.hold=threading.Event();self.started=threading.Event();self.delay=False;self.reject=False
        self.rows=[{'stamp':'20261206-1200'+str(i).zfill(2),'last_run_id':'20261206-1200'+str(i).zfill(2),'task':'Synthetic chat '+str(i),'messages':[{'role':'user','content':'Question '+str(i)},{'role':'assistant','content':'Answer '+str(i)}]} for i in range(25)]
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def reply(self,body,mime='application/json'):
                raw=body if isinstance(body,bytes) else json.dumps(body).encode();self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers()
                try:self.wfile.write(raw)
                except (BrokenPipeError,ConnectionResetError):pass
            def do_GET(self):
                if self.path=='/voice.js':return self.reply((Path(__file__).resolve().parents[1]/'voice.js').read_bytes(),'application/javascript')
                if self.path=='/':return self.reply((Path(__file__).resolve().parents[1]/'index.html').read_bytes(),'text/html')
                if self.path.startswith('/api/history'):return self.reply(owner.rows)
                if self.path.startswith('/api/status'):return self.reply({'frontier_enabled':True,'running':False,'active_runs':[]})
                if self.path.startswith('/api/run/poll'):return self.reply({'running':True,'status':'queued','lines':[],'next':0,'report':None,'info':{'id':'20261206-140000-abcdef123456','origin_id':'20261206-120000','task':'Synthetic pending','started':None}})
                if self.path.startswith('/api/projects'):return self.reply({'projects':[],'assign':{}})
                return self.reply({'pending':[],'changes':[],'items':[],'briefing':{'count':0}})
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}');owner.posts.append((self.path,body))
                if self.path=='/api/run':
                    owner.started.set()
                    if owner.delay:owner.hold.wait(5)
                    return self.reply({'ok':False,'error':'Synthetic rejected task'} if owner.reject else {'ok':True,'status':'queued','info':{'id':'20261206-140000-abcdef123456','origin_id':body.get('parent_id') or '20261206-140000-abcdef123456','task':body['task'],'attachments':[]}})
                return self.reply({'ok':True})
        self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.play=sync_playwright().start();self.browser=self.play.chromium.launch(headless=True);self.page=self.browser.new_page();self.errors=[]
        self.page.on('pageerror',lambda e:self.errors.append(str(e)));self.page.goto('http://127.0.0.1:'+str(self.http.server_port));self.page.wait_for_function('!!window.ottoAttachments');self.page.wait_for_function('document.querySelectorAll("#history .hist").length===25')
    def tearDown(self):
        self.hold.set();self.browser.close();self.play.stop();self.http.shutdown();self.http.server_close();self.thread.join()
    def choose_first(self):self.page.locator('#history .hist').first.click()
    def test_all_history_is_visible_and_followup_keeps_its_origin(self):
        self.assertEqual(self.page.locator('#history .hist').count(),25);self.choose_first()
        self.assertIn('Answer 0',self.page.locator('#histReport').inner_text())
        self.page.locator('#task').fill('Continue this specific chat');self.page.locator('#run').click();self.assertTrue(self.started.wait(2))
        self.assertEqual(self.posts[-1][1]['parent_id'],'20261206-120000')
        self.assertFalse(self.errors,self.errors)
    def test_late_submission_cannot_steal_new_chat_or_its_draft(self):
        self.delay=True;self.choose_first();self.page.locator('#task').fill('First request');self.page.locator('#run').click();self.assertTrue(self.started.wait(2))
        self.page.locator('#newTask').click();self.page.locator('#task').fill('Independent new draft');self.hold.set()
        self.page.wait_for_function('!sending');self.assertEqual(self.page.locator('#task').input_value(),'Independent new draft')
        self.assertEqual(self.page.evaluate('activeRunId'),None);self.assertEqual(self.posts[0][1]['parent_id'],'20261206-120000')
        self.assertFalse(self.errors,self.errors)
    def test_failed_submission_preserves_both_original_and_new_draft(self):
        self.delay=True;self.reject=True;self.page.locator('#task').fill('Unsent original');self.page.locator('#run').click();self.assertTrue(self.started.wait(2))
        self.page.locator('#newTask').click();self.page.locator('#task').fill('New independent draft');self.hold.set();self.page.wait_for_function('!sending')
        self.assertEqual(self.page.locator('#task').input_value(),'New independent draft')
        self.page.get_by_role('button',name='Recover unsent message: Unsent original',exact=True).click()
        self.assertEqual(self.page.locator('#task').input_value(),'Unsent original')
        self.assertIn('New independent draft',self.page.evaluate('JSON.stringify([...drafts.values()])'))
        self.assertFalse(self.errors,self.errors)
    def test_pulse_navigation_does_not_leave_a_hidden_chat_as_parent(self):
        self.choose_first();self.page.locator('#task').fill('Preserved conversation draft');self.page.locator('#pulseBtn').click()
        self.assertEqual(self.page.evaluate('activeRunId'),None)
        self.page.locator('#newTask').click();self.assertEqual(self.page.locator('#task').input_value(),'')
        self.choose_first();self.assertEqual(self.page.locator('#task').input_value(),'Preserved conversation draft')
        self.assertFalse(self.errors,self.errors)

if __name__=='__main__':unittest.main(verbosity=2)
