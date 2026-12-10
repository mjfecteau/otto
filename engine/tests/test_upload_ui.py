"""Browser regression tests for upload readiness, with synthetic files only."""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

PAGE = Path(__file__).resolve().parents[1] / 'index.html'

class UploadUIRegressionTests(unittest.TestCase):
    def setUp(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.posts = []
        self.active = self.peak = 0
        self.lock = threading.Lock()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def reply(self, body, code=200, mime='application/json'):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code); self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(raw))); self.end_headers()
                try: self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError): pass
            def do_GET(self):
                if self.path == '/voice.js': return self.reply((PAGE.parent/'voice.js').read_bytes(), mime='application/javascript')
                if self.path == '/': return self.reply(PAGE.read_bytes(), mime='text/html')
                if self.path.startswith('/api/status'): return self.reply({'running':False, 'frontier_enabled':True})
                if self.path.startswith('/api/history'): return self.reply({'items':[]})
                return self.reply({'ok':True, 'projects':[], 'assign':{}, 'items':[], 'pending':[]})
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', 0)))
                if self.path.startswith('/api/attachments'):
                    with owner.lock:
                        owner.active += 1; owner.peak = max(owner.peak, owner.active)
                    owner.started.set(); owner.release.wait(10)
                    with owner.lock:
                        owner.active -= 1
                        index = len(owner.posts) + 1; owner.posts.append(self.path)
                    if 'fail.txt' in self.path: return self.reply({'ok':False,'error':'Synthetic failure'}, 500)
                    return self.reply({'ok':True,'attachment':{'id':format(index, '032x'),'name':'fixture.txt','size':7}})
                owner.posts.append(self.path)
                return self.reply({'ok':False,'error':'Fixture does not execute tasks.'})
        self.http = ThreadingHTTPServer(('127.0.0.1',0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()
        self.play = sync_playwright().start()
        self.browser = self.play.chromium.launch(headless=True)
        self.page = self.browser.new_page()
        self.errors = []
        self.page.on('pageerror', lambda e:self.errors.append(str(e)))
        self.page.goto('http://127.0.0.1:' + str(self.http.server_port))
        self.page.wait_for_function('!!window.ottoAttachments')
    def tearDown(self):
        self.release.set()
        self.browser.close(); self.play.stop()
        self.http.shutdown(); self.http.server_close(); self.thread.join()
    def file(self, name='fixture.txt'):
        return {'name':name,'mimeType':'text/plain','buffer':b'fixture'}
    def test_slow_upload_blocks_send_and_clears_stale_warning_when_ready(self):
        self.page.locator('#task').fill('Summarize this synthetic fixture')
        self.page.locator('#attachmentInput').set_input_files(self.file())
        self.assertTrue(self.started.wait(2))
        self.page.wait_for_function('document.getElementById("run").disabled')
        self.page.evaluate('runTask()')
        self.assertIn('Wait for files', self.page.locator('#err').inner_text())
        # A status refresh used to re-enable Send while the upload was incomplete.
        self.page.evaluate('refreshStatus()')
        self.assertTrue(self.page.locator('#run').is_disabled())
        self.assertEqual(self.page.locator('#task').input_value(), 'Summarize this synthetic fixture')
        self.release.set()
        self.page.wait_for_function('window.ottoAttachments.isReady() && !document.getElementById("run").disabled')
        self.assertEqual(self.page.locator('#err').inner_text(), '')
        self.assertIn('Ready', self.page.locator('#attachmentTray').inner_text())
        self.assertFalse(any(p == '/api/run' for p in self.posts))
        self.assertFalse(self.errors, self.errors)
    def test_failed_upload_and_remove_recover_without_losing_draft(self):
        self.release.set()
        self.page.locator('#task').fill('Keep this draft')
        self.page.locator('#attachmentInput').set_input_files(self.file('fail.txt'))
        self.page.wait_for_selector('.file-error')
        self.assertTrue(self.page.locator('#run').is_disabled())
        self.page.evaluate('runTask()')
        self.page.get_by_role('button', name='Remove fail.txt', exact=True).click()
        self.assertTrue(self.page.locator('#run').is_enabled())
        self.assertEqual(self.page.locator('#err').inner_text(), '')
        self.assertEqual(self.page.locator('#task').input_value(), 'Keep this draft')
    def test_multiple_uploads_use_at_most_two_concurrent_transfers(self):
        self.page.locator('#attachmentInput').set_input_files([self.file(str(i)+'.txt') for i in range(4)])
        deadline = time.monotonic()+2
        while self.peak < 2 and time.monotonic()<deadline: self.page.wait_for_timeout(20)
        self.assertEqual(self.peak, 2)
        self.assertIn('Queued', self.page.locator('#attachmentTray').inner_text())
        self.release.set()
        self.page.wait_for_function('window.ottoAttachments.isReady()')
        self.assertEqual(len(self.page.evaluate('window.ottoAttachments.prepare()')),4)
        self.assertEqual(self.peak,2)
        self.assertFalse(self.errors, self.errors)
    def test_attachment_file_types_have_recognizable_accessible_icons(self):
        self.release.set()
        self.page.locator('#attachmentInput').set_input_files([self.file(name) for name in ['brief.pdf','notes.docx','deck.pptx','budget.xlsx','photo.HEIC']])
        self.page.wait_for_function('window.ottoAttachments.isReady()')
        for label in ['PDF document','Word document','PowerPoint presentation','Excel spreadsheet','Photo']:
            self.assertEqual(self.page.locator('#attachmentTray').get_by_role('img',name=label,exact=True).count(),1)
        self.assertFalse(self.errors,self.errors)

if __name__ == '__main__': unittest.main(verbosity=2)
