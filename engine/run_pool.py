"""Bounded independent runs and dependent follow-ups; never approves actions."""
import json,os,subprocess,sys,threading,time,uuid
from datetime import datetime
from pathlib import Path
import chat_history
import chat_trash
import conversation
import location_context
import brains
import re

VALID_TAGS=(None,'routine','private','hard')
def valid_tag(tag):
    """Strict tag validation shared by server.py and the pool."""
    return tag in VALID_TAGS

class RunPool:
    def __init__(self,root,files,frontier_enabled,max_parallel=3,popen=None):
        self.root=Path(root);self.files=files;self.frontier_enabled=frontier_enabled
        self.max_parallel=min(3,max(1,max_parallel));self.popen=popen or subprocess.Popen
        self.lock=threading.RLock();self.jobs={};self.latest=None
    @property
    def info(self):
        with self.lock:return dict(self.jobs[self.latest]['info']) if self.latest else {}
    def running(self,run_id=None):
        with self.lock:
            if run_id:return self.jobs.get(run_id,{}).get('status') in ('queued','running','stopping')
            return any(j['status'] in ('queued','running','stopping') for j in self.jobs.values())
    def summaries(self):
        with self.lock:
            removed=chat_trash.read(self.root)
            return [dict(j['info'],status=j['status'],brain_location=j['brain_location'],work_location=brains.work_location()) for j in reversed(list(self.jobs.values())) if j['info']['origin_id'] not in removed][:100]
    def start(self,task,brain,model,attachment_ids=None,parent_id=None,local_source=None,on_created=None,tag=None):
        with self.lock:
            if not valid_tag(tag):return {'ok':False,'error':'bad tag choice'}
            if len([j for j in self.jobs.values() if j['status'] in ('queued','running','stopping')])>=30:
                return {'ok':False,'error':'The queue is full (30 tasks). Finish or cancel a task first.'}
            parent=self.jobs.get(parent_id) if parent_id else None
            if parent_id and not parent:
                parent=chat_history.parent_record(self.root,parent_id)
                if parent:self.jobs[parent_id]=parent
            if parent and chat_trash.deleted(self.root,parent['info']['origin_id']):return {'ok':False,'error':'This conversation is in Trash. Restore it before continuing.'}
            if parent_id and not parent:return {'ok':False,'error':'The origin chat is unavailable. Start a new chat.'}
            ids=list(dict.fromkeys((parent['attachment_ids'] if parent else [])+list(attachment_ids or [])))
            try:selected=self.files(ids)
            except (ValueError,TypeError):return {'ok':False,'error':'An attachment is unavailable or exceeds the limits. Please attach it again.'}
            # A private conversation stays private/local for every
            # follow-up, whatever brain was requested: its context
            # must never be carried into an API run. A conversation
            # that actually ran Local (requested or routed) stays
            # Local for automatic follow-ups.
            parent_private=bool(parent and (parent.get('private') or parent.get('tag')=='private'))
            if parent_private:tag='private'
            if tag=='private':
                if brain!='local':model=None
                brain='local'
            parent_actual=(parent.get('actual_brain') or parent.get('brain')) if parent else None
            if parent and parent_actual=='local' and brain=='auto':brain='local'
            if parent and brain=='local' and model is None and parent_actual=='local':model=parent.get('model')
            if brain=='frontier' and not self.frontier_enabled():return {'ok':False,'error':'Frontier is not configured.'}
            run_id=datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:12]
            origin=parent['info']['origin_id'] if parent else run_id
            info={'id':run_id,'origin_id':origin,'parent_id':parent_id,'brain':brain,'model':model or '(config default)','attachments':selected,'task':task[:200], 'started':None,'submitted':datetime.now().strftime('%Y-%m-%d %H:%M:%S'),'submitted_at_ns':time.time_ns(),'local_source':local_source or (parent['info'].get('local_source') if parent else None),'tag':tag,'private':tag=='private'}
            job={'info':info,'task':task,'brain':brain,'model':model,'attachment_ids':ids,'parent_id':parent_id,'allow_failed_parent':bool(parent and parent['status'] in ('stopped','blocked','failed')),'status':'queued','proc':None,'lines':[],'report':None,'brain_location':'Frontier' if brain=='frontier' else 'Selecting…','tag':tag,'private':tag=='private','actual_brain':brain if brain in ('local','frontier') else None}
            self.jobs[run_id]=job;self.latest=run_id
            try:chat_history.save_record(self.root,job)
            except OSError:
                del self.jobs[run_id];self.latest=next(reversed(self.jobs),None)
                return {'ok':False,'error':'The task could not be saved. Nothing was started.'}
            if on_created:
                try:on_created(info);chat_history.save_record(self.root,job)
                except (OSError,ValueError):
                    job.update(status='failed',report='The project assignment could not be saved. Nothing was started.');chat_history.save_record(self.root,job)
                    return {'ok':False,'error':job['report']}
            brief=conversation.answer(task,self.root,has_context=bool(parent)) if not ids and tag!='private' and (brain!='frontier' or conversation.category(task) in ('greeting','courtesy')) and (not parent or parent['status']=='completed') else None
            if not brief and not ids and tag!='private':
                brief=location_context.question_if_missing(task,self.root)
            if brief:
                job.update(status='completed',report=brief,brain_location='Built-in reply (no model)',actual_brain='local');info['started']=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                folder=self.root/'logs';folder.mkdir(mode=0o700,exist_ok=True)
                transcript=folder/('transcript-'+run_id+'.json')
                with os.fdopen(os.open(transcript,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w', encoding="utf-8") as f:json.dump([{'role':'user','content':task},{'role':'assistant','content':brief}],f)
                with os.fdopen(os.open(folder/('run-'+run_id+'.log'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w', encoding="utf-8") as f:f.write('START brain=local model=local-briefing (chat light path)\nROUTE class=conversation tools=0\nSTEP 1 FINAL\n')
                chat_history.save_record(self.root,job)
            else:self._dispatch_locked()
            return {'ok':True,'info':dict(info),'status':job['status']}
    def _dispatch_locked(self):
        active=sum(j['status'] in ('running','stopping') for j in self.jobs.values())
        for run_id,job in self.jobs.items():
            if job['status']!='queued':continue
            parent=self.jobs.get(job['parent_id'])
            if parent and parent['status'] in ('queued','running','stopping'):continue
            if parent and parent['status'] in ('stopped','blocked','failed') and not job.get('allow_failed_parent'):
                job.update(status='blocked',report='The previous task stopped or failed. This follow-up was not started. Start a new chat to continue.')
                chat_history.save_record(self.root,job)
                continue
            if active>=self.max_parallel:continue
            job['status']='running';job['info']['started']=datetime.now().strftime('%Y-%m-%d %H:%M:%S');chat_history.save_record(self.root,job);active+=1
            threading.Thread(target=self._run,args=(run_id,),daemon=True).start()
    def _run(self,run_id):
        try:
            with self.lock:
                job=self.jobs[run_id];parent=self.jobs.get(job['parent_id'])
                cmd=__import__('runtime_paths').worker_command('agent','--run-id',run_id)
                if job['brain'] in ('local','frontier'):cmd+=['--brain',job['brain']]
                if job.get('tag'):cmd+=['--tag',job['tag']]
                if job['model']:cmd+=['--model',job['model']]
                if job['info'].get('local_source') in ('msi','mac') and job['brain']=='local':cmd+=['--local-source',job['info']['local_source']]
                if job['attachment_ids']:cmd+=['--attachments',','.join(job['attachment_ids'])]
                if parent:
                    folder=self.root/'runs'/run_id;folder.mkdir(parents=True,mode=0o700,exist_ok=True)
                    context=[];ancestor=parent
                    for _ in range(4):
                        context[:0]=[{'question':ancestor['task'][:4000],'answer':(ancestor['report'] or '')[:8000],'status':ancestor['status']}]
                        ancestor_id=ancestor['parent_id']
                        ancestor=self.jobs.get(ancestor_id) or (chat_history.parent_record(self.root,ancestor_id) if ancestor_id else None)
                        if not ancestor:break
                    while len(json.dumps(context,ensure_ascii=False).encode())>50000 and len(context)>1:context.pop(0)
                    if len(json.dumps(context,ensure_ascii=False).encode())>50000:context=[{'question':parent['task'][:1000],'answer':(parent['report'] or '')[:2000]}]
                    file=folder/'context.json'
                    with os.fdopen(os.open(file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w', encoding="utf-8") as f:json.dump(context,f,ensure_ascii=False)
                    cmd+=['--context-file',str(file)]
                cmd.append(job['task'])
            proc=self.popen(cmd,cwd=str(self.root),env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8'),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace")
            with self.lock:
                job['proc']=proc
                if job['status']=='stopping':proc.terminate()
            buf=[]
            for raw in proc.stdout:
                line=raw.rstrip('\n');buf.append(line)
                with self.lock:
                    job['lines'].append(line)
                    # Record the ACTUAL routed brain/privacy, not just
                    # the requested one, so follow-ups cannot carry a
                    # private/local turn's context into an API run.
                    if 'START brain=local' in line:job['actual_brain']='local'
                    elif 'START brain=frontier' in line or 'switching to frontier' in line or 'switched to frontier' in line:job['actual_brain']='frontier'
                    if 'PRIVATE local-only pin active' in line:
                        job['private']=True;job['tag']='private';job['actual_brain']='local'
                        job['info']['private']=True;job['info']['tag']='private'
                    if line.startswith('LOCAL REQUEST:'):
                        job['brain_location']=line.split(':',1)[1].removesuffix(' (configured primary).').strip()
                    elif line.startswith('LOCAL FALLBACK:') and '; using ' in line:
                        job['brain_location']=line.split('; using ',1)[1].removesuffix(' (no frontier provider).').strip()
                    elif 'switching to frontier' in line or 'switched to frontier' in line or 'START brain=frontier' in line:job['brain_location']='Frontier'
                    elif 'START brain=local' in line and job['brain_location']=='Selecting…':job['brain_location']='Configured Ollama endpoint (location unverified)'

            code=proc.wait();full='\n'.join(buf);marker='=== AGENT ==='
            with self.lock:
                job['report']=full.split(marker,1)[1].strip() if marker in full else ('Stopped before a final report was produced. Your task and completed steps are saved; any partial files remain available.' if job['status']=='stopping' else 'Otto stopped unexpectedly before producing a final report. Your task and completed steps are saved. Open the steps to see the last successful action.')
                job['status']='stopped' if job['status']=='stopping' else 'completed' if code==0 else 'failed'
        except Exception as error:
            with self.lock:job.update(status='failed',report='The task could not start ('+type(error).__name__+').')
        finally:
            with self.lock:
                chat_history.save_record(self.root,job)
                self._dispatch_locked()
    def delete_chat(self,run_id):
        with self.lock:
            item=chat_history._read(self.root,str(run_id or ''))
            if not item:return {'ok':False,'error':'Conversation not found.'}
            origin=item['origin_id']
            if any(j['info']['origin_id']==origin and j['status'] in ('queued','running','stopping') for j in self.jobs.values()):
                return {'ok':False,'error':'Stop the active tasks in this chat before deleting it.'}
            result=chat_trash.set_deleted(self.root,origin,True)
            if self.latest and self.jobs[self.latest]['info']['origin_id']==origin:
                self.latest=next((rid for rid,j in reversed(list(self.jobs.items())) if not chat_trash.deleted(self.root,j['info']['origin_id'])),None)
            return result
    def restore_chat(self,origin):
        with self.lock:
            if not chat_trash.deleted(self.root,str(origin or '')):return {'ok':False,'error':'Conversation is not in Trash.'}
            return chat_trash.set_deleted(self.root,origin,False)
    def poll(self,since,run_id=None):
        with self.lock:
            run_id=run_id or self.latest;job=self.jobs.get(run_id)
            if job and chat_trash.deleted(self.root,job['info']['origin_id']):return {'lines':[],'next':0,'running':False,'report':None,'info':{},'status':'deleted'}
            if not job:return {'lines':[],'next':0,'running':False,'report':None,'info':{},'status':'unknown'}
            since=max(0,int(since))
            return {'lines':job['lines'][since:],'next':len(job['lines']),'running':job['status'] in ('queued','running','stopping'),'report':job['report'],'info':dict(job['info']),'status':job['status'],'brain_location':job['brain_location']}
    def stop(self,run_id=None):
        with self.lock:
            job=self.jobs.get(run_id or self.latest)
            if not job or job['status'] not in ('queued','running','stopping'):return {'ok':False,'error':'This task is not running.'}
            if job['status']=='queued':
                job.update(status='stopped',report='Queued task cancelled before it started.')
                chat_history.save_record(self.root,job);self._dispatch_locked()
            else:
                job['status']='stopping'
                if job['proc']:job['proc'].terminate()
            return {'ok':True}
