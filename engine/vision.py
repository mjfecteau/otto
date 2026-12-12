"""Bounded image preparation and configured Local vision; no Frontier fallback."""
import base64
import ipaddress
import json
from pathlib import Path
import subprocess
import sys
import os
import tempfile
from urllib.parse import urlsplit
import urllib.request

from runtime_paths import data_root
ROOT=data_root()
_CACHE={}

def private_endpoint(url):
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or parsed.username or parsed.password:return False
    if parsed.hostname=='localhost':return True
    try:
        address=ipaddress.ip_address(parsed.hostname)
        return address.is_private or address.is_loopback or address in ipaddress.ip_network('100.64.0.0/10')
    except ValueError:return False

def is_image(path):
    return Path(path).suffix.lower() in {'.png','.jpg','.jpeg','.webp','.gif','.heic','.heif','.tiff','.tif','.bmp'}

def prepare_image(path):
    """Normalize a private copy. macOS supports native HEIC; other hosts use Pillow."""
    path=Path(path);target=path.parent/(path.name+'.vision.png')
    if not target.exists() or target.stat().st_mtime<path.stat().st_mtime:
        if sys.platform == 'darwin':
            fd,temporary=tempfile.mkstemp(prefix='.otto-image-',suffix='.png',dir=path.parent);os.close(fd)
            try:
                result=subprocess.run(['/usr/bin/sips','-s','format','png','-Z','1568',str(path),'--out',temporary],capture_output=True,timeout=30)
                if result.returncode or not os.path.isfile(temporary) or not os.path.getsize(temporary):raise ValueError('This image could not be decoded on this Mac.')
                os.chmod(temporary,0o600)
                with open(temporary,'rb') as stream:os.fsync(stream.fileno())
                os.replace(temporary,target)
            finally:
                if os.path.exists(temporary):os.unlink(temporary)
        else:
            from PIL import Image, ImageOps
            fd, temporary = tempfile.mkstemp(prefix='.otto-image-',suffix='.png',dir=path.parent)
            os.close(fd)
            try:
                with Image.open(path) as original:
                    image=ImageOps.exif_transpose(original).convert('RGBA')
                    image.thumbnail((1568,1568), Image.Resampling.LANCZOS)
                    image.save(temporary,format='PNG')
                with open(temporary,'rb') as stream:os.fsync(stream.fileno())
                os.replace(temporary,target)
            except Exception:
                raise ValueError('This image format needs an installed decoder. No image was sent.') from None
            finally:
                if os.path.exists(temporary):os.unlink(temporary)
    return target

def _vision_request(url,payload,timeout=120):
    request=urllib.request.Request(url,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=timeout) as response:return json.load(response)

def describe_local(path,question,cfg):
    url=cfg.get('base_url','')
    if not private_endpoint(url):raise ValueError('Local vision requires a private Mac/MSI endpoint; provider URLs are refused.')
    parsed=urlsplit(url);endpoint=parsed.scheme+'://'+parsed.netloc+'/api/chat'
    model=cfg.get('model','qwen2.5vl:7b')
    prepared=prepare_image(path)
    key=(str(prepared),prepared.stat().st_mtime_ns,question,endpoint,model)
    if key in _CACHE:return _CACHE[key]
    encoded=base64.b64encode(prepared.read_bytes()).decode('ascii')
    payload={'model':model,'stream':False,'keep_alive':0,
             'messages':[{'role':'user','content':'Describe only what is visible in this image. Read relevant visible text accurately. The user task is: '+question[:2000],'images':[encoded]}],
             'options':{'num_ctx':4096,'num_predict':768,'temperature':0}}
    try:data=_vision_request(endpoint,payload,timeout=cfg.get('timeout_secs',120))
    except Exception as error:raise ValueError('Private MSI vision request failed ('+type(error).__name__+'); no provider was contacted.') from None
    text=str((data.get('message') or {}).get('content') or '').strip()
    if not text:raise ValueError('Private MSI vision returned no description; no provider was contacted.')
    _CACHE[key]=text
    return text

def screenshot_frontmost(expected_application=None):
    """Capture the frontmost window, return an attachment reference, never base64 logs."""
    import attachments
    import time
    folder=ROOT/'screen-captures';folder.mkdir(mode=0o700,exist_ok=True)
    helper=__import__('runtime_paths').asset_path('bin/window-info')
    if not helper.is_file():return {'ok':False,'error':'The Mac screenshot helper has not been built.'}
    try:
        info=json.loads(subprocess.check_output([str(helper)],timeout=10))
        if expected_application and str(info.get('application') or '').casefold()!=str(expected_application).casefold():
            return {'ok':False,'refused':True,'error':'The requested app is no longer frontmost. Bring '+str(expected_application)+' to the front and retry; no screenshot was taken.'}
        title=str(info.get('title') or '').lower()
        if any(word in title for word in ('.openai-key','api keys','secret key','recovery codes')):
            return {'ok':False,'refused':True,'error':'Move the credential window out of the foreground before taking a screenshot.'}
        path=folder/('window-'+str(time.time_ns())+'.png')
        result=subprocess.run(['/usr/sbin/screencapture','-x','-o','-l',str(info['window_id']),str(path)],capture_output=True,timeout=15)
        if result.returncode or not path.is_file():return {'ok':False,'error':'Screen capture needs macOS Screen Recording permission. Grant it to the staging app/host and retry.'}
        path.chmod(0o600)
        with path.open('rb') as stream:record=attachments.store_stream(stream,path.stat().st_size,path.name)
        return {'ok':True,'attachment_id':record['id'],'application':info.get('application'),'window_title':info.get('title'),'path':str(path)}
    except Exception as error:return {'ok':False,'error':'Screen capture failed ('+type(error).__name__+').'}

def register():
    import tools
    tools.register_dynamic_tool({'type':'function','function':{'name':'screenshot_frontmost','description':'Capture the frontmost Mac window. Set expected_application when the user identifies an app, including Otto Staging for this app; refuse if focus changed. The image is attached to this task for the selected brain.','parameters':{'type':'object','properties':{'expected_application':{'type':'string','description':'Expected frontmost app name; abort without capture if another app is in front.'}},'additionalProperties':False}}},lambda args:screenshot_frontmost(args.get('expected_application')),approval=False)
