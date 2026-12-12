"""Sol-default routing + private local-only pin regression tests.

The private tests are a zero-API proof: the frontier brain is enabled
and counting calls, and every private path (tag, class, keyword
screen, classifier failure, local error, Auto timeout, repeated tool
failure, checkpoint resume, conversation follow-up) must leave that
count at zero. Scripted brains only; no network.
"""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent
import changes
import model_choices
import router
import tools
from brains import BrainError
from run_pool import RunPool, valid_tag

ROOT = Path(__file__).resolve().parents[1]


def example_cfg():
    with open(ROOT / 'config.example.json', encoding='utf-8') as f:
        return json.load(f)


def call(name, args):
    return {"id": None, "type": "function", "function": {
        "name": name, "arguments": json.dumps(args)}}


def message(*calls, text=None):
    if calls:
        return {"role": "assistant", "content": text,
                "tool_calls": list(calls)}
    return {"role": "assistant", "content": text or "Done."}


class ScriptBrain:
    def __init__(self, responses=(), name='local', enabled=True,
                 model=None, delay=0):
        self.responses = list(responses)
        self.name = name
        self.model = model or (name + '-model')
        self.model_hard = 'gpt-6.3-astra'
        self.enabled = enabled
        self.calls = []
        self.delay = delay

    def chat(self, messages, defs, cancel=None):
        self.calls.append((copy.deepcopy(messages), defs))
        if self.delay:
            time.sleep(self.delay)
        response = (self.responses.pop(0) if self.responses
                    else message(text='Done.'))
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


class Gate:
    def __init__(self):
        self.asked = []

    def ask(self, *args):
        self.asked.append(args)
        return True


class Log:
    def __init__(self):
        self.lines = []

    def log(self, s):
        self.lines.append(s)


def brains(frontier_enabled=True):
    return {'local': SimpleNamespace(enabled=True),
            'frontier': SimpleNamespace(enabled=frontier_enabled)}


