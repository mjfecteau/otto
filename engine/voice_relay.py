"""Opt-in, bounded push-to-talk relay. No tools, chat history or audio storage."""
import base64
import binascii
import threading
import time
import configuration
import voice_live

MAX_SECONDS = 15
MAX_AUDIO = MAX_SECONDS * 24000 * 2
MAX_BODY = 1000000
_SLOT = threading.BoundedSemaphore(1)

def settings(root):
    cfg = configuration.load(root).get('voice', {})
    return cfg if isinstance(cfg, dict) else {}

def status(root):
    cfg = settings(root)
    return {'ok': True, 'enabled': cfg.get('enabled') is True,
            'key_configured': bool(voice_live.resolve_api_key(root)),
            'model': cfg.get('model') or 'gpt-realtime-2.1',
            'max_seconds': MAX_SECONDS, 'browser_relay': 'push-to-talk',
            'note': 'Audio is sent to OpenAI only after Send. API charges apply. No file or desktop actions are available in voice mode.'}

def turn(root, body, session_factory=None):
    cfg = settings(root)
    if cfg.get('enabled') is not True:
        return {'ok': False, 'error': 'Voice is disabled. Enable it in your private configuration first.'}
    if not isinstance(body, dict) or body.get('consent') is not True:
        return {'ok': False, 'error': 'Confirm sending this recording to OpenAI.'}
    encoded = body.get('audio')
    if not isinstance(encoded, str) or len(encoded) > MAX_BODY:
        return {'ok': False, 'error': 'Record no more than 15 seconds.'}
    try:
        audio = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return {'ok': False, 'error': 'Invalid recording format.'}
    if not 4800 <= len(audio) <= MAX_AUDIO or len(audio) % 2:
        return {'ok': False, 'error': 'Use a 0.1–15 second mono PCM16 recording at 24 kHz.'}
    key = voice_live.resolve_api_key(root)
    if not key:
        return {'ok': False, 'error': 'An OpenAI API key is not configured on the engine.'}
    if not _SLOT.acquire(blocking=False):
        return {'ok': False, 'error': 'Another voice turn is running. Please wait.'}
    session = None
    timer = None
    try:
        session = (session_factory or voice_live.VoiceLiveSession)(key, model=cfg.get('model') or 'gpt-realtime-2.1',
            instructions='You are Otto. Answer briefly. You cannot inspect files, execute actions or verify live facts in this voice session. Say when a request needs the text workspace.', timeout=15)
        # A wall-clock ceiling also closes a provider that sends events indefinitely.
        timer = threading.Timer(45, session.stop); timer.daemon = True; timer.start()
        session.start(); session.configure(); session.push_audio(audio)
        session.commit_audio(); session.create_response()
        reply = session.collect_response(max_events=300)
        output = reply.get('audio', b'')
        if not reply.get('done') or len(output) > 4000000:
            return {'ok': False, 'error': 'The voice response did not complete within its limits.'}
        return {'ok': True, 'transcript': str(reply.get('transcript', ''))[:24000],
                'input_transcript': str(reply.get('input_transcript', ''))[:24000],
                'audio': base64.b64encode(output).decode('ascii'), 'sample_rate': 24000}
    except Exception:
        # Provider exception text can include account or credential information.
        return {'ok': False, 'error': 'Voice provider unavailable. Check your model access and connection; no response was verified.'}
    finally:
        if timer: timer.cancel()
        if session: session.stop()
        _SLOT.release()
