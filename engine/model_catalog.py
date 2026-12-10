from configuration import config_path
"""Account-available text models and fixed, configured local endpoints only."""
import concurrent.futures,json,re,threading,time,urllib.request
from pathlib import Path
from runtime_paths import data_root
ROOT=data_root()
_lock=threading.Lock();_cache=None;_cached_at=0
EXCLUDED=re.compile(r'audio|transcrib|tts|realtime|live|image|embedding|moderation|search-api',re.I)
def text_model(name):return isinstance(name,str) and (name.startswith('gpt-') or name in ('o3','chat-latest')) and not EXCLUDED.search(name)
def catalog(refresh=False):
    global _cache,_cached_at
    with _lock:
        if _cache is not None and not refresh and time.time()-_cached_at<300:return _cache
    cfg=json.loads((config_path(ROOT)).read_text(encoding="utf-8"));entries=[];errors=[]
    def frontier():
        from brains import Brain
        brain=Brain('frontier',cfg['brains']['frontier'])
        if not brain.enabled:return [],'Frontier is not configured.'
        try:
            request=urllib.request.Request(brain.base_url+'/models',headers={'Authorization':'Bearer '+brain.api_key})
            with urllib.request.urlopen(request,timeout=8) as response:data=json.load(response)
            ids=sorted({m['id'] for m in data.get('data',[]) if text_model(m.get('id'))})
            return [{'id':'frontier:'+name,'brain':'frontier','model':name,'label':name,'availability':'API listed; Otto tool support not yet tested'} for name in ids],None
        except Exception:return [],'Could not refresh account models. Existing choices remain available.'
    def local(source,config):
        try:
            url=config['base_url'].rstrip('/').removesuffix('/v1')+'/api/tags'
            with urllib.request.urlopen(url,timeout=4) as response:data=json.load(response)
            return [{'id':source+':'+m['name'],'brain':'local','local_source':source,'model':m['name'],'label':m['name']+' — '+('Primary endpoint' if source=='msi' else 'Fallback endpoint'),'availability':'Installed; Otto tool support not yet tested'} for m in data.get('models',[]) if 'embed' not in m.get('name','').lower()],None
        except Exception:return [],('Primary endpoint' if source=='msi' else 'Fallback endpoint')+' is unavailable. Its configuration was preserved.'
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        futures=[pool.submit(frontier),pool.submit(local,'msi',cfg['brains']['local']),pool.submit(local,'mac',cfg['brains']['local'].get('fallback',{}))]
        for future in futures:
            values,error=future.result();entries.extend(values)
            if error:errors.append(error)
    result={'models':entries,'notes':errors,'voice_image_note':'Voice, image, embedding and real-time models use separate workflows and are excluded from text chat.'}
    with _lock:_cache=result;_cached_at=time.time()
    return result

def probe(selection):
    from brains import Brain,BrainError
    cfg=json.loads((config_path(ROOT)).read_text(encoding="utf-8"));entry=next((x for x in catalog()['models'] if x['id']==selection),None)
    if entry is None:return {'ok':False,'error':'Refresh the model list and choose an available model.'}
    brain_cfg=dict(cfg['brains']['frontier'] if entry['brain']=='frontier' else cfg['brains']['local'].get('fallback',{}) if entry['local_source']=='mac' else cfg['brains']['local'])
    brain_cfg.update(model=entry['model'],timeout_secs=20,max_retries=0);brain_cfg.pop('fallback',None)
    brain=Brain(entry['brain'],brain_cfg)
    try:
        result=brain.chat([{'role':'user','content':'Reply with the word Ready.'}],[])
        content=result.get('content') or ''
        return {'ok':bool(content.strip()),'model':entry['model'],'note':'Text connection tested. This does not verify tool use or task quality.'}
    except BrainError:return {'ok':False,'model':entry['model'],'error':'This model did not pass the text connection check. Your key and defaults were left unchanged.'}
