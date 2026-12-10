"""Server-side OpenAI Realtime transport; no file/desktop actions.

Model access is account-dependent. Tests use synthetic transports; historical
staging observations are not proof for a new installation. See voice_relay.py
for the bounded opt-in browser workflow.
"""

import trust_store
trust_store.configure()

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

MODEL_DEFAULT = 'gpt-realtime-2.1'
REALTIME_BASE = 'wss://api.openai.com/v1/realtime'
SAMPLE_RATE = 24000  # Realtime PCM audio is 24 kHz, 16-bit, mono.
DEFAULT_VOICE = 'alloy'
DEFAULT_INSTRUCTIONS = (
    'You are Otto, the personal agent of Matthew Fecteau. Answer '
    'briefly and plainly, in a natural speaking voice. If you do not '
    'know something, say so rather than guessing.'
)

# Event kinds surfaced to callers.
KIND_SESSION = 'session'
KIND_TRANSCRIPT = 'transcript'            # assistant transcript delta
KIND_TRANSCRIPT_DONE = 'transcript_done'  # assistant transcript final
KIND_INPUT_TRANSCRIPT = 'input_transcript'
KIND_AUDIO = 'audio'                      # assistant audio delta (PCM)
KIND_ERROR = 'error'
KIND_DONE = 'done'
KIND_RAW = 'raw'


class VoiceError(Exception):
    """Any realtime transport or API failure, with the server's words."""


@dataclass
class VoiceEvent:
    kind: str
    event_type: str = ''
    text: str = ''
    audio: bytes = b''
    raw: dict = field(default_factory=dict)


# ------------------------------------------------------------ websocket --

def websocket_accept(key):
    """Sec-WebSocket-Accept value for a client's Sec-WebSocket-Key."""
    magic = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
    digest = hashlib.sha1((key + magic).encode('ascii')).digest()
    return base64.b64encode(digest).decode('ascii')


def encode_frame(payload, opcode=1, fin=True, mask_key=None):
    """One websocket frame. Clients MUST mask (RFC 6455 section 5.3);
    pass a 4-byte mask_key for client frames, None for server frames."""
    first = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    mask_bit = 0x80 if mask_key is not None else 0x00
    if length < 126:
        header = struct.pack('!BB', first, mask_bit | length)
    elif length <= 0xFFFF:
        header = struct.pack('!BBH', first, mask_bit | 126, length)
    else:
        header = struct.pack('!BBQ', first, mask_bit | 127, length)
    if mask_key is None:
        return header + payload
    if len(mask_key) != 4:
        raise ValueError('mask_key must be exactly 4 bytes')
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return header + mask_key + masked


def read_frame(read_exact):
    """Read one frame via read_exact(n) -> bytes. Returns (fin, opcode,
    payload) with any masking already undone."""
    head = read_exact(2)
    if len(head) < 2:
        raise VoiceError('websocket closed mid-frame')
    fin = bool(head[0] & 0x80)
    opcode = head[0] & 0x0F
    masked = bool(head[1] & 0x80)
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack('!H', read_exact(2))[0]
    elif length == 127:
        length = struct.unpack('!Q', read_exact(8))[0]
    if length > 4000000: raise VoiceError('websocket frame exceeds limit')
    mask_key = read_exact(4) if masked else None
    payload = read_exact(length) if length else b''
    if mask_key is not None:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return fin, opcode, payload


