"""Scaffold templates for forged tools.

Tokens (__SERVER_NAME__, __TOOL_NAME__, __PURPOSE_JSON__,
__PURPOSE_TEXT__) are replaced by scaffold.py. __PURPOSE_JSON__ is a
JSON string literal (quotes included) so any purpose text is safe to
embed; __PURPOSE_TEXT__ is single-line plain text for docstrings.
"""

MCP_SERVER = '''#!/usr/bin/env python3
"""Forged MCP server: __SERVER_NAME__.

Purpose: __PURPOSE_TEXT__

Built with Otto's Tool Forge as a standalone stdio MCP server
(stdlib only). Declared capabilities are in spec.json beside this
file; the forge sandbox verified this server before activation.
"""
import json
import sys

PURPOSE = __PURPOSE_JSON__

# === TOOL IMPLEMENTATION (edit below) ==============================
# Each tool is a function taking the arguments dict and returning a
# text string (or a JSON-serialisable object). Register every tool
# in TOOLS with a name, a description and an inputSchema.


def _stub(args):
    return ('stub from forged tool __TOOL_NAME__ -- purpose: '
            + PURPOSE)


TOOLS = [
    {'name': '__TOOL_NAME__',
     'description': PURPOSE,
     'inputSchema': {'type': 'object',
                     'properties': {
                         'message': {'type': 'string'}}},
     'handler': _stub},
]

# === END TOOL IMPLEMENTATION =======================================


def _result(mid, payload):
    return {'jsonrpc': '2.0', 'id': mid, 'result': payload}


def _text_result(text, is_error=False):
    if not isinstance(text, str):
        text = json.dumps(text)
    return {'content': [{'type': 'text', 'text': text}],
            'isError': is_error}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get('method')
        mid = msg.get('id')
        out = None
        if method == 'initialize':
            out = _result(mid, {
                'protocolVersion': '2024-11-05',
                'capabilities': {},
                'serverInfo': {'name': '__SERVER_NAME__',
                               'version': '1.0'}})
        elif method == 'tools/list':
            out = _result(mid, {'tools': [
                {'name': t['name'], 'description': t['description'],
                 'inputSchema': t['inputSchema']} for t in TOOLS]})
        elif method == 'tools/call':
            params = msg.get('params') or {}
            tname = params.get('name')
            targs = params.get('arguments') or {}
            tool = None
            for t in TOOLS:
                if t['name'] == tname:
                    tool = t
                    break
            if tool is None:
                out = _result(mid, _text_result(
                    'unknown tool: ' + str(tname), True))
            else:
                try:
                    out = _result(mid, _text_result(
                        tool['handler'](targs)))
                except Exception as e:
                    out = _result(mid, _text_result(
                        'tool error: %s' % e, True))
        elif method == 'ping':
            out = _result(mid, {})
        elif mid is not None:
            out = {'jsonrpc': '2.0', 'id': mid,
                   'error': {'code': -32601,
                             'message': 'method not found: '
                                        + str(method)}}
        if out is not None:
            sys.stdout.write(json.dumps(out) + chr(10))
            sys.stdout.flush()


if __name__ == '__main__':
    main()
'''

MCP_TEST = '''"""Generated tests for this forged MCP server: protocol-level.

Spawns server.py as a subprocess and checks initialize, tools/list
and one real tools/call (the smoke call from spec.json).
"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SERVER = os.path.join(ROOT, 'server.py')
with open(os.path.join(ROOT, 'spec.json')) as f:
    SPEC = json.load(f)


def run_session(messages):
    env = dict(os.environ)
    if 'FORGE_SANDBOX_GUARD' in env:
        env['FORGE_SANDBOX_GUARD'] = 'full'
    proc = subprocess.Popen(
        [sys.executable, SERVER], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        cwd=ROOT, env=env)
    try:
        blob = ''.join(json.dumps(m) + chr(10) for m in messages)
        out, _ = proc.communicate(blob, timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    replies = []
    for line in out.splitlines():
        line = line.strip()
        if line:
            replies.append(json.loads(line))
    return replies


class ForgedServerTests(unittest.TestCase):
    def test_initialize_and_tools_list(self):
        replies = run_session([
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2024-11-05',
                        'capabilities': {},
                        'clientInfo': {'name': 'forge-test',
                                       'version': '0'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list',
             'params': {}},
        ])
        by_id = {r.get('id'): r for r in replies}
        self.assertIn(1, by_id)
        self.assertIn(2, by_id)
        tools = by_id[2]['result']['tools']
        names = [t['name'] for t in tools]
        self.assertIn(SPEC['smoke']['tool'], names)

    def test_smoke_call(self):
        smoke = SPEC['smoke']
        replies = run_session([
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2024-11-05',
                        'capabilities': {},
                        'clientInfo': {'name': 'forge-test',
                                       'version': '0'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
             'params': {'name': smoke['tool'],
                        'arguments': smoke.get('args') or {}}},
        ])
        by_id = {r.get('id'): r for r in replies}
        self.assertIn(2, by_id)
        result = by_id[2]['result']
        self.assertFalse(result.get('isError'),
                         'smoke call errored: %r' % (result,))
        text = ''.join(b.get('text', '')
                       for b in result.get('content') or [])
        self.assertTrue(text.strip(), 'smoke call returned no text')


if __name__ == '__main__':
    unittest.main()
'''

MODULE_TOOL = '''"""Forged tool module: __TOOL_NAME__.

Purpose: __PURPOSE_TEXT__

Follows Otto's native tool interface: TOOL_DEF is an OpenAI-format
function definition and run(args) returns a result dict.
"""

TOOL_DEF = {
    'type': 'function',
    'function': {
        'name': '__TOOL_NAME__',
        'description': __PURPOSE_JSON__,
        'parameters': {'type': 'object',
                       'properties': {
                           'message': {'type': 'string'}}},
    },
}


def run(args):
    args = args or {}
    return {'ok': True,
            'output': 'stub from forged tool __TOOL_NAME__: '
                      + str(args.get('message', ''))}
'''

MODULE_TEST = '''"""Generated tests for this forged tool module."""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load_tool():
    path = os.path.join(ROOT, 'tool.py')
    spec = importlib.util.spec_from_file_location('forged_tool', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ForgedModuleTests(unittest.TestCase):
    def test_def_shape(self):
        mod = load_tool()
        fn = mod.TOOL_DEF['function']
        self.assertEqual(fn['name'], '__TOOL_NAME__')
        self.assertEqual(fn['parameters']['type'], 'object')

    def test_run_returns_ok_dict(self):
        mod = load_tool()
        out = mod.run({'message': 'hello'})
        self.assertIsInstance(out, dict)
        self.assertTrue(out.get('ok'))


if __name__ == '__main__':
    unittest.main()
'''
