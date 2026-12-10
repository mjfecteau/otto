"""Repo-scale memory for Otto: an embedding index over a project folder.

Files in the project are chunked by line ranges, embedded with a local
model through Ollama (nomic-embed-text by default), and stored inside
the project at .otto-index/:

    .otto-index/manifest.json   relpath -> {sha256, size, chunks}
    .otto-index/chunks.json     [{path, start_line, end_line, text,
                                  embedding}, ...]

Refresh is incremental: the manifest's hashes decide what changed, and
only new/changed files are re-embedded; deleted files drop out.

Search ranks chunks by cosine similarity to the query embedding and
returns file + line-range references with snippets -- pointers into the
code, not a replacement for reading it.

Exclusions mirror tools.search_files (VCS dirs, caches, venvs) plus the
index directory itself, plus simple .gitignore patterns from the
project root. Binary files and files over MAX_FILE_BYTES are skipped.
"""
import fnmatch
import hashlib
import json
import math
import os
import re
import urllib.request

OLLAMA_URL = "http://localhost:11434"
EMBED_MODEL = "nomic-embed-text"
INDEX_DIRNAME = ".otto-index"
MAX_FILE_BYTES = 512_000          # bigger files are not indexed
CHUNK_MAX_LINES = 30
CHUNK_MAX_CHARS = 900
EMBED_BATCH = 32
FORMAT = 2                        # index layout/chunking version

SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
             ".mypy_cache", ".pytest_cache", INDEX_DIRNAME}


# ------------------------------------------------------------- embedding --

def ollama_embed(texts, model=EMBED_MODEL):
    """Embed a list of texts via Ollama. Returns a list of vectors."""
    vectors = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]
        got = _embed_batch(batch, model)
        if got is None:
            # Older/alternate API shape: one prompt at a time.
            got = [_embed_one(t, model) for t in batch]
        vectors.extend(got)
    return vectors


