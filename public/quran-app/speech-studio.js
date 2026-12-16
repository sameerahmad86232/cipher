(() => {
  'use strict';
  const MAX = 2_800_000, SECONDS = 30;
  const mediaOrigin = 'https://huggingface.co/spaces/Sameer0313/cipher-kashmiri-stt';
  const mic = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4m-3 0h6"/></svg>';
  let cleanup = () => {};
  function view() {
    return '<section class="ks-studio" aria-labelledby="ks-title"><header class="ks-hero"><span class="ks-hero-icon">' + mic + '</span><div><p class="ks-kicker">KOSHUR QURAN · SPEECH STUDIO</p><h1 id="ks-title">Kashmiri speech to text</h1><p>Record or upload a short clip and get an editable transcript in Kashmiri script.</p></div></header>'
      + '<div class="ks-grid"><section class="ks-card" aria-labelledby="ks-audio"><p class="ks-kicker">01 · SOURCE</p><h2 id="ks-audio">Your audio</h2><a class="ks-btn ks-outline" href="/quran-app/offline/index.html">Use offline · FP16</a><p>Choose a recording up to 30 seconds and 2.8 MB.</p>'
      + '<div class="ks-actions"><button type="button" class="ks-btn" id="ks-record">' + mic + '<span>Record audio</span></button><label class="ks-btn ks-outline" for="ks-file">Upload audio</label><input class="ks-sr" id="ks-file" type="file" accept="audio/*,.wav,.mp3,.m4a,.ogg,.webm,.opus,.flac"></div>'
      + '<p id="ks-selected" class="ks-filename">No audio selected</p><audio id="ks-preview" controls preload="metadata" aria-label="Preview your recording" hidden></audio>'
      + '<button type="button" class="ks-btn ks-submit" id="ks-submit" disabled>Transcribe in Kashmiri</button><p id="ks-status" class="ks-status" role="status" aria-live="polite">Your microphone is off.</p>'
      + '<p class="ks-note">Audio is sent to <a href="' + mediaOrigin + '" target="_blank" rel="noopener noreferrer">Hugging Face</a> only when you choose Transcribe. Upload only audio you have permission to share.</p></section>'
      + '<section class="ks-card" aria-labelledby="ks-output-title"><p class="ks-kicker">02 · RESULT</p><h2 id="ks-output-title">Your transcript</h2><p id="ks-help">Review the text before you copy or download it.</p><textarea id="ks-output" dir="rtl" lang="ks-Arab" aria-label="Kashmiri transcript" aria-describedby="ks-help" placeholder="کٲشُر" spellcheck="false"></textarea>'
      + '<div class="ks-actions"><button type="button" class="ks-btn ks-outline" id="ks-copy" disabled>Copy text</button><button type="button" class="ks-btn ks-outline" id="ks-save" disabled>Download text</button></div><p class="ks-note">IndicConformer 600M · RNNT. Automated transcription can miss words and isn’t a verified Quran text.</p></section></div></section>';
  }
  function mount(root) {
    cleanup();
    const $=id=>root.querySelector('#ks-'+id);
    const record=$('record'), input=$('file'), play=$('preview'), submit=$('submit'), output=$('output'), copy=$('copy'), save=$('save');
    let chosen=null, url='', stream, recorder, timer, ticker, ended=false, busy=false, permission=false, checking=false, controller, pickId=0, started=0;
    const status=(txt,issue=false)=>{if(!ended){$('status').textContent=txt;$('status').classList.toggle('ks-error',issue);}};
    const playing=()=>recorder?.state==='recording';
    const update=()=>{const v=!!output.value.trim();copy.disabled=!v;save.disabled=!v;input.disabled=busy||playing()||permission;record.disabled=busy||permission||checking||!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder;submit.disabled=!chosen||busy||playing()||checking||permission;};
    const stop=()=>{clearTimeout(timer);clearInterval(ticker);if(playing())recorder.stop();stream?.getTracks().forEach(x=>x.stop());stream=null;};
    const clearAudio=()=>{if(url)URL.revokeObjectURL(url);url='';chosen=null;play.removeAttribute('src');play.hidden=true;$('selected').textContent='No audio selected';};
    const choose=(file)=>{
      const id=++pickId; clearAudio();
      if(!file?.size||file.size>MAX){checking=false;status('Choose a nonempty audio file under 2.8 MB.',true);update();return;}
      if(!file.type.startsWith('audio/')&&!/\.(wav|mp3|m4a|ogg|webm|opus|flac|aac|mp4)$/i.test(file.name)){checking=false;status('Choose an audio file such as WAV, MP3 or M4A.',true);update();return;}
      checking=true;update();url=URL.createObjectURL(file);play.src=url;
      const finish=(ok,message)=>{if(ended||id!==pickId)return;checking=false;if(ok){chosen=file;play.hidden=false;$('selected').textContent=file.name+(Number.isFinite(play.duration)?' · '+Math.ceil(play.duration)+' sec':'');}else clearAudio();status(message,!ok);update();};
      play.onloadedmetadata=()=>Number.isFinite(play.duration)&&play.duration>SECONDS?finish(false,'This clip is longer than 30 seconds. Trim it and try again.'):finish(true,'Audio ready. Review it before submitting.');
      play.onerror=()=>finish(false,'This audio format cannot be previewed here. Try WAV or MP3.');
    };
    input.onchange=()=>{const f=input.files[0];input.value='';if(f)choose(f);};
    record.onclick=async()=>{
      if(playing()){stop();return;}
      permission=true;status('Waiting for microphone permission…');update();
      try{
        const incoming=await navigator.mediaDevices.getUserMedia({audio:true});
        if(ended){incoming.getTracks().forEach(x=>x.stop());return;}
        stream=incoming;
        const preferred=['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus'].find(m=>MediaRecorder.isTypeSupported(m));
        recorder=new MediaRecorder(stream,preferred?{mimeType:preferred}:undefined);
        const chunks=[];recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
        recorder.onerror=()=>{stop();status('Recording failed. You can still upload a file.',true);update();};
        recorder.onstop=()=>{clearTimeout(timer);clearInterval(ticker);record.querySelector('span').textContent='Record audio';if(ended)return;const type=recorder.mimeType||chunks[0]?.type||'audio/webm';const ext=type.includes('mp4')?'m4a':type.includes('ogg')?'ogg':'webm';choose(new File(chunks,'Kashmiri recording.'+ext,{type}));};
        recorder.start();started=Date.now();record.querySelector('span').textContent='Stop recording';status('Recording · 0 / 30 sec');ticker=setInterval(()=>status('Recording · '+Math.floor((Date.now()-started)/1000)+' / 30 sec'),250);timer=setTimeout(stop,29000);
      }catch{stop();status('Microphone unavailable. Check permission or upload a clip.',true);}
      finally{permission=false;if(!ended)update();}
    };
    const asBase64=file=>new Promise((yes,no)=>{const reader=new FileReader();reader.onload=()=>yes(String(reader.result).split(',')[1]);reader.onerror=()=>no(new Error('read'));reader.readAsDataURL(file);});
    submit.onclick=async()=>{
      if(!chosen||busy)return;busy=true;update();controller=new AbortController();status('Sending audio to Hugging Face. The free GPU can take a moment…');
      const timeout=setTimeout(()=>controller.abort(),120000);
      try{
        const audioBase64=await asBase64(chosen);
        const response=await fetch('/api/asr',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({audioBase64,mimeType:chosen.type||'application/octet-stream',fileName:'kashmiri.'+(chosen.name.match(/\.([a-z0-9]{1,5})$/i)?.[1]||'wav'),model:'indic'}),signal:controller.signal});
        const result=await response.json().catch(()=>({}));
        if(!response.ok){status([429,503,504].includes(response.status)?'The speech service is busy. Wait a moment and try again.':response.status===413?'This recording is too large. Choose a smaller file.':'Couldn’t transcribe this clip. Check that it is a short, playable recording and try again.',true);return;}
        if(!ended){if(typeof result.text!=='string'||!result.text.trim()){status('No speech was recognized. Try a clearer Kashmiri recording.',true);return;}output.value=result.text;status('Transcript ready. Review the text before using it.');}
      }catch(e){status(e.name==='AbortError'?'The request took too long. Try again in a moment.':'Couldn’t reach the speech service. Try again.',true);}
      finally{clearTimeout(timeout);busy=false;if(!ended)update();}
    };
    output.oninput=update;
    copy.onclick=async()=>{try{await navigator.clipboard.writeText(output.value);status('Transcript copied.');}catch{output.focus();output.select();status('Text selected. Use your device’s Copy command.');}};
    save.onclick=()=>{const link=document.createElement('a');const u=URL.createObjectURL(new Blob([output.value],{type:'text/plain;charset=utf-8'}));link.href=u;link.download='kashmiri-transcript.txt';link.click();setTimeout(()=>URL.revokeObjectURL(u),1000);};
    cleanup=()=>{ended=true;pickId++;controller?.abort();stop();if(url)URL.revokeObjectURL(url);cleanup=()=>{};};
    update();
  }
  window.KoshurSpeech={view,mount,clean:()=>cleanup()};
})();