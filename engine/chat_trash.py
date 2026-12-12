"""Reversible conversation deletion. Original transcripts and files stay intact."""
from pathlib import Path
import json,os,threading
from datetime import datetime,timezone
from file_io import atomic_write_text
LOCK=threading.RLock()
def _path(root):return Path(root)/'chat-trash.json'
def read(root):
    try:d=json.loads(_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:return {}
    if not isinstance(d,dict) or not isinstance(d.get('origins'),dict):raise ValueError('Chat Trash could not be read. No conversations were changed.')
    return d['origins']
def _save(root,origins):
    atomic_write_text(_path(root),json.dumps({'version':1,'origins':origins}),mode=0o600)
def deleted(root,origin):return origin in read(root)
def set_deleted(root,origin,value):
    import changes
    if not changes.valid_stamp(origin):raise ValueError('Invalid conversation')
    with LOCK:
        store=read(root)
        if value:store[origin]={'deleted_at':datetime.now(timezone.utc).isoformat()}
        else:store.pop(origin,None)
        _save(root,store)
    return {'ok':True,'stamp':origin,'trashed':bool(value)}
