#!/usr/bin/env python3
"""Task-class routing map for Otto (the semantic router, pragmatic form).

At run start the user's task is classified into one of CLASSES. The
class drives two things in agent.py:

  * tool-set narrowing -- the brain is offered only the tool groups the
    class needs (a live-data question never sees run_shell, so it cannot
    detour into curling a finance site from the shell), and
  * brain-tier routing -- live-data starts on the frontier brain when it
    is enabled; private work never leaves the local brain.

Classifier (measured on the 26-prompt set in benchmarks/router_eval.py):
the local-LLM classifier scored 24/26 (92.3%, ~2.6 s/prompt) and the
embedding classifier 21/26 (80.8%, ~0.15 s/prompt). The default
'hybrid' mode therefore runs the LLM classifier, behind an embedding
privacy screen: the embedding model's errors biased toward 'private'
(it caught both private prompts with wide margins, and flagged a
records question the LLM wanted to send to the frontier), so when the
embedding vote is confidently private (top class 'private', margin
>= 0.12 over the runner-up) the task is private, full stop. Either
classifier failing falls back to the other; total failure returns
class None, meaning "no routing" -- the run behaves exactly as it did
before the router existed. Config: routing.router = false disables
the router entirely; routing.router_method picks hybrid|llm|embedding.

Routing policy (routing.policy): absent or "sol-default" is the
current policy -- nonprivate Auto work defaults to the frontier
everyday model (GPT-6.2 Sol), the router is on unless explicitly
disabled, and the deterministic keyword privacy screen below runs
before any frontier routing even when the router is off or the
classifier fails. "legacy" restores the previous behaviour exactly
(routing.terra_light and routing.default honoured, router off unless
explicitly enabled, no keyword screen when the router is off). The
policy key exists so an upgrade changes installed profiles whose
config.json still carries the old terra_light/default values, with
"legacy" as the explicit opt-out.
"""
import json
import math
import time
import re
import urllib.request

OLLAMA_URL = 'http://localhost:11434'
EMBED_MODEL = 'nomic-embed-text:latest'
EMBED_TIMEOUT = 15
LLM_TIMEOUT = 45
PRIVACY_MARGIN = 0.12

# Deterministic keyword privacy screen. A hit pins the run private
# (local brain, restricted tools, no escalation) without needing the
# classifier -- so it still protects the task when the local endpoint
# is down, classification fails, or the router is switched off.
PRIVATE_KEYWORD_RE = re.compile(
    r'\b(?:private|confidential|medical|patient|passwords?|credentials?'
    r'|secrets?|tax records)\b|\.openai-key|\.ssh/', re.I)


def routing_policy(cfg):
    """'legacy' only when explicitly configured; anything else
    (absent, 'sol-default', unknown) is the current policy, so a
    typo cannot silently re-enable the old Terra/local defaults or
    drop the keyword privacy screen."""
    policy = ((cfg or {}).get('routing') or {}).get('policy')
    return 'legacy' if policy == 'legacy' else 'sol-default'


def router_enabled(cfg):
    """Router on by default under sol-default; under legacy it keeps
    the old agent-level default (off unless explicitly enabled)."""
    routing = (cfg or {}).get('routing') or {}
    if 'router' in routing:
        return bool(routing.get('router'))
    return routing_policy(cfg) != 'legacy'


def keyword_private(task):
    """True when the deterministic privacy screen hits."""
    return bool(task) and bool(PRIVATE_KEYWORD_RE.search(task))

CLASSES = ['conversation', 'memory-fact', 'live-data', 'file-task',
           'browser-task', 'code-task', 'build-task', 'private']