class WebSocketConnection:
    """Minimal blocking websocket client (text/binary, ping/pong,
    close). One connection, one thread at a time."""

    def __init__(self, url, headers=None, timeout=60):
        self.url = url
        self.headers = dict(headers or {})
        self.timeout = timeout
        self._sock = None
        self._buf = bytearray()
        self._frag_opcode = None
        self._frag_payload = bytearray()

    # -- plumbing ------------------------------------------------------
    def _fill(self, need):
        while len(self._buf) < need:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise VoiceError('websocket closed by peer')
            self._buf.extend(chunk)

    def _read_exact(self, n):
        if n == 0:
            return b''
        self._fill(n)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_until(self, marker, limit=65536):
        while True:
            idx = self._buf.find(marker)
            if idx >= 0:
                end = idx + len(marker)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if len(self._buf) > limit:
                raise VoiceError('websocket handshake response too large')
            chunk = self._sock.recv(4096)
            if not chunk:
                raise VoiceError('websocket closed during handshake')
            self._buf.extend(chunk)

    # -- lifecycle -----------------------------------------------------
    def connect(self):
        parts = urlsplit(self.url)
        if parts.scheme not in ('ws', 'wss'):
            raise VoiceError('unsupported websocket scheme: %r' % parts.scheme)
        host = parts.hostname
        port = parts.port or (443 if parts.scheme == 'wss' else 80)
        path = parts.path or '/'
        if parts.query:
            path += '?' + parts.query
        raw = socket.create_connection((host, port), timeout=self.timeout)
        if parts.scheme == 'wss':
            ctx = ssl.create_default_context()
            self._sock = ctx.wrap_socket(raw, server_hostname=host)
        else:
            self._sock = raw
        self._sock.settimeout(self.timeout)
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        lines = [
            'GET %s HTTP/1.1' % path,
            'Host: %s' % (host if port in (80, 443) else '%s:%d' % (host, port)),
            'Upgrade: websocket',
            'Connection: Upgrade',
            'Sec-WebSocket-Key: %s' % key,
            'Sec-WebSocket-Version: 13',
        ]
        for name, value in self.headers.items():
            lines.append('%s: %s' % (name, value))
        lines.append('')
        lines.append('')
        self._sock.sendall('\r\n'.join(lines).encode('ascii'))
        head = self._read_until(b'\r\n\r\n').decode('iso-8859-1')
        status_line = head.split('\r\n', 1)[0]
        if ' 101 ' not in status_line + ' ':
            body = bytes(self._buf).decode('utf-8', errors='replace')
            raise VoiceError('websocket upgrade refused: %s %s'
                             % (status_line.strip(), body[:300]))
        if websocket_accept(key) not in head:
            raise VoiceError('websocket upgrade missing Sec-WebSocket-Accept')
        return self

    # -- frames --------------------------------------------------------
    def send_text(self, text):
        if self._sock is None:
            raise VoiceError('websocket is not connected')
        frame = encode_frame(text.encode('utf-8'), opcode=1,
                             mask_key=os.urandom(4))
        self._sock.sendall(frame)

    def send_json(self, obj):
        self.send_text(json.dumps(obj))

    def send_pong(self, payload=b''):
        frame = encode_frame(payload, opcode=10, mask_key=os.urandom(4))
        self._sock.sendall(frame)

    def recv_message(self):
        """Next complete message as (opcode, payload bytes), or None on
        a clean close frame. Pings are answered in-line."""
        while True:
            fin, opcode, payload = read_frame(self._read_exact)
            if opcode == 9:  # ping
                self.send_pong(payload)
                continue
            if opcode == 10:  # pong: ignore
                continue
            if opcode == 8:  # close
                return None
            if self._frag_opcode is None:
                self._frag_opcode = opcode
                self._frag_payload = bytearray(payload)
            else:
                self._frag_payload.extend(payload)
            if fin:
                out = (self._frag_opcode, bytes(self._frag_payload))
                self._frag_opcode = None
                self._frag_payload = bytearray()
                return out

    def close(self):
        if self._sock is None:
            return
        try:
            frame = encode_frame(b'', opcode=8, mask_key=os.urandom(4))
            self._sock.sendall(frame)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        self._sock = None


# --------------------------------------------------------------- events --

