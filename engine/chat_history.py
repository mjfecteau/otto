"""Lossless original transcripts, plus an origin index for multi-turn chats."""
import json,os
from pathlib import Path
import changes
import chat_trash
from file_io import atomic_write_text

def record_path(root,run_id):
    if not changes.valid_stamp(run_id):raise ValueError('invalid run id')
    return Path(root)/'runs'/run_id/'record.json'
def save_record(root,job):
    target=record_path(root,job['info']['id']);target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    data={k:job[k] for k in ('info','task','brain','model','attachment_ids','parent_id','status','brain_location','report')}
    # Actual routed brain/privacy (not just the requested brain), so a
    # follow-up after a restart cannot carry private context to an API.
    data.update(tag=job.get('tag'),private=bool(job.get('private')),actual_brain=job.get('actual_brain'))
    atomic_write_text(target,json.dumps(data),mode=0o600)
def _read(root,run_id):
    if not changes.valid_stamp(run_id):return None
    try:meta=json.loads(record_path(root,run_id).read_text(encoding="utf-8"))
    except (OSError,ValueError):meta={}
    transcript=Path(root)/'logs'/('transcript-'+run_id+'.json')
    try:
        messages=json.loads(transcript.read_text(encoding="utf-8"))
        user=next(m for m in messages if m.get('role')=='user')
        final=next((m.get('content','') for m in reversed(messages) if m.get('role')=='assistant' and m.get('content')),'')
    except (OSError,ValueError,StopIteration,TypeError):
        if not isinstance(meta.get('task'),str):return None
        user={'content':meta['task'],'attachments':meta.get('attachment_ids',[])}
        final=meta.get('report') or ('The server stopped before this task completed. No completion was verified.' if meta.get('status') in ('running','queued','stopping') else '')
    origin=meta.get('info',{}).get('origin_id',run_id)
    if not changes.valid_stamp(origin):origin=run_id
    brain='';actual_brain=meta.get('actual_brain');private=bool(meta.get('private') or meta.get('tag')=='private')
    try:
        with (Path(root)/'logs'/('run-'+run_id+'.log')).open(encoding="utf-8") as f:
            for line in f:
                if 'START ' in line and not brain:brain=line.split('START ',1)[1].strip()
                # Legacy records (before actual_brain/private were
                # saved) are recovered from the run log.
                if 'START brain=local' in line and not actual_brain:actual_brain='local'
                elif 'START brain=frontier' in line or 'switching to frontier' in line or 'switched to frontier' in line:actual_brain='frontier'
                if 'PRIVATE local-only pin active' in line or 'class=private' in line:private=True;actual_brain='local'
    except OSError:pass
    order=meta.get('info',{}).get('submitted_at_ns') or (transcript if transcript.exists() else record_path(root,run_id)).stat().st_mtime_ns
    return {'id':run_id,'origin_id':origin,'question':user.get('content',''),'answer':final,'attachment_ids':user.get('attachments',[]),'brain':brain,'requested_brain':meta.get('brain','local' if user.get('local_only') else 'auto'),'actual_brain':actual_brain,'private':private,'tag':meta.get('tag') or ('private' if private else None),'metadata':meta,'order':order}
def parent_record(root,run_id):
    item=_read(root,run_id)
    if not item or chat_trash.deleted(root,item['origin_id']):return None
    info=item['metadata'].get('info') or {'id':run_id,'origin_id':item['origin_id'],'parent_id':None,'task':item['question'][:200],'brain':item['requested_brain'],'model':'(saved chat)','attachments':[],'started':None}
    status=item['metadata'].get('status','completed')
    if status in ('running','queued','stopping'):status='failed'
    return {'info':info,'task':item['question'],'brain':item['requested_brain'],'model':item['metadata'].get('model'),'attachment_ids':item['attachment_ids'],'parent_id':item['metadata'].get('parent_id'),'status':status,'proc':None,'lines':[],'report':item['answer'],'brain_location':item['metadata'].get('brain_location','Saved chat'),'tag':item.get('tag'),'private':bool(item.get('private')),'actual_brain':item.get('actual_brain')}
def history(root,public_files,assign=None,limit=None,trash=False):
    groups={};assign=assign or {};removed=chat_trash.read(root)
    source=[]
    ids={p.name[len('transcript-'):-len('.json')] for p in (Path(root)/'logs').glob('transcript-*.json')}
    ids.update(p.parent.name for p in (Path(root)/'runs').glob('*/record.json'))
    for run_id in ids:
        item=_read(root,run_id)
        if not item or ((item['origin_id'] in removed)!=trash):continue
        source.append(item)
    for item in sorted(source,key=lambda i:i['order']):
        run_id=item['id']
        origin=item['origin_id'];group=groups.setdefault(origin,{'stamp':origin,'last_run_id':run_id,'task':item['question'][:300],'brain':'','report':'','project':assign.get(origin),'attachments':[],'messages':[],'updated':run_id})
        try:files=public_files(item['attachment_ids'])
        except (ValueError,TypeError):files=[]
        if not group['messages']:group['attachments']=files
        group['messages'] += [{'role':'user','content':item['question'],'attachments':files,'run_id':run_id},{'role':'assistant','content':item['answer'],'run_id':run_id}]
        group.update(last_run_id=run_id,report=item['answer'],brain=item['brain'],requested_brain=item['requested_brain'],requested_model=item['metadata'].get('model'),updated=run_id,updated_at_ns=item['order'])
    for origin,group in groups.items():
        if origin in removed:group['deleted_at']=removed[origin]['deleted_at']
    result=sorted(groups.values(),key=lambda g:g['updated_at_ns'],reverse=True)
    return result[:limit] if limit else result