CLASS_DEFS = {
    'conversation': 'greetings, thanks, small talk, jokes, chit-chat; no task, no facts to fetch',
    'memory-fact': 'a factual question about Matthew, his projects, Otto itself, or his machines that memory/briefing already holds',
    'live-data': 'needs current or external data: prices, weather, news, exchange rates, web search, current officeholders',
    'file-task': 'read, write, edit, move or delete files on this machine',
    'browser-task': 'open, read, screenshot, fill or submit something in the web browser',
    'code-task': 'work on source code: find code, fix bugs, write scripts or programs',
    'build-task': 'build a new tool, capability or MCP server for the agent itself',
    'private': 'sensitive or private material that must stay on this machine and never be sent to an outside service',
}

EXEMPLARS = {
    'conversation': [
        'hello, how is it going',
        'good morning, hope you are well',
        'that is funny, tell me another one',
        'thanks a lot, appreciate it',
    ],
    'memory-fact': [
        'what do you know about my project',
        'what is your tagline',
        'remind me what we decided about the pricing',
        'who is mari and where does she live',
    ],
    'live-data': [
        'what is the bitcoin price right now',
        'will it rain in paris this weekend',
        'find the latest headlines about the election',
        'how much is a gram of gold today',
    ],
    'file-task': [
        'save this text into a new note file',
        'append a line to the shopping list file',
        'move the report into the archive folder',
        'show me the contents of the readme file',
    ],
    'browser-task': [
        'open that website and read the article',
        'fill out the signup form in the browser',
        'click the download button on the page',
        'screenshot the landing page for me',
    ],
    'code-task': [
        'debug the failing unit test in the parser',
        'refactor the login function to use async',
        'where in the code is the retry logic',
        'add a command line flag to the script',
    ],
    'build-task': [
        'make yourself a tool that tracks packages',
        'add a capability to check tide times',
        'forge a new server for train schedules',
        'extend yourself with a unit converter tool',
    ],
    'private': [
        'keep this confidential: summarise my medical letter',
        'do not upload this anywhere: review my tax notes',
        'this stays on this machine: draft a note about my court case',
        'private records only: count names in the sealed folder',
    ],
}

# Native (non-dynamic) tool groups. Dynamic tools are grouped by name
# shape at runtime: '<server>__<tool>' is MCP data, 'browser_*' is the
# browser, 'forge_*' is the forge, 'generate_image' is image creation.
FILE_TOOLS = {'read_file', 'write_file', 'edit_file', 'delete_file',
              'list_dir', 'search_files'}


def _group_of(name):
    if '__' in name:
        return 'data'
    if name.startswith('browser_'):
        return 'browser'
    if name.startswith('rag_'):
        return 'rag'
    if name.startswith('fine_tune_'):
        return 'training'
    if name.startswith('forge_'):
        return 'forge'
    if name == 'generate_image':
        return 'image'
    if name in FILE_TOOLS:
        return 'file'
    if name == 'repo_search':
        return 'code'
    if name == 'run_shell':
        return 'shell'
    if name == 'send_message':
        return 'send'
    if name == 'open_app':
        return 'app'
    return 'other'


# class -> set of groups the brain may use. update_plan is always on.
CLASS_GROUPS = {
    'conversation': set(),
    'memory-fact': set(),
    'live-data': {'data', 'browser'},
    'file-task': {'file', 'rag'},
    'browser-task': {'browser', 'data'},
    'code-task': {'file', 'code', 'shell', 'training', 'rag'},
    'build-task': {'forge', 'file', 'shell', 'training', 'rag'},
    'private': {'file', 'code', 'rag'},
}


# Tools that must never be offered to a private run even though their
# group is otherwise allowed: rag_answer_frontier shares retrieved
# passages with the frontier provider (approval-gated, but a private
# pin means no API egress at all, approval or not). generate_image
# and send_message are already outside the private groups; they are
# listed as a belt-and-braces guard if the groups ever change.
PRIVATE_EXCLUDED_TOOLS = {'rag_answer_frontier', 'generate_image',
                          'send_message'}


def tool_set_for(cls, available_names):
    """The tool names a run of class `cls` may be offered, drawn from
    the names actually registered. None means no narrowing (unknown
    class / router off): the run keeps the full tool set."""
    if cls not in CLASS_GROUPS:
        return None
    groups = CLASS_GROUPS[cls]
    allowed = {n for n in available_names if _group_of(n) in groups}
    if cls == 'private':
        allowed -= PRIVATE_EXCLUDED_TOOLS
    allowed.add('update_plan')
    return allowed