def _embed_batch(texts, model):
    payload = json.dumps({"model": model, "input": texts}).encode()
    req = urllib.request.Request(
        OLLAMA_URL + "/api/embed", data=payload,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return None
    vecs = data.get("embeddings")
    if not isinstance(vecs, list) or len(vecs) != len(texts):
        return None
    return vecs


def _embed_one(text, model):
    payload = json.dumps({"model": model, "prompt": text}).encode()
    req = urllib.request.Request(
        OLLAMA_URL + "/api/embeddings", data=payload,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode())
    vec = data.get("embedding")
    if not isinstance(vec, list) or not vec:
        raise RuntimeError("Ollama returned no embedding")
    return vec


def _cosine(a, b):
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


HYBRID_WEIGHT = 0.3     # lexical-overlap boost on top of cosine

STOPWORDS = {"the", "and", "for", "with", "this", "that", "from",
             "where", "what", "when", "which", "does", "did", "are",
             "was", "were", "has", "have", "had", "not", "but", "all",
             "any", "can", "will", "would", "there", "here", "into",
             "over", "under", "about", "after", "before", "between"}


def _tokens(text):
    """Token set for lexical matching: words plus the split parts of
    identifiers (browser_submit -> browser, submit; needsApproval ->
    needs, approval), with a light plural stem, so natural-language
    queries meet code vocabulary halfway."""
    out = set()
    for raw in re.findall(r"[A-Za-z0-9_]+", text):
        parts = [raw] + re.split(r"_+", raw)
        split = []
        for p in parts:
            split.extend(
                s for s in re.findall(r"[a-z]+|[A-Z]+(?![a-z])|[A-Z][a-z]+"
                                      r"|[0-9]+", p) if s)
        for tok in split:
            t = tok.lower()
            if len(t) < 3 or t in STOPWORDS:
                continue
            out.add(t)
            if len(t) > 4 and t.endswith("s"):
                out.add(t[:-1])
    return out


def _hybrid(cosine, query_tokens, chunk_text):
    """Cosine similarity plus a lexical term-overlap boost. Pure
    embedding ranking lets prose *about* a behaviour (tests, docs,
    briefings) outrank the code that implements it; chunks containing
    the query's actual identifiers (function names, constants) earn a
    bounded boost. Identifiers keep their underscores, so
    'browser_submit' is one strong token."""
    if not query_tokens:
        return cosine
    overlap = len(query_tokens & _tokens(chunk_text)) / len(query_tokens)
    return cosine + HYBRID_WEIGHT * overlap


# -------------------------------------------------------------- chunking --

def chunk_text(text):
    """Split file text into (start_line, end_line, chunk_text) triples,
    1-based inclusive line numbers. Chunks break at line boundaries and
    stay under CHUNK_MAX_LINES lines and ~CHUNK_MAX_CHARS chars."""
    lines = text.splitlines()
    chunks = []
    start = 0
    while start < len(lines):
        end = start
        size = 0
        while end < len(lines) and end - start < CHUNK_MAX_LINES:
            size += len(lines[end]) + 1
            if end > start and size > CHUNK_MAX_CHARS:
                break
            end += 1
        if end == start:            # a single very long line
            end = start + 1
        chunks.append((start + 1, end, "\n".join(lines[start:end])))
        start = end
    return chunks


# -------------------------------------------------------------- scanning --

def _gitignore_patterns(root):
    pats = []
    try:
        with open(os.path.join(root, ".gitignore"),
                  encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    pats.append(line)
    except OSError:
        pass
    return pats


def _ignored(rel, is_dir, patterns):
    parts = rel.split(os.sep)
    if any(p in SKIP_DIRS for p in parts):
        return True
    for pat in patterns:
        p = pat.rstrip("/")
        if fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(parts[-1], p):
            return True
        if pat.endswith("/") and (rel + "/").startswith(p):
            return True
        if any(fnmatch.fnmatch(part, p) for part in parts):
            return True
    return False


def scan(root):
    """Yield (relpath, abspath) for every indexable file under root."""
    patterns = _gitignore_patterns(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if not _ignored(os.path.relpath(os.path.join(dirpath, d), root),
                            True, patterns))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            if _ignored(rel, False, patterns):
                continue
            try:
                if os.path.getsize(full) > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield rel, full


def _read_text(full):
    """File text, or None for binary/undecodable files."""
    try:
        with open(full, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _sha256(raw):
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------- index --

def index_dir(root):
    return os.path.join(root, INDEX_DIRNAME)


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def refresh(root, embed_fn=None):
    """Bring the index at root up to date. Only new/changed files are
    re-embedded. Returns stats including the exact list of files that
    were (re-)embedded this refresh."""
    embed_fn = embed_fn or ollama_embed
    root = os.path.realpath(os.path.expanduser(root))
    idir = index_dir(root)
    manifest = _load_json(os.path.join(idir, "manifest.json"), {})
    old_chunks = _load_json(os.path.join(idir, "chunks.json"), [])
    if manifest.get("__format__") != FORMAT:
        # Chunking or layout changed since this index was built:
        # nothing in it can be trusted incrementally.
        manifest = {}
        old_chunks = []
    else:
        manifest = {k: v for k, v in manifest.items()
                    if not k.startswith("__")}

    current = {}                    # rel -> (sha256, size)
    texts = {}                      # rel -> text (only for changed files)
    for rel, full in scan(root):
        try:
            with open(full, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        digest = _sha256(raw)
        current[rel] = (digest, len(raw))
        if manifest.get(rel, {}).get("sha256") != digest:
            texts[rel] = text

    changed = sorted(texts)
    removed = sorted(set(manifest) - set(current))

    # Keep chunks of unchanged files; drop chunks of changed/removed.
    kept = [c for c in old_chunks if c["path"] not in texts
            and c["path"] in current]

    new_chunks = []
    for rel in changed:
        pieces = chunk_text(texts[rel])
        vecs = embed_fn([p[2] for p in pieces]) if pieces else []
        for (start, end, text), vec in zip(pieces, vecs):
            new_chunks.append({
                "path": rel, "start_line": start, "end_line": end,
                "text": text, "embedding": vec,
            })

    chunks = kept + new_chunks
    new_manifest = {"__format__": FORMAT}
    new_manifest.update({
        rel: {"sha256": digest, "size": size,
              "chunks": sum(1 for c in chunks if c["path"] == rel)}
        for rel, (digest, size) in sorted(current.items())
    })
    _save_json(os.path.join(idir, "manifest.json"), new_manifest)
    _save_json(os.path.join(idir, "chunks.json"), chunks)
    return {
        "ok": True,
        "root": root,
        "embedded_files": changed,
        "removed_files": removed,
        "files": len(current),
        "chunks": len(chunks),
    }


def search(root, query, k=5, embed_fn=None):
    """Rank indexed chunks against query. The index must exist (call
    refresh first, or use repo_search in tools.py which refreshes)."""
    embed_fn = embed_fn or ollama_embed
    root = os.path.realpath(os.path.expanduser(root))
    chunks = _load_json(os.path.join(index_dir(root), "chunks.json"), [])
    if not chunks:
        return {"ok": False,
                "error": "no index at %s; build it with refresh first"
                         % index_dir(root)}
    qvec = embed_fn([query])[0]
    qtokens = _tokens(query)
    scored = []
    for c in chunks:
        cos = _cosine(qvec, c["embedding"])
        scored.append((_hybrid(cos, qtokens, c["text"]), cos, c))
    scored.sort(key=lambda t: t[0], reverse=True)
    results = []
    for score, cos, c in scored[:max(1, int(k))]:
        snippet = c["text"]
        if len(snippet) > 400:
            snippet = snippet[:400] + "..."
        results.append({
            "path": c["path"],
            "start_line": c["start_line"],
            "end_line": c["end_line"],
            "score": round(score, 4),
            "cosine": round(cos, 4),
            "snippet": snippet,
        })
    return {"ok": True, "root": root, "query": query, "results": results}
