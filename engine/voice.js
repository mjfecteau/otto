/* Explicit push-to-talk. Recording stays in memory until Send; never auto-send. */
(() => {
  const button = document.createElement('button'); button.className = 'btn';
  button.textContent = 'Voice'; button.type = 'button'; button.id = 'voiceButton';
  const target = document.querySelector('.composer-bar') || document.querySelector('#desktopSettings')?.parentElement || document.body;
  target.appendChild(button);
  const dialog = document.createElement('dialog'); dialog.id = 'voiceDialog';
  dialog.innerHTML = `<form method="dialog"><h2>Talk to Otto</h2><p>Record up to 15 seconds, then choose Send. Your recording goes to OpenAI and API charges apply. Voice cannot inspect files or perform actions. The reply uses an AI-generated voice.</p><p id="voiceStatus" role="status" aria-live="polite">Checking configuration…</p><div style="display:flex;gap:12px;flex-wrap:wrap"><button type="button" id="voiceRecord">Record</button><button type="button" id="voiceFinish" disabled>Finish recording</button><button type="button" id="voiceSend" disabled>Send to OpenAI</button><button type="button" id="voiceCancel">Discard / Close</button></div><p id="voiceTranscript" style="white-space:pre-wrap"></p></form>`;
  dialog.style.maxWidth = 'min(540px,90vw)'; dialog.style.padding = '24px';
  document.body.appendChild(dialog);
  const el = id => document.getElementById(id);
  let stream, context, node, source, mute, timer, chunks = [], recording = false, enabled = false, sending = false, abort, playback;
  const status = text => { el('voiceStatus').textContent = text; };
  function captureStop() {
    recording = false; clearTimeout(timer);
    if (node) { node.port.onmessage = null; node.disconnect(); node = null; }
    if (source) { source.disconnect(); source = null; }
    if (mute) { mute.disconnect(); mute = null; }
    if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
    if (context) { context.close(); context = null; }
    el('voiceRecord').disabled = !enabled || sending; el('voiceFinish').disabled = true;
    el('voiceSend').disabled = !chunks.length || sending;
  }
  function discard() {
    captureStop(); chunks = []; el('voiceSend').disabled = true;
    if (abort) abort.abort(); abort = null;
    if (playback) { playback.close(); playback = null; }
  }
  button.onclick = async () => {
    dialog.showModal(); chunks = []; el('voiceTranscript').textContent = '';
    try {
      const response = await fetch('/api/voice/status'); const data = await response.json();
      enabled = response.ok && data.enabled && data.key_configured;
      status(enabled ? `Ready (${data.model}). Record locally, then Send when ready.` : 'Voice is unavailable. Enable voice and configure an OpenAI key in the engine’s private configuration.');
    } catch (_) { enabled = false; status('The engine is unavailable.'); }
    el('voiceRecord').disabled = !enabled || sending;
  };
  el('voiceRecord').onclick = async () => {
    discard(); el('voiceRecord').disabled = true;
    try {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) throw Error('A secure browser context with microphone support is required.');
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true }, video: false });
      if (!dialog.open) { discard(); return; }
      context = new AudioContext({ sampleRate: 24000 });
      if (context.sampleRate !== 24000 || !context.audioWorklet) throw Error('This browser does not support 24 kHz microphone capture.');
      const code = `class PCM extends AudioWorkletProcessor { process(inputs) { const data=inputs[0]?.[0]; if(data){const pcm=new Int16Array(data.length);for(let i=0;i<data.length;i++){const x=Math.max(-1,Math.min(1,data[i]));pcm[i]=x<0?x*32768:x*32767;}this.port.postMessage(pcm.buffer,[pcm.buffer]);}return true;} } registerProcessor('otto-pcm',PCM);`;
      const url = URL.createObjectURL(new Blob([code], { type: 'application/javascript' }));
      try { await context.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
      if (!dialog.open || !stream) { discard(); return; }
      source = context.createMediaStreamSource(stream); node = new AudioWorkletNode(context, 'otto-pcm');
      mute = context.createGain(); mute.gain.value = 0;
      let bytes = 0; recording = true;
      node.port.onmessage = event => {
        if (!recording) return;
        if (bytes + event.data.byteLength <= 720000) { chunks.push(new Uint8Array(event.data)); bytes += event.data.byteLength; }
        else { captureStop(); status('Recording ready. Choose Send or Discard.'); }
      };
      source.connect(node); node.connect(mute); mute.connect(context.destination); await context.resume();
      el('voiceFinish').disabled = false; status('Recording locally — nothing sent.');
      timer = setTimeout(() => { captureStop(); status('Recording ready. Choose Send or Discard.'); }, 15000);
    } catch (_) { captureStop(); chunks = []; status('Microphone unavailable or unsupported. Check permissions, or use the text workspace.'); }
  };
  el('voiceFinish').onclick = () => { captureStop(); status('Recording ready. Choose Send or Discard.'); };
  el('voiceSend').onclick = async () => {
    if (recording || sending || !chunks.length) return;
    sending = true; el('voiceRecord').disabled = true; el('voiceSend').disabled = true;
    status('Waiting for OpenAI. Closing this window stops playback; a submitted turn can still incur charges.');
    abort = new AbortController(); const request = abort;
    try {
      const bytes = new Uint8Array(chunks.reduce((n, c) => n + c.length, 0)); let offset = 0;
      for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; } chunks = [];
      let binary = ''; for (let i=0;i<bytes.length;i+=8192) binary += String.fromCharCode(...bytes.subarray(i,i+8192));
      const response = await fetch('/api/voice/turn', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ consent: true, audio: btoa(binary) }), signal: request.signal });
      const data = await response.json(); if (!response.ok || !data.ok) throw Error(data.error || 'Voice failed.');
      if (request.signal.aborted || !dialog.open) return;
      el('voiceTranscript').textContent = data.transcript || 'Audio reply received.';
      if (data.audio) {
        const raw = atob(data.audio); playback = new AudioContext({ sampleRate: 24000 });
        const buffer = playback.createBuffer(1, raw.length / 2, 24000), samples = buffer.getChannelData(0);
        for (let i=0;i<samples.length;i++) { let v=raw.charCodeAt(2*i) | (raw.charCodeAt(2*i+1)<<8); samples[i]=(v>=32768?v-65536:v)/32768; }
        const output=playback.createBufferSource(); output.buffer=buffer; output.connect(playback.destination); await playback.resume(); output.start();
      }
      status('Reply ready. You can record another turn. Each turn starts a fresh conversation.');
    } catch (error) { if (error.name !== 'AbortError') status(error.message || 'Voice unavailable.'); }
    finally { sending = false; abort = null; el('voiceRecord').disabled = !enabled; }
  };
  el('voiceCancel').onclick = () => { discard(); dialog.close(); };
  dialog.addEventListener('cancel', discard); dialog.addEventListener('close', discard);
  window.addEventListener('pagehide', discard);
})();