class SolDefaultPolicyTests(unittest.TestCase):
    def test_routine_auto_defaults_to_frontier_sol(self):
        cfg = example_cfg()
        # Even an installed profile still carrying the old keys:
        cfg['routing'].update(policy=None, terra_light=True,
                              default='local', router=False)
        cfg['routing'].pop('policy')
        name, why = agent.pick_brain(cfg, brains(), 'routine', None)
        self.assertEqual(name, 'frontier')
        self.assertIn('sol-default', why)
        frontier = ScriptBrain(name='frontier', model='gpt-6.2-sol')
        args = SimpleNamespace(tag='routine', brain=None, model=None,
                               frontier_role=None, private=False)
        selected = agent.apply_model_selection(
            cfg, {'local': ScriptBrain(), 'frontier': frontier},
            'frontier', args, None, 'Write a summary.')
        self.assertEqual(selected.model, 'gpt-6.2-sol')

    def test_terra_only_under_legacy_or_explicit_selection(self):
        cfg = example_cfg()
        cfg['routing'].update(policy='legacy', terra_light=True)
        name, why = agent.pick_brain(cfg, brains(), 'routine', None)
        self.assertEqual(name, 'frontier')
        self.assertIn('terra', why)
        frontier = ScriptBrain(name='frontier', model='gpt-6.2-sol')
        args = SimpleNamespace(tag='routine', brain=None, model=None,
                               frontier_role=None, private=False)
        selected = agent.apply_model_selection(
            cfg, {'local': ScriptBrain(), 'frontier': frontier},
            'frontier', args, None, 'Write a summary.')
        self.assertEqual(selected.model, 'gpt-6.1-terra')
        # Explicit Terra selection under the new policy is honoured.
        cfg['routing'].update(policy='sol-default', terra_light=False)
        frontier = ScriptBrain(name='frontier', model='gpt-6.2-sol')
        args.model = 'gpt-6.1-terra'
        selected = agent.apply_model_selection(
            cfg, {'local': ScriptBrain(), 'frontier': frontier},
            'frontier', args, None, 'Write a summary.')
        self.assertEqual(selected.model, 'gpt-6.1-terra')

    def test_legacy_default_and_router_defaults_preserved(self):
        cfg = {'routing': {'policy': 'legacy', 'default': 'local',
                           'terra_light': False}}
        name, _ = agent.pick_brain(cfg, brains(), 'routine', None)
        self.assertEqual(name, 'local')
        self.assertFalse(router.router_enabled(cfg))
        self.assertEqual(router.classify('summarise my password list', cfg),
                         (None, 'disabled', 0.0))

    def test_no_frontier_key_degrades_to_local(self):
        cfg = example_cfg()
        name, why = agent.pick_brain(cfg, brains(False), 'routine', None)
        self.assertEqual(name, 'local')
        self.assertIn('NOT enabled', why)
        name, _ = agent.pick_brain(cfg, brains(False), 'routine', None,
                                   task_class='live-data')
        self.assertEqual(name, 'local')

    def test_hard_selects_astra_and_live_data_selects_sol(self):
        cfg = example_cfg()
        name, _ = agent.pick_brain(cfg, brains(), 'hard', None)
        self.assertEqual(name, 'frontier')
        frontier = ScriptBrain(name='frontier', model='gpt-6.2-sol')
        args = SimpleNamespace(tag='hard', brain=None, model=None,
                               frontier_role=None, private=False)
        selected = agent.apply_model_selection(
            cfg, {'local': ScriptBrain(), 'frontier': frontier},
            'frontier', args, None, 'Hard task.')
        self.assertEqual(selected.model, 'gpt-6.3-astra')
        name, _ = agent.pick_brain(cfg, brains(), 'routine', None,
                                   task_class='live-data')
        self.assertEqual(name, 'frontier')

    def test_explicit_local_and_private_beat_frontier(self):
        cfg = example_cfg()
        name, _ = agent.pick_brain(cfg, brains(), 'routine', 'local')
        self.assertEqual(name, 'local')
        # A private pin beats even an explicit frontier override.
        name, _ = agent.pick_brain(cfg, brains(), 'routine', 'frontier',
                                   private=True)
        self.assertEqual(name, 'local')
        name, _ = agent.pick_brain(cfg, brains(), 'private', 'frontier')
        self.assertEqual(name, 'local')

    def test_explicit_frontier_model_override_validation(self):
        cfg = example_cfg()
        for model in ('gpt-6.2-sol', 'gpt-6.3-astra', 'gpt-6.2-astra',
                      'gpt-6.1-terra'):
            self.assertTrue(
                model_choices.valid_override(cfg, 'frontier', model), model)
        self.assertFalse(model_choices.valid_override(
            cfg, 'frontier', 'gpt-unknown-model'))
        self.assertFalse(model_choices.valid_override(
            cfg, 'frontier', 'gpt-live-1.1'))  # realtime-reserved
        self.assertFalse(model_choices.valid_override(
            cfg, 'auto', 'gpt-6.2-sol'))
        self.assertTrue(model_choices.valid_override(cfg, 'auto', None))

    def test_router_on_by_default_under_new_policy(self):
        cfg = {'routing': {}, 'brains': {'local': {'model': 'm'}}}
        self.assertTrue(router.router_enabled(cfg))
        with patch.object(router, 'embed_classify',
                          side_effect=RuntimeError('down')), \
             patch.object(router, 'llm_classify',
                          return_value=('file-task', 1.0)):
            self.assertEqual(router.classify('tidy the notes', cfg),
                             ('file-task', 'llm', 1.0))


class KeywordScreenTests(unittest.TestCase):
    def test_keyword_screen_runs_with_router_off(self):
        cfg = {'routing': {'router': False}}
        cls, method, _ = router.classify(
            'summarise my medical letter', cfg)
        self.assertEqual((cls, method), ('private', 'private-keywords'))

    def test_keyword_screen_survives_classifier_failure(self):
        cfg = {'routing': {'router': True},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          side_effect=RuntimeError('down')), \
             patch.object(router, 'llm_classify',
                          side_effect=RuntimeError('down')):
            cls, method, _ = router.classify(
                'review my tax records', cfg)
        self.assertEqual((cls, method), ('private', 'private-keywords'))

    def test_classifier_failure_without_keyword_has_no_opinion(self):
        cfg = {'routing': {'router': True},
               'brains': {'local': {'model': 'm'}}}
        with patch.object(router, 'embed_classify',
                          side_effect=RuntimeError('down')), \
             patch.object(router, 'llm_classify',
                          side_effect=RuntimeError('down')):
            cls, method, _ = router.classify('write a haiku', cfg)
        self.assertIsNone(cls)
        self.assertEqual(method, 'failed')


class PrivateLoopBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix='otto-private-test-', dir=ROOT)
        self.root = Path(self.tmp.name)
        self.root_patch = patch.object(changes, 'ROOT', str(self.root))
        self.root_patch.start()
        changes._session = {'stamp': None, 'records': []}
        self.state = agent.RunState()
        self.gate = Gate()
        self.log = Log()

    def tearDown(self):
        changes._session = {'stamp': None, 'records': []}
        self.root_patch.stop()
        self.tmp.cleanup()

    def run_private(self, responses, task='Do the task.', cap=10):
        local = ScriptBrain(responses)
        frontier = ScriptBrain(name='frontier', enabled=True,
                               model='gpt-6.2-sol')
        args = SimpleNamespace(tag='private', model=None, brain='local',
                               private=True)
        names = agent.current_valid_names() | {
            'generate_image', 'browser_open', 'stocks__get_quote',
            'send_message', 'rag_answer_frontier'}
        tool_filter = agent.tool_filter_for(True, None, names)
        messages = [{'role': 'system', 'content': 'Test safely.'},
                    {'role': 'user', 'content': task, 'local_only': True}]
        final = agent.run_loop(
            messages, self.state,
            dict(brain=local, name='local', escalated=False,
                 timeout_noted=False),
            dict(local=local, frontier=frontier),
            args, self.gate, self.log, cap, True, 1,
            tool_filter=tool_filter)
        return final, messages, local, frontier


