"""Tests for voice_live: session config shape, event parsing, audio
push framing, and a full exchange against a mock websocket server
(local socket, real RFC 6455 handshake + frames -- no network, no key).
"""
import base64
import json
import socket
import sys
import threading
import unittest

sys.path.insert(0, '.')
import voice_live as vl


class ConfigShapeTests(unittest.TestCase):
    def test_session_config_shape(self):
        ev = vl.session_config('gpt-live-1.1', 'alloy', 'Be Otto.')
        self.assertEqual(ev['type'], 'session.update')
        s = ev['session']
        self.assertEqual(s['type'], 'realtime')
        self.assertEqual(s['model'], 'gpt-live-1.1')
        self.assertEqual(s['instructions'], 'Be Otto.')
        self.assertEqual(s['output_modalities'], ['audio'])
        self.assertEqual(s['audio']['input']['format'],
                         {'type': 'audio/pcm', 'rate': 24000})
        self.assertIsNone(s['audio']['input']['turn_detection'])
        self.assertEqual(s['audio']['output']['voice'], 'alloy')
        self.assertEqual(s['audio']['output']['format'],
                         {'type': 'audio/pcm', 'rate': 24000})

    def test_status_shape(self):
        st = vl.status()
        self.assertTrue(st['ok'])
        self.assertEqual(st['model'], 'gpt-realtime-2.1')
        self.assertEqual(st['browser_relay'], 'push-to-talk')
        self.assertNotIn('api_key', st)


class EventParsingTests(unittest.TestCase):
    def test_transcript_delta(self):
        ev = vl.normalize_event({
            'type': 'response.output_audio_transcript.delta',
            'delta': 'Hello '})
        self.assertEqual(ev.kind, vl.KIND_TRANSCRIPT)
        self.assertEqual(ev.text, 'Hello ')

    def test_legacy_transcript_delta(self):
        ev = vl.normalize_event({
            'type': 'response.audio_transcript.delta', 'delta': 'Hi'})
        self.assertEqual(ev.kind, vl.KIND_TRANSCRIPT)
        self.assertEqual(ev.text, 'Hi')

    def test_audio_delta_decodes(self):
        pcm = b'\x01\x02\x03\x04'
        ev = vl.normalize_event({
            'type': 'response.output_audio.delta',
            'delta': base64.b64encode(pcm).decode('ascii')})
        self.assertEqual(ev.kind, vl.KIND_AUDIO)
        self.assertEqual(ev.audio, pcm)

    def test_error_event(self):
        ev = vl.normalize_event({
            'type': 'error',
            'error': {'message': 'model not found', 'code': 'bad_model'}})
        self.assertEqual(ev.kind, vl.KIND_ERROR)
        self.assertIn('model not found', ev.text)

    def test_done_event(self):
        ev = vl.normalize_event({'type': 'response.done', 'response': {}})
        self.assertEqual(ev.kind, vl.KIND_DONE)


