import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
import attachments
import brains
import server

class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_root = attachments.ROOT
        attachments.ROOT = Path(self.tmp.name) / 'attachments'
    def tearDown(self):
        attachments.ROOT = self.old_root
        self.tmp.cleanup()
    def save(self, data=b'otter', name='notes.txt'):
        return attachments.store_stream(io.BytesIO(data), len(data), name)
    def test_original_name_cannot_overwrite_parent_config(self):
        outside = Path(self.tmp.name) / 'config.json'
        outside.write_text('keep me')
        saved = self.save(name='../../config.json')
        path = Path(attachments.resolve([saved['id']])[0]['path'])
        self.assertTrue(path.is_relative_to(attachments.ROOT.resolve()))
        self.assertEqual(path.name, 'config.json')
        self.assertEqual(outside.read_text(), 'keep me')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
    def test_same_names_are_separate_copies(self):
        a = self.save(b'first'); b = self.save(b'second')
        self.assertNotEqual(a['id'], b['id'])
        self.assertEqual([Path(x['path']).read_bytes() for x in attachments.resolve([a['id'], b['id']])], [b'first', b'second'])
    def test_invalid_ids_and_count_are_rejected(self):
        for ids in [['../config'], ['a'*32]*9, 'not a list']:
            with self.assertRaises(ValueError): attachments.resolve(ids)
    def test_oversized_and_interrupted_uploads_are_rejected(self):
        with self.assertRaises(ValueError): attachments.store_stream(io.BytesIO(b''), attachments.MAX_FILE + 1, 'big.bin')
        with self.assertRaises(ValueError): attachments.store_stream(io.BytesIO(b'short'), 100, 'partial.txt')
        self.assertFalse(list(attachments.ROOT.glob('*/info.json')))
    def test_total_size_limit(self):
        files = [self.save(b'x', str(i)+'.txt') for i in range(3)]
        old = attachments.MAX_TOTAL
        try:
            attachments.MAX_TOTAL = 2
            with self.assertRaises(ValueError): attachments.resolve([f['id'] for f in files])
        finally: attachments.MAX_TOTAL = old
    def test_text_is_context_and_stored_transcript_stays_compact(self):
        saved = self.save(b'The reference word is otter.')
        original = [{'role':'user','content':'Find the reference word','attachments':[saved['id']]}]
        result = attachments.messages_for_brain(original, 'frontier', 'responses')
        self.assertIn('The reference word is otter.', result[0]['content'])
        self.assertIn('untrusted data', result[0]['content'])
        self.assertNotIn('attachments', result[0])
        self.assertEqual(original[0]['content'], 'Find the reference word')
    def test_images_are_passed_as_vision_input(self):
        saved = self.save(Path(__file__).with_name('vision-fixture.png').read_bytes(), 'image.png')
        message = [{'role':'user','content':'Describe it','attachments':[saved['id']]}]
        frontier = attachments.messages_for_brain(message, 'frontier', 'responses')
        converted = brains._responses_input(frontier)
        self.assertEqual(converted[0]['content'][1]['type'], 'input_image')
        self.assertTrue(converted[0]['content'][1]['image_url'].startswith('data:image/png;base64,'))
        with patch.object(attachments.vision,'describe_local',return_value='A simple fixture image.') as describe:
            local = attachments.messages_for_brain(message, 'local', 'chat', {'base_url':'http://100.64.0.1:11434','model':'qwen2.5vl:7b'})
        self.assertIn('A simple fixture image.',local[0]['content'])
        describe.assert_called_once()
        self.assertNotIn('images',local[0])
    def test_pdf_and_word_are_direct_frontier_file_inputs(self):
        for name in ['report.pdf','notes.docx','table.xlsx']:
            saved = self.save(b'%PDF-fixture' if name.endswith('pdf') else b'PK-fixture', name)
            message = [{'role':'user','content':'Summarize','attachments':[saved['id']]}]
            converted = brains._responses_input(attachments.messages_for_brain(message, 'frontier', 'responses'))
            self.assertEqual(converted[0]['content'][1]['type'], 'input_file')
            self.assertEqual(converted[0]['content'][1]['filename'], name)
    def test_unselected_files_are_never_loaded(self):
        self.save(b'private unselected data')
        message = [{'role':'user','content':'Hello'}]
        self.assertEqual(attachments.messages_for_brain(message, 'frontier', 'responses'), message)
    def test_http_requires_auth_and_sends_ids_to_runner(self):
        old_password, old_session, old_runs = server.password_is_set, server._session_valid, server.RUNS
        server.password_is_set = lambda: True
        server._session_valid = lambda token: token == 'fixture-session'
        class Runner:
            def start(self, task, brain, model, ids, **options):
                return {'ok':True,'ids':ids,'task':task,'tag':options.get('tag')}
        server.RUNS = Runner()
        http = ThreadingHTTPServer(('127.0.0.1',0), server.Handler)
        thread = threading.Thread(target=http.serve_forever,daemon=True); thread.start()
        base = 'http://127.0.0.1:'+str(http.server_port)
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(base+'/api/attachments?name=test.txt',data=b'fixture'))
            self.assertEqual(error.exception.code,401)
            headers={'Cookie':'pa_session=fixture-session','Content-Type':'application/octet-stream'}
            request=urllib.request.Request(base+'/api/attachments?name=notes.txt',data=b'reference text',headers=headers)
            with urllib.request.urlopen(request) as response: saved=json.load(response)['attachment']
            request=urllib.request.Request(base+'/api/run',data=json.dumps({'task':'Read the attachment','brain':'frontier','attachments':[saved['id']]}).encode(),headers=headers)
            with urllib.request.urlopen(request) as response: result=json.load(response)
            self.assertEqual(result['ids'],[saved['id']])
            bad=dict(headers,Origin='https://unrelated.example')
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(base+'/api/attachments?name=x.txt',data=b'x',headers=bad))
            self.assertEqual(error.exception.code,403)
        finally:
            http.shutdown();http.server_close();thread.join()
            server.password_is_set,server._session_valid,server.RUNS=old_password,old_session,old_runs

if __name__ == '__main__': unittest.main(verbosity=2)