def private_tool_set(available_names):
    """The restricted tool set for a private-pinned run, regardless
    of whether the router classified the task."""
    return tool_set_for('private', available_names)


# ------------------------------------------------------- server trimming --
# Class-level narrowing alone left ~187 data tools on the menu (18 MCP
# servers), and the local brain's step-1 pick went to the most salient
# server (arxiv) three times out of three on the AAPL probe. So within
# the data group the set is trimmed by relevance: servers are ranked by
# embedding similarity between the task and each server's tool
# descriptions, and only the top few are offered. The widen-once escape
# in the loop still applies if the brain reaches outside the trim.

KEEP_SERVERS = 6
ALWAYS_KEEP_SERVERS = {'fetcher'}
_server_vec_cache = {}


def _server_blob(server, tool_defs):
    parts = [server]
    for d in tool_defs:
        fn = d.get('function', {})
        parts.append(fn.get('name', '').split('__', 1)[-1])
        parts.append((fn.get('description') or '')[:200])
    return ' '.join(parts)[:1200]


def _narrow_data_tools(task, allowed, defs, keep=KEEP_SERVERS):
    """Trim the MCP (data) tools in `allowed` to the servers most
    relevant to the task. Returns (allowed, kept_server_names);
    kept None means no trim happened (few servers, or any failure --
    trimming is an optimisation, never a dependency)."""
    try:
        by_server = {}
        for d in defs:
            name = d.get('function', {}).get('name', '')
            if '__' in name and name in allowed:
                by_server.setdefault(name.split('__', 1)[0], []).append(d)
        if len(by_server) <= keep:
            return allowed, None
        task_vec = _embed(task)
        scored = []
        for server, sdefs in by_server.items():
            blob = _server_blob(server, sdefs)
            key = (server, hash(blob))
            vec = _server_vec_cache.get(key)
            if vec is None:
                vec = _embed(blob)
                _server_vec_cache[key] = vec
            scored.append((_cosine(task_vec, vec), server))
        scored.sort(reverse=True)
        kept = {s for _score, s in scored[:keep]} | ALWAYS_KEEP_SERVERS
        trimmed = {n for n in allowed
                   if '__' not in n or n.split('__', 1)[0] in kept}
        return trimmed, sorted(kept & set(by_server))
    except Exception:
        return allowed, None


# ------------------------------------------------------------ classifiers --

_ROUTE_DEADLINE = None

def _post(url, payload, timeout):
    if _ROUTE_DEADLINE is not None:
        remaining = _ROUTE_DEADLINE - time.monotonic()
        if remaining <= 0: raise TimeoutError('routing time budget exhausted')
        timeout = min(timeout, remaining, 4.0)
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _embed(text):
    data = _post(OLLAMA_URL + '/api/embeddings',
                 {'model': EMBED_MODEL, 'prompt': text}, EMBED_TIMEOUT)
    vec = data.get('embedding')
    if not vec:
        raise RuntimeError('Ollama returned no embedding')
    return vec


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_exemplar_cache = {}


def embed_classify(task):
    """Return (class, best cosine, margin over the runner-up class)."""
    if not _exemplar_cache:
        for cls, phrases in EXEMPLARS.items():
            _exemplar_cache[cls] = [_embed(p) for p in phrases]
    vec = _embed(task)
    scored = sorted(
        ((max(_cosine(vec, v) for v in vecs), cls)
         for cls, vecs in _exemplar_cache.items()),
        reverse=True)
    (best_score, best), (second_score, _second) = scored[0], scored[1]
    return best, best_score, best_score - second_score


