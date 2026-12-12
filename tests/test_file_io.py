"""File safety regressions; all state is confined to temporary directories."""
import builtins
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import agent
import approvals
import brains
import changes
import file_io
import pulse
import server
import tools

TEXT = 'Hello 😀 café e\u0301 — 中文 日本語 한국어 العربية हिन्दी Русский'
STAMP = '20261209-120000'


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.path = self.home / 'résumé-😀.txt'
        for module in (tools, changes):
            patch = mock.patch.object(module, 'HOME', str(self.home))
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(changes, 'ROOT', str(self.root))
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(changes, '_session', {'stamp': None, 'records': []})
        patch.start()
        self.addCleanup(patch.stop)

    def assert_no_temps(self):
        self.assertEqual(list(self.root.rglob('.otto-*.tmp')), [])


class FileToolsTests(Sandbox):
    def test_unicode_and_exact_line_endings_round_trip(self):
        for ending in ('\n', '\r\n', '\r', '\r\n\n\r'):
            with self.subTest(ending=ending):
                text = TEXT + ending + TEXT + ending
                result = tools.write_file(str(self.path), text)
                self.assertTrue(result['ok'], result)
                self.assertEqual(result['path'], str(self.path))
                self.assertEqual(result['bytes'], len(text.encode('utf-8')))
                self.assertEqual(self.path.read_bytes(), text.encode('utf-8'))
                read = tools.read_file(str(self.path))
                self.assertTrue(read['ok'])
                self.assertEqual(read['content'], text)
                self.assertFalse(read['truncated'])
        self.assert_no_temps()

    def test_empty_file_and_nested_directories(self):
        path = self.home / 'nested' / 'deep' / 'file'
        self.assertEqual(tools.write_file(str(path), '')['bytes'], 0)
        self.assertEqual(path.read_bytes(), b'')
        self.assertTrue(tools.write_file(str(path), TEXT)['ok'])

    def test_read_keeps_replacement_and_character_limit_behavior(self):
        self.path.write_bytes(b'\xff' + ('😀' * 20000).encode('utf-8'))
        result = tools.read_file(str(self.path))
        self.assertTrue(result['ok'])
        self.assertEqual(result['content'][:20000], '\ufffd' + '😀' * 19999)
        self.assertTrue(result['truncated'])
        self.assertIn('read_file truncated', result['content'][20000:])

    def test_encoding_failure_preserves_existing_file(self):
        self.path.write_bytes(b'original\r\n')
        result = tools.write_file(str(self.path), 'invalid \ud800')
        self.assertFalse(result['ok'])
        self.assertEqual(self.path.read_bytes(), b'original\r\n')
        self.assert_no_temps()

    def test_encoding_failure_does_not_create_destination(self):
        self.assertFalse(tools.write_file(str(self.path), '\ud800')['ok'])
        self.assertFalse(self.path.exists())
        self.assert_no_temps()

    def test_failed_writes_and_replace_preserve_original_or_absence(self):
        for exists in (True, False):
            for step in ('write', 'flush', 'fsync', 'replace', 'create'):
                with self.subTest(exists=exists, step=step):
                    self.path.unlink(missing_ok=True)
                    if exists:
                        self.path.write_bytes(b'original\r\n')
                    real_factory = tempfile.NamedTemporaryFile

                    @contextlib.contextmanager
                    def failing_temp(*args, **kwargs):
                        with real_factory(*args, **kwargs) as f:
                            proxy = mock.Mock(wraps=f)
                            proxy.name = f.name
                            if step == 'write':
                                def partial(data):
                                    f.write(data[:3])
                                    raise OSError('disk full after partial write')
                                proxy.write.side_effect = partial
                            else:
                                proxy.flush.side_effect = OSError('flush failed')
                            yield proxy

                    if step in ('write', 'flush'):
                        patch = mock.patch.object(file_io.tempfile, 'NamedTemporaryFile', failing_temp)
                    elif step == 'create':
                        patch = mock.patch.object(file_io.tempfile, 'NamedTemporaryFile', side_effect=OSError('cannot create temp'))
                    else:
                        patch = mock.patch.object(file_io.os, step, side_effect=OSError(step + ' failed'))
                    with patch:
                        result = tools.write_file(str(self.path), TEXT)
                    self.assertFalse(result['ok'], result)
                    self.assertEqual(self.path.exists(), exists)
                    if exists:
                        self.assertEqual(self.path.read_bytes(), b'original\r\n')
                    self.assert_no_temps()

    def test_chmod_failure_removes_temp_and_preserves_original(self):
        self.path.write_bytes(b'original')
        with mock.patch.object(file_io.os, 'chmod', side_effect=OSError('mode failed')):
            self.assertFalse(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assert_no_temps()

    def test_close_failure_removes_temp_and_preserves_original(self):
        self.path.write_bytes(b'original')
        real_factory = tempfile.NamedTemporaryFile

        @contextlib.contextmanager
        def close_failure(*args, **kwargs):
            with real_factory(*args, **kwargs) as f:
                yield f
            raise OSError('close failed')

        with mock.patch.object(file_io.tempfile, 'NamedTemporaryFile', close_failure):
            self.assertFalse(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assert_no_temps()

    def test_replace_sees_complete_closed_same_directory_temp(self):
        self.path.write_bytes(b'old')
        real_replace = os.replace

        def inspect(source, destination):
            self.assertEqual(Path(source).parent, self.path.parent)
            self.assertEqual(Path(source).read_bytes(), TEXT.encode('utf-8'))
            self.assertEqual(self.path.read_bytes(), b'old')
            # On Windows replacement itself verifies that the handle is closed.
            real_replace(source, destination)

        with mock.patch.object(file_io.os, 'replace', side_effect=inspect) as replace:
            self.assertTrue(tools.write_file(str(self.path), TEXT)['ok'])
        replace.assert_called_once()
        self.assert_no_temps()

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits')
    def test_existing_permissions_preserved(self):
        self.path.write_bytes(b'original')
        self.path.chmod(0o750)
        self.assertTrue(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o750)

    def test_read_only_destination_refused(self):
        self.path.write_bytes(b'original')
        with mock.patch.object(file_io.os, 'access', return_value=False):
            self.assertFalse(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assert_no_temps()

    def test_directory_destination_not_replaced(self):
        self.path.mkdir()
        self.assertFalse(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertTrue(self.path.is_dir())
        self.assert_no_temps()

    def test_home_boundary_and_traversal_refused(self):
        for path in (self.root / 'outside', self.root / 'home-sibling' / 'file',
                     self.home / '..' / 'outside'):
            result = tools.write_file(str(path), TEXT)
            self.assertFalse(result['ok'])
            self.assertTrue(result['refused'])
            self.assertFalse(path.exists())

    def test_symlinks_follow_inside_home_and_refuse_outside(self):
        target = self.home / 'target'
        target.write_bytes(b'old')
        try:
            self.path.symlink_to(target)
        except OSError:
            self.skipTest('symlinks unavailable for this account')
        self.assertTrue(tools.write_file(str(self.path), TEXT)['ok'])
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_bytes(), TEXT.encode('utf-8'))
        self.path.unlink()
        outside = self.root / 'outside'
        outside.write_bytes(b'original')
        self.path.symlink_to(outside)
        self.assertTrue(tools.write_file(str(self.path), TEXT)['refused'])
        self.assertEqual(outside.read_bytes(), b'original')

    def test_denylist_and_approval_tiers_unchanged(self):
        self.assertTrue(tools.run_shell('mkfs.ext4 /dev/sda')['refused'])
        for name in ('send_message', 'delete_file'):
            self.assertTrue(tools.needs_approval(name, {}))
        self.assertTrue(tools.needs_approval('run_shell', {'command': 'rm file'}))
        self.assertFalse(tools.needs_approval('write_file', {}))
        gate = mock.Mock()
        gate.ask.return_value = False
        with mock.patch.object(tools, 'call_tool') as call:
            self.assertTrue(agent.execute_tool('delete_file', {'path': str(self.path)}, gate)['not_approved'])
        call.assert_not_called()


class ChangeTests(Sandbox):
    def capture(self, original=None):
        if original is not None:
            self.path.write_bytes(original)
        changes.begin(STAMP)
        result = tools.call_tool('write_file', {'path': str(self.path), 'content': TEXT})
        self.assertTrue(result['ok'], result)
        return changes.load_records(STAMP)[-1]

    def test_snapshot_and_modified_restore_are_byte_exact(self):
        for ending in ('\n', '\r\n', '\r', '\r\n\n\r'):
            with self.subTest(ending=ending):
                original = (TEXT + ending + 'original' + ending).encode('utf-8')
                record = self.capture(original)
                self.assertEqual(record['before']['size'], len(original))
                self.assertEqual(record['before']['text'].encode('utf-8'), original)
                result = changes.revert_one(STAMP, record['id'])
                self.assertTrue(result['ok'], result)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertTrue(changes.load_records(STAMP)[-1]['reverted'])
        self.assert_no_temps()

    def test_restore_deleted_file(self):
        original = (TEXT + '\r\n').encode('utf-8')
        self.path.write_bytes(original)
        changes.begin(STAMP)
        self.assertTrue(tools.call_tool('delete_file', {'path': str(self.path)})['ok'])
        self.assertFalse(self.path.exists())
        self.assertTrue(changes.revert_one(STAMP, 'c1')['ok'])
        self.assertEqual(self.path.read_bytes(), original)

    def test_undo_created_file_and_stacked_edits(self):
        changes.begin(STAMP)
        for text in (TEXT, TEXT + '\r\nnext'):
            self.assertTrue(tools.call_tool('write_file', {'path': str(self.path), 'content': text})['ok'])
        result = changes.revert_all(STAMP)
        self.assertEqual(result, {'ok': True, 'reverted': ['c2', 'c1'], 'failed': []})
        self.assertFalse(self.path.exists())

    def test_failed_restore_preserves_current_file_and_record(self):
        rec = self.capture(b'original\r\n')
        with mock.patch.object(file_io.os, 'replace', side_effect=OSError('locked')):
            result = changes.revert_one(STAMP, rec['id'])
        self.assertFalse(result['ok'])
        self.assertEqual(self.path.read_bytes(), TEXT.encode('utf-8'))
        self.assertFalse(changes.load_records(STAMP)[0]['reverted'])
        self.assert_no_temps()
        self.assertTrue(changes.revert_one(STAMP, rec['id'])['ok'])
        self.assertEqual(self.path.read_bytes(), b'original\r\n')

    def test_failed_deleted_file_restore_leaves_path_absent(self):
        original = (TEXT + '\r\n').encode('utf-8')
        self.path.write_bytes(original)
        changes.begin(STAMP)
        self.assertTrue(tools.call_tool('delete_file', {'path': str(self.path)})['ok'])
        with mock.patch.object(file_io.os, 'fsync', side_effect=OSError('disk full')):
            result = changes.revert_one(STAMP, 'c1')
        self.assertFalse(result['ok'])
        self.assertFalse(self.path.exists())
        self.assertFalse(changes.load_records(STAMP)[0]['reverted'])
        self.assert_no_temps()
        self.assertTrue(changes.revert_one(STAMP, 'c1')['ok'])
        self.assertEqual(self.path.read_bytes(), original)

    def test_revert_through_outside_symlink_refused(self):
        outside = self.root / 'outside'
        outside.write_bytes(b'original')
        try:
            self.path.symlink_to(outside)
        except OSError:
            self.skipTest('symlinks unavailable for this account')
        rec = {'path': str(self.path), 'kind': 'modified', 'before': {'text': TEXT}}
        self.assertFalse(changes._apply_revert(rec)[0])
        self.assertEqual(outside.read_bytes(), b'original')

    def test_invalid_snapshot_unicode_does_not_truncate(self):
        self.path.write_bytes(b'current')
        rec = {'path': str(self.path), 'kind': 'modified', 'before': {'text': '\ud800'}}
        self.assertFalse(changes._apply_revert(rec)[0])
        self.assertEqual(self.path.read_bytes(), b'current')
        self.assert_no_temps()

    def test_failed_file_write_not_captured(self):
        self.path.write_bytes(b'original')
        changes.begin(STAMP)
        with mock.patch.object(file_io.os, 'fsync', side_effect=OSError('disk full')):
            self.assertFalse(tools.call_tool('write_file', {'path': str(self.path), 'content': TEXT})['ok'])
        self.assertEqual(changes.load_records(STAMP), [])
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assert_no_temps()

    def test_snapshot_limits_and_binary_refusals_unchanged(self):
        for raw in (b'\x00binary', b'\xffinvalid', b'x' * (changes.MAX_SNAPSHOT + 1)):
            with self.subTest(raw_prefix=raw[:10]):
                self.path.write_bytes(raw)
                before = changes.snapshot(str(self.path))
                self.assertIsNone(before['text'])
                self.assertFalse(changes._revertable('modified', before)[0])
        self.path.write_bytes(b'x' * changes.MAX_SNAPSHOT)
        self.assertIsNotNone(changes.snapshot(str(self.path))['text'])

    def test_restore_security_and_stamp_validation(self):
        outside = self.root / 'outside'
        outside.write_bytes(b'original')
        rec = {'path': str(outside), 'kind': 'modified', 'before': {'text': TEXT}}
        self.assertFalse(changes._apply_revert(rec)[0])
        self.assertEqual(outside.read_bytes(), b'original')
        self.assertFalse(changes.revert_one('../bad', 'c1')['ok'])
        self.assertEqual(changes.load_records('../bad'), [])
        self.assertFalse(changes._apply_revert({'path': str(self.home), 'kind': 'created'})[0])

    def test_save_records_failure_preserves_old_json(self):
        changes._save_records(STAMP, [{'id': 'original'}])
        path = Path(changes.changes_path(STAMP))
        original = path.read_bytes()
        with mock.patch.object(file_io.os, 'replace', side_effect=OSError('locked')):
            with self.assertRaises(OSError):
                changes._save_records(STAMP, [{'id': TEXT}])
        self.assertEqual(path.read_bytes(), original)
        self.assert_no_temps()


class AuditedStoreTests(Sandbox):
    def test_runtime_json_writers_preserve_previous_on_failure(self):
        writers = (
            lambda: approvals._write_json(str(self.path), {'text': TEXT}),
            lambda: server._save_projects({'projects': [], 'assign': {}, 'text': TEXT}),
            lambda: pulse._save_store({'watchers': [], 'tasks': [], 'text': TEXT}),
        )
        with mock.patch.object(server, 'PROJECTS_FILE', str(self.path)), \
             mock.patch.object(pulse, 'STORE_FILE', str(self.path)):
            for writer in writers:
                with self.subTest(writer=writer):
                    self.path.write_bytes(b'original')
                    with mock.patch.object(file_io.os, 'replace', side_effect=OSError('locked')):
                        with self.assertRaises(OSError):
                            writer()
                    self.assertEqual(self.path.read_bytes(), b'original')
                    self.assert_no_temps()
                    writer()
                    self.assertEqual(json.loads(self.path.read_bytes())['text'], TEXT)

    def test_auth_permissions_password_and_failed_reset(self):
        with mock.patch.object(server, 'AUTH_FILE', str(self.path)):
            server._set_password(TEXT)
            self.assertTrue(server._verify_password(TEXT))
            self.assertFalse(server._verify_password('wrong'))
            if os.name != 'nt':
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            original = self.path.read_bytes()
            with mock.patch.object(file_io.os, 'replace', side_effect=OSError('locked')):
                with self.assertRaises(OSError):
                    server._set_password('new')
            self.assertEqual(self.path.read_bytes(), original)
            self.assertTrue(server._verify_password(TEXT))
            self.assert_no_temps()

    def test_avatar_failure_preserves_previous_image(self):
        old = self.root / 'avatar.png'
        old.write_bytes(b'\x89PNG\r\n\x1a\noriginal')
        with mock.patch.object(server, 'ROOT', str(self.root)):
            with mock.patch.object(file_io.os, 'replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    server._store_avatar(b'GIF89anew image')
            self.assertEqual(old.read_bytes(), b'\x89PNG\r\n\x1a\noriginal')
            self.assert_no_temps()
            self.assertTrue(server._store_avatar(b'GIF89anew image')['ok'])
            self.assertFalse(old.exists())
            self.assertEqual((self.root / 'avatar.gif').read_bytes(), b'GIF89anew image')

    def test_utf8_readers_logs_and_transcript(self):
        config = {'agent_name': TEXT, 'machine_label': TEXT}
        (self.root / 'config.json').write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        memory = self.root / 'memory'
        memory.mkdir()
        (memory / 'MEMORY.md').write_text(TEXT, encoding='utf-8')
        self.path.write_text(TEXT, encoding='utf-8')
        with mock.patch.object(agent, 'ROOT', str(self.root)), \
             mock.patch.object(server, 'ROOT', str(self.root)), \
             mock.patch.object(server, 'PROJECTS_FILE', str(self.root / 'projects.json')):
            self.assertEqual(agent.load_config(), config)
            self.assertEqual(agent.load_memory(), TEXT)
            self.assertEqual(server._display(), (TEXT, TEXT))
            self.assertEqual(brains.load_api_key({'api_key_file': str(self.path)}), TEXT)
            logger = agent.Logger()
            self.addCleanup(logger.f.close)
            with contextlib.redirect_stdout(io.StringIO()):
                logger.log(TEXT)
            messages = [{'role': 'user', 'content': TEXT}]
            logger.save_transcript(messages)
            original = Path(logger.transcript_path).read_bytes()
            with mock.patch.object(file_io.os, 'replace', side_effect=OSError('locked')):
                with self.assertRaises(OSError):
                    logger.save_transcript([])
            self.assertEqual(Path(logger.transcript_path).read_bytes(), original)
            logger.f.close()
            self.assertIn(TEXT, Path(logger.log_path).read_text(encoding='utf-8'))
            self.assertEqual(server.history()[0]['task'], TEXT)
            self.assert_no_temps()

    def test_approval_round_trip_and_timeout_still_deny(self):
        directory = self.root / 'approvals'
        with mock.patch.object(approvals, 'DIR', str(directory)), \
             mock.patch.object(approvals, 'AUDIT', str(directory / 'audit.jsonl')):
            gate = approvals.Gate(STAMP, timeout_secs=1)
            rid = gate.request('delete_file', {'path': TEXT}, TEXT)
            self.assertEqual(approvals.list_pending()[0]['summary'], TEXT)
            self.assertTrue(approvals.answer(rid, 'deny')['ok'])
            self.assertEqual(gate.wait(rid), 'deny')
            self.assertEqual(approvals.list_pending(), [])
            gate.timeout = 0
            self.assertFalse(gate.ask('send_message', {}, TEXT))
            self.assert_no_temps()

    def test_utf8_config_memory_history_and_logs_under_cp1252_default(self):
        real_open = builtins.open
        def locale_open(file, mode='r', *args, **kwargs):
            if 'b' not in mode:
                if len(args) >= 2:
                    args = list(args)
                    if args[1] is None: args[1] = 'cp1252'
                else:
                    kwargs.setdefault('encoding', 'cp1252')
            return real_open(file, mode, *args, **kwargs)
        with mock.patch('builtins.open', side_effect=locale_open), mock.patch('io.open', side_effect=locale_open):
            self.test_utf8_readers_logs_and_transcript()

    def test_cp1252_default_does_not_affect_file_tools(self):
        # Exercise reads/writes under a cp1252-like default without changing
        # the host locale. The native Windows CI run also disables UTF-8 mode.
        real_open = builtins.open

        def locale_open(file, mode='r', *args, **kwargs):
            if 'b' not in mode:
                if len(args) >= 2:
                    args = list(args)
                    if args[1] is None: args[1] = 'cp1252'
                else:
                    kwargs.setdefault('encoding', 'cp1252')
            return real_open(file, mode, *args, **kwargs)

        with mock.patch('builtins.open', side_effect=locale_open):
            self.assertTrue(tools.write_file(str(self.path), TEXT)['ok'])
            self.assertEqual(tools.read_file(str(self.path))['content'], TEXT)
            self.assertEqual(changes.snapshot(str(self.path))['text'], TEXT)


LEGACY_RUNTIME = (Path(__file__).resolve().parents[1] / 'desktop' / 'macos'
                  / 'legacy-native' / 'runtime')


class LegacyRuntimeTests(unittest.TestCase):
    """The shipped legacy Mac runtime meets the same Issue #1 semantics.

    Run in a subprocess: its module names collide with engine/'s, and
    HOME must point at the sandbox before tools.py is imported.
    """

    def run_legacy(self, body):
        import subprocess
        with tempfile.TemporaryDirectory() as root:
            home = Path(root) / 'home'
            home.mkdir()
            env = dict(os.environ, HOME=str(home), PYTHONUTF8='0',
                       LEGACY_SANDBOX=root)
            proc = subprocess.run(
                [sys.executable, '-c', body], cwd=LEGACY_RUNTIME, env=env,
                capture_output=True, text=True, encoding='utf-8',
                timeout=120)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
            return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_write_file_unicode_crlf_and_byte_count(self):
        out = self.run_legacy(
            "import json, os\n"
            "import tools\n"
            "text = 'café 😀 — 中文\\r\\nsecond\\r\\n'\n"
            "path = os.path.join(os.environ['HOME'], 'résumé.txt')\n"
            "result = tools.write_file(path, text)\n"
            "raw = open(path, 'rb').read()\n"
            "print(json.dumps({'ok': result['ok'],"
            " 'bytes': result['bytes'],"
            " 'expected': len(text.encode('utf-8')),"
            " 'chars': len(text),"
            " 'exact': raw == text.encode('utf-8')}))\n")
        self.assertTrue(out['ok'])
        self.assertTrue(out['exact'])
        self.assertEqual(out['bytes'], out['expected'])
        self.assertNotEqual(out['bytes'], out['chars'])

    def test_stores_auth_projects_avatar_pulse_approvals_changes(self):
        out = self.run_legacy(
            "import json, os, stat\n"
            "root = os.environ['LEGACY_SANDBOX']\n"
            "import approvals, changes, pulse, server\n"
            "server.AUTH_FILE = os.path.join(root, 'auth.json')\n"
            "server.PROJECTS_FILE = os.path.join(root, 'projects.json')\n"
            "server.ROOT = root\n"
            "server._set_password('café-password-😀')\n"
            "auth_mode = stat.S_IMODE(os.stat(server.AUTH_FILE).st_mode)\n"
            "verified = server._verify_password('café-password-😀')\n"
            "server._save_projects({'projects': [{'id': 'p1',"
            " 'name': 'café 😀'}], 'assign': {}})\n"
            "projects = server._load_projects()\n"
            "png = b'\\x89PNG\\r\\n\\x1a\\n' + b'x' * 32\n"
            "avatar = server._store_avatar(png)\n"
            "avatar_bytes = open(os.path.join(root, 'avatar.png'),"
            " 'rb').read()\n"
            "pulse.STORE_FILE = os.path.join(root, 'pulse.json')\n"
            "pulse.PID_FILE = os.path.join(root, 'pulse.pid')\n"
            "pulse._save_store({'watchers': [{'label': 'café 😀'}],"
            " 'tasks': []})\n"
            "store = pulse.load_store()\n"
            "from file_io import atomic_write_text\n"
            "atomic_write_text(pulse.PID_FILE, '4242')\n"
            "approvals.DIR = os.path.join(root, 'approvals')\n"
            "approvals.AUDIT = os.path.join(approvals.DIR, 'audit.jsonl')\n"
            "approvals._ensure()\n"
            "approvals._write_json(os.path.join(approvals.DIR, 'r.json'),"
            " {'summary': 'café 😀'})\n"
            "approvals._audit({'event': 'café 😀'})\n"
            "audit = open(approvals.AUDIT, encoding='utf-8').read()\n"
            "changes.ROOT = root\n"
            "os.makedirs(os.path.join(root, 'logs'), exist_ok=True)\n"
            "changes._save_records('20261212-120000',"
            " [{'id': 1, 'note': 'café 😀'}])\n"
            "records = changes.load_records('20261212-120000')\n"
            "target = os.path.join(os.environ['HOME'], 'revert.txt')\n"
            "open(target, 'wb').write(b'current\\n')\n"
            "ok, err = changes._apply_revert({'kind': 'modified',"
            " 'path': target, 'before': {'text': 'café 😀\\r\\n'}})\n"
            "reverted = open(target, 'rb').read()\n"
            "import agent as legacy_agent\n"
            "legacy_agent.ROOT = root\n"
            "logger = legacy_agent.Logger()\n"
            "logger.log('café 😀')\n"
            "logger.save_transcript([{'role': 'user',"
            " 'content': 'café 😀'}])\n"
            "transcript = open(logger.transcript_path,"
            " encoding='utf-8').read()\n"
            "temps = [n for n in os.listdir(root)"
            " if n.startswith('.otto-')]\n"
            "print(json.dumps({'auth_mode': auth_mode,"
            " 'verified': verified,"
            " 'project': projects['projects'][0]['name'],"
            " 'avatar_ok': avatar['ok'],"
            " 'avatar_exact': avatar_bytes == png,"
            " 'store_label': store['watchers'][0]['label'],"
            " 'audit_unicode': json.loads(audit)['event'] == 'café 😀',"
            " 'record_note': records[0]['note'],"
            " 'revert_ok': ok,"
            " 'revert_exact': reverted == 'café 😀\\r\\n'.encode(),"
            " 'transcript_unicode': json.loads(transcript)[0]['content'] == 'café 😀',"
            " 'temps': temps}))\n")
        self.assertEqual(out['auth_mode'], 0o600)
        self.assertTrue(out['verified'])
        self.assertEqual(out['project'], 'café 😀')
        self.assertTrue(out['avatar_ok'] and out['avatar_exact'])
        self.assertEqual(out['store_label'], 'café 😀')
        self.assertTrue(out['audit_unicode'])
        self.assertEqual(out['record_note'], 'café 😀')
        self.assertTrue(out['revert_ok'] and out['revert_exact'])
        self.assertTrue(out['transcript_unicode'])
        self.assertEqual(out['temps'], [])


if __name__ == '__main__':
    unittest.main()