def normalize_event(event):
    """Map one raw Realtime API event (dict) to a VoiceEvent."""
    etype = event.get('type', '')
    if etype == 'error':
        err = event.get('error') or {}
        text = err.get('message') or json.dumps(err)[:300]
        return VoiceEvent(KIND_ERROR, etype, text=text, raw=event)
    if etype.startswith('session.'):
        return VoiceEvent(KIND_SESSION, etype, raw=event)
    if etype == 'response.done':
        return VoiceEvent(KIND_DONE, etype, raw=event)
    if etype in ('response.output_audio.delta', 'response.audio.delta'):
        try:
            audio = base64.b64decode(event.get('delta') or '')
        except Exception:
            audio = b''
        return VoiceEvent(KIND_AUDIO, etype, audio=audio, raw=event)
    if etype in ('response.output_audio_transcript.delta',
                'response.audio_transcript.delta'):
        return VoiceEvent(KIND_TRANSCRIPT, etype,
                          text=event.get('delta') or '', raw=event)
    if etype in ('response.output_audio_transcript.done',
                'response.audio_transcript.done'):
        return VoiceEvent(KIND_TRANSCRIPT_DONE, etype,
                          text=event.get('transcript') or '', raw=event)
    if etype == 'conversation.item.input_audio_transcription.completed':
        return VoiceEvent(KIND_INPUT_TRANSCRIPT, etype,
                          text=event.get('transcript') or '', raw=event)
    return VoiceEvent(KIND_RAW, etype, raw=event)


def session_config(model=MODEL_DEFAULT, voice=DEFAULT_VOICE,
                   instructions=DEFAULT_INSTRUCTIONS):
    """The session.update event for an audio-in/audio-out session.

    Manual turn control (turn_detection: None) because Otto's first
    surface is push-to-talk: the caller decides when an utterance is
    complete and commits it explicitly."""
    return {
        'type': 'session.update',
        'session': {
            'type': 'realtime',
            'model': model,
            'instructions': instructions,
            'output_modalities': ['audio'],
            'audio': {
                'input': {
                    'format': {'type': 'audio/pcm', 'rate': SAMPLE_RATE},
                    'transcription': {'model': 'whisper-1'},
                    'turn_detection': None,
                },
                'output': {
                    'format': {'type': 'audio/pcm', 'rate': SAMPLE_RATE},
                    'voice': voice,
                },
            },
        },
    }


# -------------------------------------------------------------- session --