class PrivateZeroApiTests(PrivateLoopBase):
    def test_tag_private_run_makes_zero_frontier_calls(self):
        final, _msgs, local, frontier = self.run_private(
            [message(text='Handled locally.')])
        self.assertEqual(final, 'Handled locally.')
        self.assertEqual(len(local.calls), 1)
        self.assertEqual(frontier.calls, [])

    def test_private_class_and_keyword_hit_pin_local(self):
        cfg = example_cfg()
        cfg['routing']['router'] = False
        cls, _method, _ = router.classify('check my credentials file', cfg)
        self.assertEqual(cls, 'private')
        name, _ = agent.pick_brain(cfg, brains(), 'routine', None,
                                   task_class=cls, private=True)
        self.assertEqual(name, 'local')
        _final, _msgs, _local, frontier = self.run_private(
            [message(text='Local only.')],
            task='check my credentials file')
        self.assertEqual(frontier.calls, [])

    def test_local_brain_error_under_private_never_escalates(self):
        final, _msgs, _local, frontier = self.run_private(
            [BrainError('local down'), BrainError('local down')])
        self.assertIn('Final summary unavailable', final)
        self.assertEqual(frontier.calls, [])

    def test_auto_timeout_under_private_never_escalates(self):
        local = ScriptBrain([message(text='Slow local answer.')],
                            delay=0.25)
        frontier = ScriptBrain(name='frontier', enabled=True,
                               model='gpt-6.2-sol')
        brain_state = dict(brain=local, name='local', escalated=False,
                           timeout_noted=False)
        # Pin alone (brain not forced) must block the climb.
        args = SimpleNamespace(tag='private', brain=None, private=True)
        msg = agent._call_brain(
            brain_state, [{'role': 'user', 'content': 'x'}], None,
            True, 0.05, dict(local=local, frontier=frontier), args,
            self.log)
        self.assertEqual(msg['content'], 'Slow local answer.')
        self.assertEqual(frontier.calls, [])
        self.assertEqual(brain_state['name'], 'local')

    def test_auto_timeout_control_nonprivate_does_escalate(self):
        # Control: the same setup without the pin climbs, proving the
        # zero counts above are the pin working, not a dead mock.
        local = ScriptBrain([message(text='Slow local answer.')],
                            delay=0.25)
        frontier = ScriptBrain([message(text='Frontier answer.')],
                               name='frontier', enabled=True,
                               model='gpt-6.2-sol')
        brain_state = dict(brain=local, name='local', escalated=False,
                           timeout_noted=False)
        args = SimpleNamespace(tag='routine', brain=None, private=False)
        msg = agent._call_brain(
            brain_state, [{'role': 'user', 'content': 'x'}], None,
            True, 0.05, dict(local=local, frontier=frontier), args,
            self.log)
        self.assertEqual(msg['content'], 'Frontier answer.')
        self.assertEqual(len(frontier.calls), 1)

    def test_repeated_tool_failure_under_private_never_escalates(self):
        missing = str(self.root / 'missing.txt')
        final, _msgs, _local, frontier = self.run_private([
            message(call('read_file', {'path': missing})),
            message(call('read_file', {'path': missing})),
            message(text='The file is missing; staying local.')])
        self.assertIn('staying local', final)
        self.assertEqual(frontier.calls, [])
        self.assertTrue(any('private pin prohibits' in line
                            for line in self.log.lines))

    def test_egress_tool_call_refused_and_menu_not_widened(self):
        executed = []
        definition = {"type": "function", "function": {
            "name": "generate_image", "description": "fake image tool",
            "parameters": {"type": "object",
                           "properties": {"prompt": {"type": "string"}},
                           "required": ["prompt"]}}}
        tools.register_dynamic_tool(
            definition,
            lambda a: executed.append(a) or {'ok': True},
            approval=False)
        self.addCleanup(tools.unregister_dynamic_tools,
                        ['generate_image'])
        final, msgs, local, frontier = self.run_private([
            message(call('generate_image', {'prompt': 'a cat'})),
            message(text='I cannot generate images in a private run.')])
        self.assertIn('private run', final)
        self.assertEqual(executed, [])
        self.assertEqual(frontier.calls, [])
        offered = {d['function']['name'] for d in local.calls[0][1]}
        self.assertNotIn('generate_image', offered)
        self.assertTrue(any('ROUTE-PRIVATE' in line
                            for line in self.log.lines))
        tool_results = [m['content'] for m in msgs if m['role'] == 'tool']
        self.assertTrue(any('PRIVATE_LOCAL_ONLY' in r
                            for r in tool_results))

    def test_private_tool_set_excludes_egress_tools(self):
        names = {'read_file', 'write_file', 'repo_search', 'rag_search',
                 'rag_answer', 'rag_answer_frontier', 'generate_image',
                 'browser_open', 'browser_submit', 'stocks__get_quote',
                 'send_message', 'run_shell', 'forge_scaffold',
                 'update_plan'}
        allowed = agent.tool_filter_for(True, None, names)
        self.assertEqual(allowed, {'read_file', 'write_file',
                                   'repo_search', 'rag_search',
                                   'rag_answer', 'update_plan'})
        # Same restriction via the router class, router on or off.
        self.assertEqual(router.tool_set_for('private', names), allowed)

    def test_checkpoint_resume_preserves_private_pin(self):
        with patch.object(agent, 'ROOT', str(self.root)):
            agent.save_checkpoint(
                '20261212-120000-abcdef012345', 1,
                [{'role': 'user', 'content': 'secret task'}],
                agent.RunState(), 'frontier', False,
                policy={'brain': None, 'tag': 'routine', 'private': True,
                        'task_class': 'private'})
            ckpt = agent.load_checkpoint('20261212-120000-abcdef012345')
        args = SimpleNamespace(tag='routine', brain='frontier',
                               project=None, attachments='',
                               context_file=None, private=False)
        self.assertTrue(agent.apply_resume_policy(args, ckpt))
        self.assertEqual(args.brain, 'local')
        self.assertTrue(agent.is_private_pin(args))
        frontier = ScriptBrain(name='frontier', enabled=True)
        self.assertFalse(agent._frontier_allowed(
            {'frontier': frontier}, args))


class FakeProcess:
    def __init__(self, run_id, lines):
        self.id = run_id
        self.release = threading.Event()
        self.code = 0
        self._lines = lines
        self.stdout = self.stream()

    def stream(self):
        for line in self._lines:
            yield line
        self.release.wait(5)
        yield '=== AGENT ===\n'
        yield 'result:' + self.id + '\n'

    def wait(self):
        return self.code

    def terminate(self):
        self.code = -15
        self.release.set()


class FollowUpPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.processes = {}
        self.commands = {}
        self.lock = threading.Lock()

        def popen(cmd, **kwargs):
            rid = cmd[cmd.index('--run-id') + 1]
            task = cmd[-1]
            if 'private-parent' in task:
                lines = ['START brain=local model=fixture\n',
                         'PRIVATE local-only pin active (class=private)\n']
            elif 'local-parent' in task:
                lines = ['START brain=local model=fixture\n']
            else:
                lines = ['START brain=frontier model=gpt-6.2-sol\n']
            proc = FakeProcess(rid, lines)
            with self.lock:
                self.processes[rid] = proc
                self.commands[rid] = cmd
            return proc

        self.pool = RunPool(self.root, lambda ids: [], lambda: True,
                            popen=popen)

    def tearDown(self):
        for proc in list(self.processes.values()):
            proc.release.set()
        self.wait(lambda: not self.pool.running())
        self.tmp.cleanup()

    def wait(self, test):
        deadline = time.monotonic() + 3
        while not test() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(test())

    def finish(self, run_id):
        self.wait(lambda: run_id in self.processes)
        self.processes[run_id].release.set()
        self.wait(lambda: not self.pool.running(run_id))

    def test_private_tag_forwarded_and_invalid_tag_rejected(self):
        self.assertFalse(valid_tag('secret'))
        rejected = self.pool.start('Synthetic task', 'auto', None,
                                   tag='secret')
        self.assertFalse(rejected['ok'])
        result = self.pool.start('Synthetic private task', 'frontier',
                                 'gpt-6.2-sol', tag='private')
        self.assertTrue(result['ok'], result)
        run_id = result['info']['id']
        self.assertEqual(result['info']['brain'], 'local')
        self.assertTrue(result['info']['private'])
        self.wait(lambda: run_id in self.commands)
        cmd = self.commands[run_id]
        self.assertEqual(cmd[cmd.index('--tag') + 1], 'private')
        self.assertEqual(cmd[cmd.index('--brain') + 1], 'local')
        self.assertNotIn('gpt-6.2-sol', cmd)
        self.finish(run_id)

    def test_followup_after_private_turn_stays_private(self):
        parent = self.pool.start('private-parent task', 'auto', None)
        parent_id = parent['info']['id']
        self.finish(parent_id)
        job = self.pool.jobs[parent_id]
        self.assertTrue(job['private'])
        self.assertEqual(job['actual_brain'], 'local')
        # Even an explicit frontier follow-up is forced private/local.
        child = self.pool.start('follow up please', 'frontier',
                                'gpt-6.2-sol', parent_id=parent_id)
        self.assertTrue(child['ok'], child)
        child_id = child['info']['id']
        self.assertEqual(child['info']['brain'], 'local')
        self.assertTrue(child['info']['private'])
        self.wait(lambda: child_id in self.commands)
        cmd = self.commands[child_id]
        self.assertEqual(cmd[cmd.index('--tag') + 1], 'private')
        self.assertEqual(cmd[cmd.index('--brain') + 1], 'local')
        self.assertNotIn('gpt-6.2-sol', cmd)
        self.finish(child_id)

    def test_followup_after_actual_local_turn_stays_local_on_auto(self):
        parent = self.pool.start('local-parent task', 'auto', None)
        parent_id = parent['info']['id']
        self.finish(parent_id)
        self.assertEqual(self.pool.jobs[parent_id]['actual_brain'],
                         'local')
        self.assertFalse(self.pool.jobs[parent_id]['private'])
        child = self.pool.start('continue please', 'auto', None,
                                parent_id=parent_id)
        child_id = child['info']['id']
        self.wait(lambda: child_id in self.commands)
        cmd = self.commands[child_id]
        self.assertEqual(cmd[cmd.index('--brain') + 1], 'local')
        self.finish(child_id)


class GuiPrivateToggleTests(unittest.TestCase):
    def test_index_html_private_toggle_and_attribution(self):
        page = (ROOT / 'index.html').read_text(encoding='utf-8')
        self.assertIn('id="privateToggle"', page)
        self.assertIn("tag:privateOn?'private':undefined", page)
        self.assertIn('Developed by 914 Labs', page)
        self.assertIn('id="brainPill"', page)
        for choice in ('auto', 'local', 'sol', 'astra'):
            self.assertIn('data-choice="%s"' % choice, page)


if __name__ == '__main__':
    unittest.main(verbosity=2)