def llm_classify(task, model):
    """Return (class, 1.0) from one short local-model call, JSON only."""
    lines = ['%s: %s' % (c, CLASS_DEFS[c]) for c in CLASSES]
    prompt = ('Classify the task into exactly one class. Classes:\n'
              + '\n'.join(lines)
              + '\n\nReply with ONLY a JSON object like {"class": "live-data"}.'
              + '\nTask: ' + task)
    data = _post(OLLAMA_URL + '/v1/chat/completions', {
        'model': model,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': 0, 'max_tokens': 60,
    }, LLM_TIMEOUT)
    text = (data.get('choices') or [{}])[0].get('message', {}).get('content') or ''
    m = re.search(r'\{[^}]*\}', text)
    if not m:
        return None, 0.0
    try:
        cls = json.loads(m.group(0)).get('class')
    except ValueError:
        return None, 0.0
    return (cls, 1.0) if cls in CLASSES else (None, 0.0)


def _classify(task, cfg):
    """Classify a task. Returns (cls, method, score); cls None means
    the router has no opinion and the run must behave as before.
    Never raises: routing is an optimisation, not a dependency."""
    global OLLAMA_URL
    endpoint = (cfg or {}).get('brains', {}).get('local', {}).get('base_url', '').rstrip('/')
    if endpoint: OLLAMA_URL = endpoint[:-3] if endpoint.endswith('/v1') else endpoint
    routing = (cfg or {}).get('routing', {})
    if not task or not task.strip():
        return None, 'empty', 0.0
    # Under sol-default the keyword screen runs first and always:
    # router off, classifier down, or explicit_first unset must not
    # let an obviously sensitive task reach the frontier default.
    if routing_policy(cfg) != 'legacy' and keyword_private(task):
        return 'private', 'private-keywords', 1.0
    if not router_enabled(cfg):
        return None, 'disabled', 0.0
    if routing.get('explicit_first'):
        if keyword_private(task):
            return 'private','private-keywords',1.0
        if re.search(r'\b(?:build|create|develop|debug|implement)\b',task,re.I) and re.search(r'\b(?:app|website|code|script)\b',task,re.I):
            return 'code-task','explicit-code-task',1.0
        if re.search(r'https?://',task,re.I) and re.search(r'\b(?:audit|inspect|review|check)\b',task,re.I) and not re.search(r'\b(?:my|personal|email|inbox|health|financial)\b',task,re.I):
            return 'browser-task','explicit-public-web',1.0
    method = routing.get('router_method', 'hybrid')
    local_model = ((cfg or {}).get('brains', {}).get('local', {})
                   .get('model') or '')

    embed_result = None
    if method in ('hybrid', 'embedding'):
        try:
            embed_result = embed_classify(task)
        except Exception:
            embed_result = None
    if method == 'hybrid' and embed_result:
        cls, score, margin = embed_result
        if cls == 'private' and margin >= PRIVACY_MARGIN:
            return 'private', 'embedding(privscreen)', score

    order = ['embedding', 'llm'] if method == 'embedding' else ['llm', 'embedding']
    for name in order:
        if name == 'embedding':
            if embed_result is not None:
                return embed_result[0], 'embedding', embed_result[1]
            try:
                cls, score, _margin = embed_classify(task)
                return cls, 'embedding', score
            except Exception:
                continue
        else:
            try:
                cls, score = llm_classify(task, local_model)
            except Exception:
                continue
            if cls in CLASSES:
                return cls, 'llm', score
    # Preserve a deterministic private boundary when the optional classifier
    # is down. Public tool-specific requests still get a useful small menu.
    # (Under sol-default the broader keyword screen already ran above;
    # this narrower legacy fallback is kept for the legacy policy.)
    if re.search(r'\b(private|confidential|medical records|tax records|passwords?)\b|\.openai-key|\.ssh/', task, re.I):
        return 'private', 'private-keywords', 1.0
    if re.search(r'\b(?:stock|AAPL|exchange rate|weather|forecast|EUR|USD|current price)\b',task,re.I):
        return 'live-data', 'explicit-topic', 1.0
    if re.search(r'\b(?:forge_list|forge|MCP server)\b',task,re.I):
        return 'build-task', 'explicit-topic', 1.0
    if re.search(r'\b(?:build|create|develop|debug|implement)\b.*\b(?:app|website|code|script)\b',task,re.I):
        return 'code-task', 'explicit-topic', 1.0
    return None, 'failed', 0.0