class MockRealtimeServer(threading.Thread):
    """A one-shot mock Realtime API server on a local socket: real
    websocket handshake and frames, scripted JSON events. Records every
    client event it receives in .received."""

    def __init__(self):
        super().__init__(daemon=True)
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.received = []
        self.failure = None

    def run(self):
        try:
            self._serve()
        except Exception as e:  # surfaced to the test via .failure
            self.failure = e
        finally:
            try:
                self.listener.close()
            except OSError:
                pass

    def _serve(self):
        conn, _ = self.listener.accept()
        conn.settimeout(10)
        f = conn.makefile('rb')

        def read_exact(n):
            data = f.read(n)
            if len(data) < n:
                raise ConnectionError('short read')
            return data

        # HTTP upgrade handshake.
        headers = {}
        while True:
            line = f.readline(65536).decode('iso-8859-1').strip()
            if not line:
                break
            if ':' in line:
                name, value = line.split(':', 1)
                headers[name.strip().lower()] = value.strip()
        accept = vl.websocket_accept(headers['sec-websocket-key'])
        conn.sendall((
            'HTTP/1.1 101 Switching Protocols\r\n'
            'Upgrade: websocket\r\n'
            'Connection: Upgrade\r\n'
            'Sec-WebSocket-Accept: %s\r\n\r\n' % accept).encode('ascii'))

        def send_event(obj):
            conn.sendall(vl.encode_frame(
                json.dumps(obj).encode('utf-8'), opcode=1))

        def read_event():
            fin, opcode, payload = vl.read_frame(read_exact)
            if opcode == 8:
                return None
            return json.loads(payload.decode('utf-8'))

        send_event({'type': 'session.created',
                    'session': {'id': 'sess_mock_1'}})
        # Expect: session.update, append, commit, response.create.
        for _ in range(4):
            ev = read_event()
            if ev is None:
                return
            self.received.append(ev)
            if ev['type'] == 'session.update':
                send_event({'type': 'session.updated',
                            'session': {'id': 'sess_mock_1'}})
        pcm = b'\x10\x00\x20\x00'
        send_event({'type': 'response.output_audio_transcript.delta',
                    'delta': 'Voice test '})
        send_event({'type': 'response.output_audio.delta',
                    'delta': base64.b64encode(pcm).decode('ascii')})
        send_event({'type': 'response.output_audio_transcript.delta',
                    'delta': 'working.'})
        send_event({'type': 'response.done', 'response': {'id': 'r1'}})
        # Drain until the client closes.
        try:
            while read_event() is not None:
                pass
        except Exception:
            pass
        conn.close()


class LiveExchangeTests(unittest.TestCase):
    def test_full_exchange_against_mock_server(self):
        server = MockRealtimeServer()
        server.start()
        url = 'ws://127.0.0.1:%d/v1/realtime' % server.port
        session = vl.VoiceLiveSession(
            'test-key', base_url=url, timeout=10)
        created = session.start()
        self.assertEqual(created.event_type, 'session.created')
        self.assertEqual(session.session_id, 'sess_mock_1')
        session.configure()
        pcm_in = bytes(range(256)) * 10  # 2560 bytes -> one append chunk
        sent = session.push_audio(pcm_in)
        self.assertEqual(sent, len(pcm_in))
        session.commit_audio()
        session.create_response()
        result = session.collect_response()
        session.stop()
        server.join(timeout=10)

        self.assertIsNone(server.failure)
        self.assertTrue(result['done'])
        self.assertEqual(result['transcript'], 'Voice test working.')
        self.assertEqual(result['audio'], b'\x10\x00\x20\x00')
        types = [e['type'] for e in server.received]
        self.assertEqual(types, ['session.update',
                                 'input_audio_buffer.append',
                                 'input_audio_buffer.commit',
                                 'response.create'])
        update = server.received[0]
        self.assertEqual(update['session']['model'], vl.MODEL_DEFAULT)
        append = server.received[1]
        self.assertEqual(base64.b64decode(append['audio']), pcm_in)

    def test_push_audio_chunking(self):
        sent = []

        class FakeTransport:
            def send_json(self, obj):
                sent.append(obj)

            def close(self):
                pass

        session = vl.VoiceLiveSession('k', transport=FakeTransport())
        n = session.push_audio(b'\x00' * 10000, chunk_bytes=4800)
        self.assertEqual(n, 10000)
        self.assertEqual(len(sent), 3)  # 4800 + 4800 + 400
        self.assertTrue(all(e['type'] == 'input_audio_buffer.append'
                            for e in sent))
        self.assertEqual(session.push_audio(b''), 0)

    def test_clean_close(self):
        closed = []

        class FakeTransport:
            def send_json(self, obj):
                pass

            def close(self):
                closed.append(True)

        session = vl.VoiceLiveSession('k', transport=FakeTransport())
        session.stop()
        session.stop()  # idempotent
        self.assertEqual(len(closed), 1)


if __name__ == '__main__':
    unittest.main()
