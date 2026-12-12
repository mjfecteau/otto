"""Bounded retries for inference HTTP requests, never for tool execution."""
import http.client
import json
import socket
import time
import urllib.error
import urllib.request

class TransportError(Exception):
    def __init__(self, detail, kind='connection', attempts=1):
        super().__init__(detail)
        self.kind = kind
        self.attempts = attempts

def request_json(url, payload, headers, timeout=120, on_retry=None):
    deadline = time.monotonic() + min(float(timeout), 120)
    data = json.dumps(payload).encode('utf-8')
    for attempt in range(1, 4):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TransportError('The model request deadline was exceeded.', attempts=attempt-1)
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=min(remaining, 90)) as response:
                return json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            # No retries for bad requests, missing models, or authentication/permission errors.
            try:body = exc.read(1000).decode('utf-8', errors='replace')
            finally:exc.close()
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                kind = 'missing_model' if exc.code == 404 else 'configuration'
                raise TransportError('HTTP %s: %s' % (exc.code, body[:300]), kind, attempt) from exc
            detail = 'HTTP %s from model service' % exc.code
            try:
                delay = min(max(float(exc.headers.get('Retry-After', '0')), 0), 3)
            except (ValueError, AttributeError):
                delay = 0
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, socket.timeout, TimeoutError, OSError) as exc:
            detail = '%s: %s' % (type(exc).__name__, exc)
            delay = 0
        except (ValueError, UnicodeError) as exc:
            raise TransportError('The model returned an invalid response.', 'response', attempt) from exc
        if attempt == 3 or deadline - time.monotonic() <= 0:
            raise TransportError(detail, attempts=attempt)
        if on_retry:
            on_retry(attempt + 1, detail)
        time.sleep(min(max(delay, 0.5 * attempt), max(0, deadline-time.monotonic())))

def user_error(error):
    kind = getattr(error, 'kind', 'connection')
    if kind == 'missing_model':
        return 'Otto’s selected model is unavailable. Check the Local model setting or restore that model, then retry.'
    if kind == 'configuration':
        return 'The model service rejected this request. Check its configuration and access settings, then retry.'
    if kind == 'response':
        return 'The model service returned an unreadable response. Otto could not complete this request.'
    return ('Otto could not reconnect to the model service, so this request is incomplete. '
            'Please try again when the service is available. Any earlier file changes remain in the Changes panel.')