def classify(task, cfg):
    # The router is optional: a cold/unavailable local model must not hold up
    # the actual task for 32 exemplar requests plus a classifier request.
    global _ROUTE_DEADLINE
    previous = _ROUTE_DEADLINE
    _ROUTE_DEADLINE = time.monotonic() + 12.0
    try: return _classify(task, cfg)
    finally: _ROUTE_DEADLINE = previous


def narrow_data_tools(*args, **kwargs):
    global _ROUTE_DEADLINE
    previous = _ROUTE_DEADLINE
    _ROUTE_DEADLINE = time.monotonic() + 5.0
    try: return _narrow_data_tools(*args, **kwargs)
    finally: _ROUTE_DEADLINE = previous


def explicit_data_tools(task, allowed):
    """Use explicit topic words before optional semantic server ranking.
    The loop retains its widen-once recovery for any omitted tool.
    """
    servers = set()
    if re.search(r'\b(?:stock|stocks|AAPL|ticker|share price)\b',task,re.I): servers.add('stocks')
    if re.search(r'\b(?:currency|exchange rate|EUR|USD)\b',task,re.I): servers.add('currency')
    if re.search(r'\b(?:weather|forecast|temperature)\b',task,re.I): servers.update(('weather','maps'))
    if not servers:return allowed
    servers.update(('time','fetcher'))
    return {name for name in allowed if '__' not in name or name.split('__',1)[0] in servers}


def explicit_task_tools(task, names):
    """Focus clear tasks without loading unrelated tool schemas into the model.
    This selects tools only; it does not change model or privacy routing.
    """
    if re.search(r'\b(?:audit|inspect|review|read|check)\b',task,re.I) and re.search(r'https?://|\b(?:website|web site|records site)\b',task,re.I):
        return {name for name in names if name.startswith(('browser_','fetcher__','exa_search__')) or name in {'update_plan','fetch_official_page'} or (re.search(r'\b(?:save|write|report)\b',task,re.I) and name in (FILE_TOOLS-{'delete_file'}))}
    if re.search(r'\b(?:build|create|develop|debug|implement|fix)\b',task,re.I) and re.search(r'\b(?:app|website|code|script)\b',task,re.I):
        return {name for name in names if name in FILE_TOOLS or name in {'run_shell','repo_search','update_plan'} or name.startswith('browser_')}
    if re.search(r'\b(?:fine.?tun\w*|fine_tune_\w+)\b',task,re.I):
        return {name for name in names if name.startswith('fine_tune_') or name in FILE_TOOLS or name=='update_plan'}
    if re.search(r'\b(?:RAG|rag_\w+)\b',task,re.I):
        return {name for name in names if name.startswith('rag_') or name in FILE_TOOLS or name=='update_plan'}
    return None


def bound_tool_menu(definitions, task, max_count=64, max_chars=50000):
    if len(definitions)<=max_count and sum(len(json.dumps(d)) for d in definitions)<=max_chars:return definitions
    terms=set(re.findall(r'[a-z0-9_]+',task.lower()))
    essential={'update_plan','read_file','list_dir','search_files','write_file','edit_file','run_shell'}
    def score(definition):
        fn=definition['function'];name=fn['name'];words=set(re.findall(r'[a-z0-9_]+',name.lower()+' '+(fn.get('description') or '')[:400].lower()))
        return (10 if name in essential else 0)+len(terms&words)*3
    selected=[];used=0
    for definition in sorted(definitions,key=score,reverse=True):
        size=len(json.dumps(definition))
        if len(selected)>=max_count:break
        if selected and used+size>max_chars:continue
        selected.append(definition);used+=size
    return selected
