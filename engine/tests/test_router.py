"""Router (task-class routing map) + claim-check for tool/browser
actions. Scripted brains only; the classifier's network methods are
monkeypatched where a test needs them."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import changes
import router
import tools


def call(name, args, cid=None):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}


def message(*calls, text=None):
    return {"role": "assistant", "content": text, "tool_calls": list(calls)} if calls else {"role": "assistant", "content": text or "Done."}


class ScriptBrain:
    def __init__(self, responses=(), name='local', enabled=True):
        self.responses = list(responses)
        self.name = name; self.model = name + '-model'; self.model_hard = 'hard-model'
        self.enabled = enabled; self.calls = []

    def chat(self, messages, defs, cancel=None):
        self.calls.append((copy.deepcopy(messages), defs))
        response = self.responses.pop(0) if self.responses else message(text='Done.')
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


class Gate:
    def __init__(self, decision=True):
        self.decision = decision; self.asked = []
    def ask(self, *args):
        self.asked.append(args)
        return self.decision


class Log:
    def __init__(self): self.lines = []
    def log(self, s): self.lines.append(s)


def fake_def(name, props=None):
    return {"type": "function", "function": {
        "name": name, "description": "fake %s" % name,
        "parameters": {"type": "object",
                       "properties": props or {}, "required": []}}}


class LoopBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='otto-router-test-', dir=Path(__file__).resolve().parents[1])
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(changes, 'ROOT', str(self.root)); self.root_patch.start()
        changes._session = {'stamp': None, 'records': []}
        self.state = agent.RunState(); self.gate = Gate(); self.log = Log()
        self.args = SimpleNamespace(tag='routine', model=None, brain=None)

    def tearDown(self):
        changes._session = {'stamp': None, 'records': []}
        self.root_patch.stop(); self.tmp.cleanup()

    def run_task(self, responses, task='Do the task.', cap=10, tool_filter=None):
        local = ScriptBrain(responses); fb = ScriptBrain((), 'frontier', False)
        bstate = dict(brain=local, name='local', escalated=False, timeout_noted=False)
        messages = [{'role': 'system', 'content': 'Test safely.'},
                    {'role': 'user', 'content': task}]
        final = agent.run_loop(messages, self.state, bstate,
                               dict(local=local, frontier=fb),
                               self.args, self.gate, self.log, cap, True, 1,
                               tool_filter=tool_filter)
        return final, messages, local

    def notes(self, messages):
        return [m.get('content', '') for m in messages if m['role'] == 'user']


class RouterUnitTests(unittest.TestCase):
    NAMES = {'read_file', 'write_file', 'run_shell', 'repo_search',
             'browser_open', 'browser_type', 'generate_image',
             'forge_scaffold', 'send_message', 'update_plan',
             'stocks__get_quote', 'fetcher__fetch'}

    def test_live_data_set_excludes_shell_and_files(self):
        allowed = router.tool_set_for('live-data', self.NAMES)
        self.assertIn('stocks__get_quote', allowed)
        self.assertIn('fetcher__fetch', allowed)
        self.assertIn('browser_open', allowed)
        self.assertIn('update_plan', allowed)
        self.assertNotIn('run_shell', allowed)
        self.assertNotIn('write_file', allowed)
        self.assertNotIn('send_message', allowed)

    def test_conversation_and_memory_get_no_tools(self):
        for cls in ('conversation', 'memory-fact'):
            self.assertEqual(router.tool_set_for(cls, self.NAMES),
                             {'update_plan'})

    def test_file_task_set(self):
        allowed = router.tool_set_for('file-task', self.NAMES)
        self.assertIn('write_file', allowed)
        self.assertIn('read_file', allowed)
        self.assertNotIn('run_shell', allowed)
        self.assertNotIn('stocks__get_quote', allowed)

    def test_unknown_class_means_no_narrowing(self):
        self.assertIsNone(router.tool_set_for(None, self.NAMES))
        self.assertIsNone(router.tool_set_for('nonsense', self.NAMES))

    def test_pick_brain_private_never_routes_out(self):
        cfg = {'routing': {'terra_light': True, 'default': 'local'}}
        brains = {'frontier': SimpleNamespace(enabled=True),
                  'local': SimpleNamespace(enabled=True)}
        name, _why = agent.pick_brain(cfg, brains, 'routine', None,
                                      task_class='private')
        self.assertEqual(name, 'local')
        name, _why = agent.pick_brain(cfg, brains, 'hard', None,
                                      task_class='private')
        self.assertEqual(name, 'local')

    def test_pick_brain_live_data_frontier_then_local_fallback(self):
        cfg = {'routing': {'terra_light': True, 'default': 'local'}}
        on = {'frontier': SimpleNamespace(enabled=True),
              'local': SimpleNamespace(enabled=True)}
        name, _ = agent.pick_brain(cfg, on, 'routine', None,
                                   task_class='live-data')
        self.assertEqual(name, 'frontier')
        off = {'frontier': SimpleNamespace(enabled=False),
               'local': SimpleNamespace(enabled=True)}
        name, _ = agent.pick_brain(cfg, off, 'routine', None,
                                   task_class='live-data')
        self.assertEqual(name, 'local')

    def test_pick_brain_legacy_behaviour_without_class(self):
        cfg = {'routing': {'policy': 'legacy', 'terra_light': True, 'default': 'local'}}
        brains = {'frontier': SimpleNamespace(enabled=True),
                  'local': SimpleNamespace(enabled=True)}
        name, why = agent.pick_brain(cfg, brains, 'routine', None)
        self.assertEqual(name, 'frontier')
        self.assertIn('terra', why)

    def test_classify_disabled_by_config(self):
        cfg = {'routing': {'router': False}}
        self.assertEqual(router.classify('what is the price of AAPL', cfg),
                         (None, 'disabled', 0.0))

    def test_classify_falls_back_to_second_method(self):
        cfg = {'routing': {'router': True, 'router_method': 'embedding'},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          side_effect=RuntimeError('ollama down')):
            with patch.object(router, 'llm_classify',
                              return_value=('live-data', 1.0)):
                self.assertEqual(router.classify('price of AAPL?', cfg),
                                 ('live-data', 'llm', 1.0))

    def test_privacy_screen_overrides_llm(self):
        cfg = {'routing': {'router': True, 'router_method': 'hybrid'},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          return_value=('private', 0.73, 0.19)):
            with patch.object(router, 'llm_classify',
                              return_value=('live-data', 1.0)):
                cls, method, _score = router.classify(
                    'count names in the sealed folder', cfg)
                self.assertEqual(cls, 'private')
                self.assertIn('privscreen', method)

    def test_weak_private_vote_does_not_override(self):
        cfg = {'routing': {'router': True, 'router_method': 'hybrid'},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          return_value=('private', 0.59, 0.09)):
            with patch.object(router, 'llm_classify',
                              return_value=('file-task', 1.0)):
                cls, method, _score = router.classify(
                    'draft a letter to my landlord about the leak', cfg)
                self.assertEqual(cls, 'file-task')
                self.assertEqual(method, 'llm')

    def test_classify_total_failure_means_no_routing(self):
        cfg = {'routing': {'router': True},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          side_effect=RuntimeError('x')):
            with patch.object(router, 'llm_classify',
                              side_effect=RuntimeError('y')):
                cls, method, _score = router.classify('anything', cfg)
                self.assertIsNone(cls)
                self.assertEqual(method, 'failed')


class NarrowDataToolsTests(unittest.TestCase):
    def _defs(self):
        defs = []
        servers = {
            'stocks': [('get_quote', 'Get a stock quote and current market price for a ticker symbol')],
            'arxiv': [('search_papers', 'Search academic papers and preprints')],
            'weather': [('get_forecast', 'Weather forecast for a location')],
            'maps': [('geocode', 'Geocode an address to coordinates')],
            'books': [('search_books', 'Search books by title or author')],
            'crypto': [('get_price', 'Cryptocurrency prices and market data')],
            'sports': [('get_scores', 'Live sports scores and fixtures')],
            'time': [('get_time', 'Current time in a timezone')],
        }
        for server, tools_ in servers.items():
            for tname, desc in tools_:
                defs.append({'type': 'function', 'function': {
                    'name': '%s__%s' % (server, tname),
                    'description': desc,
                    'parameters': {'type': 'object', 'properties': {},
                                   'required': []}}})
        return defs

    def test_trim_keeps_relevant_servers_and_drops_the_rest(self):
        defs = self._defs()
        allowed = {d['function']['name'] for d in defs} | {'update_plan'}

        def fake_embed(text):
            if 'AAPL' in text:
                return [1.0, 0.0]
            if 'stock' in text or 'market price' in text:
                return [0.99, 0.14]
            if 'crypto' in text.lower():
                return [0.8, 0.6]
            if 'forecast' in text:
                return [-1.0, 0.0]
            if 'academic' in text:
                return [-0.5, 0.866]
            return [0.0, 1.0]

        with patch.object(router, '_embed', side_effect=fake_embed):
            trimmed, kept = router.narrow_data_tools(
                'what is the current price of AAPL', allowed, defs, keep=3)
        self.assertIn('stocks__get_quote', trimmed)
        self.assertIn('stocks', kept)
        self.assertLessEqual(len(kept), 3)
        self.assertNotIn('arxiv__search_papers', trimmed)
        self.assertNotIn('weather__get_forecast', trimmed)
        self.assertIn('update_plan', trimmed)

    def test_trim_is_noop_with_few_servers(self):
        defs = self._defs()[:2]
        allowed = {d['function']['name'] for d in defs}
        trimmed, kept = router.narrow_data_tools('anything', allowed, defs)
        self.assertEqual(trimmed, allowed)
        self.assertIsNone(kept)

    def test_trim_failure_returns_the_untrimmed_set(self):
        defs = self._defs()
        allowed = {d['function']['name'] for d in defs}
        with patch.object(router, '_embed',
                          side_effect=RuntimeError('ollama down')):
            trimmed, kept = router.narrow_data_tools(
                'what is the current price of AAPL', allowed, defs, keep=3)
        self.assertEqual(trimmed, allowed)
        self.assertIsNone(kept)


class RouterLoopTests(LoopBase):
    def test_narrowed_defs_are_what_the_brain_sees(self):
        p = self.root / 'a.txt'; p.write_text('data')
        final, _msgs, local = self.run_task(
            [message(call('read_file', dict(path=str(p)))),
             message(text='Read it.')],
            tool_filter={'read_file', 'update_plan'})
        self.assertEqual(final, 'Read it.')
        offered = {d['function']['name'] for d in local.calls[0][1]}
        self.assertIn('read_file', offered)
        self.assertNotIn('run_shell', offered)
        self.assertNotIn('write_file', offered)

    def test_out_of_set_call_widens_once_and_executes(self):
        final, _msgs, _local = self.run_task(
            [message(call('run_shell', dict(command='echo widen-ok'))),
             message(text='Shell ran.')],
            tool_filter={'read_file', 'update_plan'})
        self.assertEqual(final, 'Shell ran.')
        self.assertTrue(any('ROUTE-WIDEN' in s and 'run_shell' in s
                            for s in self.log.lines))
        self.assertEqual(self.state.tool_ok.get('run_shell'), 1)


class ActionClaimTests(LoopBase):
    FAKE_TOOLS = ('stocks__get_quote', 'browser_open', 'browser_type')

    def setUp(self):
        super().setUp()
        tools.register_dynamic_tool(
            fake_def('stocks__get_quote', {'symbol': {'type': 'string'}}),
            lambda a: {'ok': True, 'symbol': a.get('symbol', ''),
                       'price': 345.87}, approval=False)
        tools.register_dynamic_tool(
            fake_def('browser_open', {'url': {'type': 'string'}}),
            lambda a: {'ok': True, 'url': a.get('url', ''), 'text': 'page'},
            approval=False)
        tools.register_dynamic_tool(
            fake_def('browser_type',
                     {'selector': {'type': 'string'},
                      'text': {'type': 'string'}}),
            lambda a: {'ok': True, 'typed': a.get('text', '')},
            approval=False)

    def tearDown(self):
        tools.unregister_dynamic_tools(list(self.FAKE_TOOLS))
        super().tearDown()

    def test_lookup_claim_without_data_call_is_nudged(self):
        claim = 'I looked up the price of AAPL: it is $345.87.'
        final, msgs, _ = self.run_task([
            message(text=claim),
            message(call('stocks__get_quote', dict(symbol='AAPL'))),
            message(text=claim)],
            task='What is the current price of AAPL?')
        self.assertEqual(final, claim)
        self.assertTrue(any('CLAIM-CHECK (action)' in s for s in self.log.lines))
        self.assertTrue(any('CLAIM-CHECK' in n and 'looked up' in n
                            for n in self.notes(msgs)))

    def test_lookup_claim_with_data_call_passes(self):
        claim = 'I looked up the price of AAPL: it is $345.87.'
        final, _msgs, local = self.run_task([
            message(call('stocks__get_quote', dict(symbol='AAPL'))),
            message(text=claim)],
            task='What is the current price of AAPL?')
        self.assertEqual(final, claim)
        self.assertEqual(len(local.calls), 2)
        self.assertFalse(any('CLAIM-CHECK' in s for s in self.log.lines))

    def test_typed_claim_with_open_only_is_nudged(self):
        claim = 'I typed the name into the form.'
        final, msgs, _ = self.run_task([
            message(call('browser_open', dict(url='https://example.com/form'))),
            message(text=claim),
            message(call('browser_type', dict(selector='#name', text='Test'))),
            message(text='Typed the name into the form, confirmed on the page.')],
            task='Fill in the form.')
        self.assertEqual(final, 'Typed the name into the form, confirmed on the page.')
        self.assertTrue(any('CLAIM-CHECK (action)' in s for s in self.log.lines))
        self.assertTrue(any('CLAIM-CHECK' in n and 'typed' in n
                            for n in self.notes(msgs)))

    def test_typed_claim_with_type_call_passes(self):
        claim = 'I typed the name into the form.'
        final, _msgs, local = self.run_task([
            message(call('browser_open', dict(url='https://example.com/form'))),
            message(call('browser_type', dict(selector='#name', text='Test'))),
            message(text=claim)],
            task='Fill in the form.')
        self.assertEqual(final, claim)
        self.assertEqual(len(local.calls), 3)
        self.assertFalse(any('CLAIM-CHECK' in s for s in self.log.lines))

    def test_submitted_claim_without_submit_is_nudged(self):
        final, _msgs, _local = self.run_task([
            message(call('browser_open', dict(url='https://example.com/form'))),
            message(text='I submitted the form.'),
            message(text='Correction: I only opened the form; nothing was submitted.')],
            task='Submit the form.')
        self.assertEqual(final, 'Correction: I only opened the form; nothing was submitted.')
        self.assertTrue(any('CLAIM-CHECK (action)' in s for s in self.log.lines))

    def test_tool_ok_records_successes(self):
        p = str(self.root / 'note.txt')
        self.run_task([
            message(call('write_file', dict(path=p, content='hello'))),
            message(call('read_file', dict(path=p))),
            message(text='Saved and verified.')],
            task='Save a note and check it.')
        self.assertEqual(self.state.tool_ok.get('write_file'), 1)
        self.assertEqual(self.state.tool_ok.get('read_file'), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
