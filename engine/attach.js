(() => {
  const maxSize=20*1024*1024,maxTotal=40*1024*1024,maxFiles=8;
  let pending=[];let dragDepth=0;let activeUploads=0;
  const waitingMessage='Wait for files to finish adding, or remove any failed attachment.';
  const composer=document.querySelector('.composer'),bar=document.querySelector('.composer-bar');
  const input=document.createElement('input');input.type='file';input.multiple=true;input.hidden=true;input.id='attachmentInput';input.setAttribute('aria-label','Choose files to attach');document.body.append(input);
  const attach=document.createElement('button');attach.type='button';attach.id='attachFiles';attach.className='icon-btn';attach.title='Attach files';attach.setAttribute('aria-label','Attach files');attach.innerHTML='<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="m8 12 6-6a3 3 0 0 1 4 4l-8 8a5 5 0 0 1-7-7l9-9"/><path d="m6 14 7-7"/></svg>';bar.prepend(attach);
  const tray=document.createElement('div');tray.id='attachmentTray';tray.setAttribute('aria-label','Attachments');tray.setAttribute('aria-live','polite');tray.hidden=true;composer.prepend(tray);
  const hint=document.createElement('div');hint.className='attachment-hint';hint.textContent='Up to 8 files · 20 MB each. Files are sent to the selected brain with your task.';hint.hidden=true;tray.after(hint);
  const overlay=document.createElement('div');overlay.id='fileDropOverlay';overlay.hidden=true;overlay.innerHTML='<div><span class="drop-icon">+</span><b>Drop files to attach</b><span>Images, PDFs, documents, spreadsheets, and more</span></div>';document.body.append(overlay);
  const size=n=>n<1024?n+' B':n<1024*1024?Math.ceil(n/1024)+' KB':(n/1024/1024).toFixed(1)+' MB';
  function fileIcon(file){
    const ext=(file.name.split('.').pop()||'').toLowerCase();
    const photo=(file.type||'').startsWith('image/')||['png','jpg','jpeg','webp','heic','heif','gif','tif','tiff','bmp'].includes(ext);
    const types={pdf:['PDF','PDF document','pdf'],doc:['DOC','Word document','word'],docx:['DOC','Word document','word'],ppt:['PPT','PowerPoint presentation','slides'],pptx:['PPT','PowerPoint presentation','slides'],xls:['XLS','Excel spreadsheet','sheet'],xlsx:['XLS','Excel spreadsheet','sheet'],csv:['CSV','Spreadsheet','sheet'],tsv:['TSV','Spreadsheet','sheet'],zip:['ZIP','Archive','archive'],txt:['TXT','Text document','text'],md:['MD','Markdown document','text']};
    const [badge,label,kind]=photo?['','Photo','photo']:(types[ext]||['','File','generic']);
    const icon=document.createElement('span');icon.className='file-symbol file-kind-'+kind;
    icon.setAttribute('role','img');icon.setAttribute('aria-label',label);
    const drawing=photo?'<rect x="3" y="6" width="26" height="24" rx="4"/><circle cx="11" cy="14" r="2.5"/><path d="m5 26 7-7 5 5 4-5 6 7"/>':'<path d="M7 2.5h12l7 7V31a2.5 2.5 0 0 1-2.5 2.5h-16A2.5 2.5 0 0 1 5 31V5a2.5 2.5 0 0 1 2-2.5Z"/><path d="M19 3v6.5h6.5"/>'+(badge?'<path d="M10 15h8"/><text x="15.5" y="26" text-anchor="middle" fill="currentColor" stroke="none" font-size="8" font-weight="750" font-family="system-ui,sans-serif">'+badge+'</text>':'<path d="M10 16h11M10 21h11M10 26h7"/>');
    icon.innerHTML='<svg viewBox="0 0 32 36" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">'+drawing+'</svg>';
    return icon;
  }
  const isReady=()=>pending.every(x=>x.saved&&!x.error);
  function render(){
    tray.replaceChildren();tray.hidden=!pending.length;hint.hidden=!pending.length;
    for(const item of pending){
      const chip=document.createElement('div');chip.className='file-chip'+(item.error?' file-error':'');
      const symbol=fileIcon(item.file);
      const detail=document.createElement('span');detail.className='file-detail';
      const name=document.createElement('b');name.textContent=item.file.name;name.title=item.file.name;
      const status=document.createElement('small');
      status.textContent=item.error||(item.saved?'Ready · '+size(item.file.size):!item.started?'Queued…':item.progress===100?'Saving…':'Uploading '+item.progress+'%');
      detail.append(name,status);
      const remove=document.createElement('button');remove.type='button';remove.className='icon-btn';remove.setAttribute('aria-label','Remove '+item.file.name);remove.textContent='×';
      remove.onclick=()=>{pending=pending.filter(x=>x!==item);item.xhr?.abort();render()};
      chip.append(symbol,detail,remove);tray.append(chip);
    }
    const err=document.getElementById('err');
    if(isReady()&&err.textContent===waitingMessage)err.textContent='';
    window.updateOttoSendState?.();
  }
  function upload(item){return new Promise(resolve=>{
    const xhr=new XMLHttpRequest();item.xhr=xhr;item.started=true;
    xhr.open('POST','/api/attachments?name='+encodeURIComponent(item.file.name));
    xhr.setRequestHeader('Content-Type','application/octet-stream');xhr.responseType='json';xhr.timeout=60000;
    xhr.upload.onprogress=e=>{if(e.lengthComputable){item.progress=Math.min(100,Math.round(e.loaded/e.total*100));render()}};
    xhr.onload=()=>{
      const result=xhr.response;
      if(xhr.status>=200&&xhr.status<300&&result?.ok&&result.attachment?.id)item.saved=result.attachment;
      else item.error=xhr.status===401?'Sign in again, then reattach this file.':result?.error||'Could not attach this file.';
      resolve();
    };
    xhr.onerror=()=>{item.error='Upload failed. Remove it and try again.';resolve()};
    xhr.ontimeout=()=>{item.error='Upload timed out. Remove it and try again.';resolve()};
    xhr.onabort=()=>resolve();
    xhr.send(item.file);render();
  })}
  function pump(){
    while(activeUploads<2){
      const item=pending.find(x=>!x.started&&!x.saved&&!x.error);if(!item)break;
      activeUploads++;
      upload(item).catch(()=>{item.error='Upload failed. Remove it and try again.'}).finally(()=>{activeUploads--;render();pump()});
    }
  }
  function addFiles(files){
    for(const file of files){
      if(pending.length>=maxFiles){document.getElementById('err').textContent='Attach up to 8 files per task.';break}
      if(file.size>maxSize){document.getElementById('err').textContent=file.name+' exceeds the 20 MB limit.';continue}
      if(pending.reduce((n,x)=>n+x.file.size,0)+file.size>maxTotal){document.getElementById('err').textContent='Attachments must total 40 MB or less.';continue}
      if(pending.some(x=>x.file.name===file.name&&x.file.size===file.size&&x.file.lastModified===file.lastModified))continue;
      pending.push({file,saved:null,error:null,started:false,progress:0,xhr:null});
    }
    input.value='';render();pump();
  }
  attach.onclick=()=>input.click();input.onchange=()=>addFiles([...input.files]);
  const isFiles=e=>[...(e.dataTransfer?.types||[])].includes('Files');
  document.addEventListener('dragenter',e=>{if(!isFiles(e))return;e.preventDefault();dragDepth++;overlay.hidden=false;composer.classList.add('files-over')});
  document.addEventListener('dragover',e=>{if(!isFiles(e))return;e.preventDefault();e.dataTransfer.dropEffect='copy'});
  document.addEventListener('dragleave',e=>{if(!isFiles(e))return;if(--dragDepth<=0){dragDepth=0;overlay.hidden=true;composer.classList.remove('files-over')}});
  document.addEventListener('drop',e=>{if(!isFiles(e))return;e.preventDefault();dragDepth=0;overlay.hidden=true;composer.classList.remove('files-over');const entries=[...(e.dataTransfer.items||[])].map(x=>x.webkitGetAsEntry?.());if(entries.some(x=>x?.isDirectory)){document.getElementById('err').textContent='Please attach files rather than folders.';return}addFiles([...e.dataTransfer.files])});
  window.addEventListener('blur',()=>{dragDepth=0;overlay.hidden=true;composer.classList.remove('files-over')});
  window.ottoAttachments={hasFiles:()=>pending.length>0,isReady,prepare:()=>{if(!isReady()){document.getElementById('err').textContent=waitingMessage;return null}return pending.map(x=>x.saved)},sent:files=>{const ids=new Set(files.map(x=>x.id));pending=pending.filter(x=>!ids.has(x.saved?.id));render()},clear:()=>{const old=pending;pending=[];old.forEach(x=>x.xhr?.abort());render()}};
  window.renderTaskAttachments=(element,files)=>{const parent=element.parentElement;parent.querySelector('.thread-files')?.remove();if(!files?.length)return;const list=document.createElement('div');list.className='thread-files';for(const file of files){const item=document.createElement('span');const name=document.createElement('span');name.className='thread-file-name';name.textContent=file.name;item.append(fileIcon(file),name);item.title=file.name;list.append(item)}parent.append(list)};
})();
