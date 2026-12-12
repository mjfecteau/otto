"""Bounded conversation context from one explicitly selected, local chat."""
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

class ContextError(ValueError):
    pass

def valid_stamp(value):
    return isinstance(value, str) and re.fullmatch(r'\d{8}-\d{6}', value) is not None

def load_context(root, parent=None, max_turns=8, max_chars=24000):
    if parent is None or parent == '':
        return []
    if not valid_stamp(parent):
        raise ContextError('Invalid chat selection. Open a saved chat or start a new chat.')
    directory = (Path(root) / 'logs').resolve()
    path = directory / ('transcript-' + parent + '.json')
    try:
        if path.is_symlink() or path.resolve().parent != directory or path.stat().st_size > 2_000_000:
            raise ContextError('The selected chat cannot be loaded safely. Start a new chat.')
        messages = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        if isinstance(exc, ContextError):
            raise
        raise ContextError('The selected chat is unavailable. Open another chat or start a new chat.') from exc
    if not isinstance(messages, list):
        raise ContextError('The selected chat has an invalid transcript.')
    pairs = []
    current = None
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get('content'), str):
            continue
        if message.get('role') == 'user':
            if current is not None:
                pairs.append(current)
            current = [dict(role='user', content=message['content'])]
        elif message.get('role') == 'assistant' and not message.get('tool_calls') and current is not None:
            # Only the final answer of each past turn, never old calls, system prompts or tool data.
            current[1:] = [dict(role='assistant', content=message['content'])]
    if current is not None:
        pairs.append(current)
    kept = []
    size = 0
    for pair in reversed(pairs[-max_turns:]):
        length = sum(len(m['content']) for m in pair)
        if size + length > max_chars:
            if not kept:
                raise ContextError('The last exchange is too long for chat context. Start a new chat with the relevant details.')
            break
        kept.insert(0, pair)
        size += length
    return [m for pair in kept for m in pair]

def effective_task(task, prior):
    if prior and re.fullmatch(r'(?:please\s+)?(?:try again|retry|continue|do it|finish it|finish that)[.!]?', task.strip(), re.I):
        last = next((m['content'] for m in reversed(prior) if m['role'] == 'user'), '')
        return last + '\nFollow-up: ' + task
    return task

def reserve_log(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 2
    while True:
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        path = directory / ('run-' + stamp + '.log')
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            return stamp, path, os.fdopen(fd, 'w', encoding='utf-8')
        except FileExistsError:
            if time.monotonic() > deadline:
                raise RuntimeError('Could not reserve a unique run identifier; try again.')
            time.sleep(0.025)


def contextual_messages(messages, cfg, brain_name, model):
    """Give the model accurate host metadata without disclosing credential configuration."""
    from urllib.parse import urlsplit
    selected = cfg.get('brains', {}).get(brain_name, {})
    parsed = urlsplit(selected.get('base_url', ''))
    facts = {'app_and_file_tools_host': cfg.get('machine_label', 'this computer'),
             'selected_brain': brain_name, 'selected_model': model,
             'model_service_host': parsed.hostname or 'not configured',
             'configured_inference_location': selected.get('location', 'not verified')}
    note = ('\nRUNTIME FACTS (configuration data): ' + json.dumps(facts, ensure_ascii=False) +
            '\nDistinguish the app/tool host from the machine running model inference. Local means the configured local backend, not necessarily this computer. '
            'When asked where you run, lead with where model inference runs, then explain the app and file-tool host. '
            'When the user names the configured inference machine, answer Yes and explain the interface location separately. '
            'State only the configured location; do not invent hardware or claim a live inspection.')
    copied = list(messages)
    copied[0] = dict(messages[0], content=messages[0]['content'] + note)
    return copied
