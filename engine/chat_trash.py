"""Reversible conversation deletion. Original transcripts and files stay intact."""
from pathlib import Path
import json,os,secrets,threading
from datetime import datetime,timezone
LOCK=threading.RLock()
def _path(root):return Path(root)/'chat-trash.json'
def read(root):
    try:d=json.loads(_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:return {}
    if not isinstance(d,dict) or not isinstance(d.get('origins'),dict):raise ValueError('Chat Trash could not be read. No conversations were changed.')
    return d['origins']
def _save(root,origins):
    target=_path(root);temp=target.with_name('.chat-trash-'+secrets.token_hex(8)+'.tmp')
    try:
        with os.fdopen(os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w', encoding="utf-8") as f:json.dump({'version':1,'origins':origins},f)
        os.replace(temp,target)
    finally:
        if temp.exists():temp.unlink()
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