class VoiceLiveSession:
    """One realtime conversation with the live model.

    Typical use:
        s = VoiceLiveSession(api_key)
        s.start()                 # connects, waits for session.created
        s.configure()             # sends session.update
        s.push_audio(pcm_bytes)   # one or more calls
        s.commit_audio()
        s.create_response()
        result = s.collect_response()
        s.stop()
    """

    def __init__(self, api_key, model=MODEL_DEFAULT, voice=DEFAULT_VOICE,
                 instructions=DEFAULT_INSTRUCTIONS, base_url=REALTIME_BASE,
                 beta=False, timeout=60, transport=None, on_event=None):
        if not api_key:
            raise VoiceError('no API key available for the realtime session')
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.instructions = instructions
        self.base_url = base_url
        self.beta = beta
        self.timeout = timeout
        self._transport = transport
        self.on_event = on_event
        self.session_id = None
        self._started = False

    # -- transport -----------------------------------------------------
    def _connect(self):
        url = self.base_url
        sep = '&' if '?' in url else '?'
        url = '%s%smodel=%s' % (url, sep, self.model)
        headers = {'Authorization': 'Bearer ' + self.api_key}
        if self.beta:
            headers['OpenAI-Beta'] = 'realtime=v1'
        conn = WebSocketConnection(url, headers=headers,
                                   timeout=self.timeout)
        conn.connect()
        return conn

    def _send(self, obj):
        if self._transport is None:
            raise VoiceError('realtime session is not started')
        self._transport.send_json(obj)

    def _next_event(self, timeout=None):
        if timeout is not None and hasattr(self._transport, 'timeout'):
            pass  # blocking transport already carries the session timeout
        msg = self._transport.recv_message()
        if msg is None:
            raise VoiceError('realtime websocket closed by the server')
        opcode, payload = msg
        try:
            event = json.loads(payload.decode('utf-8'))
        except (ValueError, UnicodeDecodeError) as e:
            raise VoiceError('non-JSON realtime message: %s' % e)
        vevent = normalize_event(event)
        if self.on_event is not None:
            self.on_event(vevent)
        return vevent

    # -- lifecycle -----------------------------------------------------
    def start(self):
        """Connect and wait for session.created. Returns that event."""
        if self._transport is None:
            self._transport = self._connect()
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            vevent = self._next_event()
            if vevent.event_type == 'session.created':
                session = vevent.raw.get('session') or {}
                self.session_id = session.get('id')
                self._started = True
                return vevent
            if vevent.kind == KIND_ERROR:
                raise VoiceError('realtime session failed: %s' % vevent.text)
        raise VoiceError('timed out waiting for session.created')

    def configure(self):
        """Send this session's session.update event."""
        if not self._started:
            raise VoiceError('call start() before configure()')
        self._send(session_config(self.model, self.voice,
                                  self.instructions))

    def stop(self):
        if self._transport is not None:
            try:
                self._transport.close()
            except Exception:
                pass
            self._transport = None
        self._started = False

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()
        return False

    # -- conversation --------------------------------------------------
    def push_audio(self, pcm_bytes, chunk_bytes=4800):
        """Append PCM16/24kHz audio to the input buffer, in chunks
        (4800 bytes = 100 ms). Empty input is a no-op."""
        if not pcm_bytes:
            return 0
        sent = 0
        for off in range(0, len(pcm_bytes), chunk_bytes):
            chunk = pcm_bytes[off:off + chunk_bytes]
            self._send({
                'type': 'input_audio_buffer.append',
                'audio': base64.b64encode(chunk).decode('ascii'),
            })
            sent += len(chunk)
        return sent

    def commit_audio(self):
        self._send({'type': 'input_audio_buffer.commit'})

    def create_response(self):
        self._send({'type': 'response.create', 'response': {}})

    def iter_events(self, max_events=200):
        """Yield VoiceEvents until response.done (inclusive), an error
        event (raised as VoiceError), or max_events is reached."""
        for _ in range(max_events):
            vevent = self._next_event()
            yield vevent
            if vevent.kind == KIND_ERROR:
                raise VoiceError('realtime API error: %s' % vevent.text)
            if vevent.kind == KIND_DONE:
                return

    def collect_response(self, max_events=300):
        """Drain one response. Returns a dict with the assistant
        transcript, the input transcript (if the API provides one),
        the raw PCM audio bytes, and the list of raw event types."""
        transcript = []
        transcript_final = []
        input_transcript = []
        audio = bytearray()
        types = []
        done = False
        for vevent in self.iter_events(max_events=max_events):
            types.append(vevent.event_type)
            if vevent.kind == KIND_TRANSCRIPT:
                transcript.append(vevent.text)
            elif vevent.kind == KIND_TRANSCRIPT_DONE:
                transcript_final.append(vevent.text)
            elif vevent.kind == KIND_INPUT_TRANSCRIPT:
                input_transcript.append(vevent.text)
            elif vevent.kind == KIND_AUDIO:
                audio.extend(vevent.audio)
                if len(audio) > 4000000: raise VoiceError('response audio exceeds limit')
            elif vevent.kind == KIND_DONE:
                done = True
        return {
            'transcript': ''.join(transcript_final) or ''.join(transcript),
            'transcript_deltas': ''.join(transcript),
            'input_transcript': ''.join(input_transcript),
            'audio': bytes(audio),
            'audio_bytes': len(audio),
            'event_types': types,
            'done': done,
        }


# ---------------------------------------------------------------- misc --

def resolve_api_key(root=None):
    """Frontier key resolution mirroring brains.load_api_key: the
    OPENAI_API_KEY environment variable wins; otherwise the .openai-key
    file next to this module (or under root, when given). Returns ''
    when no key is available. The value is never logged here."""
    env = os.environ.get('OPENAI_API_KEY', '')
    if env:
        return env
    base = root or str(__import__('runtime_paths').data_root())
    try:
        with open(os.path.join(base, '.openai-key'), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ''


def status(root=None):
    from voice_relay import status as relay_status
    return relay_status(root or str(__import__('runtime_paths').data_root()))
