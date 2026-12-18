// Recordings: a singer's voice, saved dry by ktvibes/perform.py, played back over the song as they heard it: the same key
// and speed at each moment (the take's timeline), with the voice's own sound (createVoice) added here.
import {createKey} from './key.js';
import {createVoice} from './mic.js';
import {$, api, clock, el} from './shared.js';
const RATE=48000,LEAD=.5,FADE=.005;
let context,current,music,voice,sources=null,startedAt=0,from=0,saving;
const fail=e=>{$('error').textContent=e.message||String(e);};
const keyText=k=>k?`${k>0?'+':''}${k}`:'tono original';
const date=t=>new Date(t*1000).toLocaleString('es',{dateStyle:'medium',timeStyle:'short'});

async function list(){
 const {saved,waiting}=await api('/api/performances');
 $('waiting-card').hidden=!waiting.length;
 $('waiting').replaceChildren(...waiting.map(t=>{
  const row=el('div',undefined,'take'),text=el('div'),buttons=el('div',undefined,'actions'),keep=el('button','Guardar','main'),drop=el('button','Descartar');
  text.append(el('b',`${t.title} · ${t.artist}`),el('span',`${t.singer||'Sin nombre'} · ${clock(t.seconds)} cantando · se borra en ${Math.max(1,Math.round((t.until-Date.now()/1000)/60))} min`));
  keep.onclick=()=>act(keep,api(`/api/performances/${t.id}`,{method:'POST'}));drop.onclick=()=>act(drop,api(`/api/performances/${t.id}`,{method:'DELETE'}));
  buttons.append(keep,drop);row.append(text,buttons);return row;
 }));
 if(!saved.length)return;
 $('saved').replaceChildren(...saved.map(t=>{
  const row=el('div',undefined,'take'),text=el('div'),buttons=el('div',undefined,'actions'),listen=el('button','Escuchar','main'),drop=el('button','Borrar');
  const keys=[...new Set(t.timeline.filter(s=>s.rate).map(s=>s.key))];
  text.append(el('b',`${t.song.title} · ${t.song.artist}`),el('span',`${t.singer||'Sin nombre'} · ${date(t.at)} · ${clock(t.length)} · ${keys.map(keyText).join(', ')||'tono original'}${t.music?'':' · la canción ya no está: solo la voz'}`));
  row.dataset.id=t.id;listen.onclick=()=>open(t).catch(fail);
  drop.onclick=()=>{if(confirm(`¿Borrar la grabación de ${t.song.title}?`))act(drop,api(`/api/performances/${t.id}`,{method:'DELETE'}).then(()=>{if(current?.id===t.id){stop();$('player').hidden=true;current=null;}}));};
  buttons.append(listen,drop);row.append(text,buttons);return row;
 }));
}
function act(button,promise){button.disabled=true;$('error').textContent='';return promise.then(list).catch(fail).finally(()=>{button.disabled=false;});}

async function decode(url){const response=await fetch(url);if(!response.ok)throw new Error(`No pude abrir ${url}`);return context.decodeAudioData(await response.arrayBuffer());}

// One stretch of the song at one key and speed, rendered offline as the TV played it: through the same key change, so
// it sounds as the singer heard it. Changing speed by resampling also moves the pitch, which the key change undoes.
async function piece(song,start,seconds,rate,key){
 const offline=new OfflineAudioContext(2,Math.ceil((seconds+LEAD)*RATE),RATE),unit=await createKey(offline),node=offline.createBufferSource();
 unit.set(key-12*Math.log2(rate));node.buffer=song;node.playbackRate.value=rate;node.connect(unit.input);unit.output.connect(offline.destination);
 await new Promise(done=>setTimeout(done,100));  // the key reaches the worklet as a message
 const offset=start-(LEAD-unit.latency)*rate;
 node.start(Math.max(0,-offset/rate),Math.max(0,offset),(seconds+LEAD)*rate);
 const out=await offline.startRendering();
 return [0,1].map(c=>out.getChannelData(c).subarray(Math.round(LEAD*RATE)));
}

// The music under the whole take: each segment of its timeline in place, with short fades where they meet.
async function accompaniment(take,status){
 const length=Math.ceil(take.length*RATE),out=new AudioBuffer({numberOfChannels:2,length,sampleRate:RATE});
 if(!take.music)return out;
 const [band,guide]=await Promise.all([decode(`/media/${take.song.id}/no_vocals`),decode(`/media/${take.song.id}/vocals`)]);
 const song=new AudioBuffer({numberOfChannels:2,length:band.length,sampleRate:band.sampleRate}),s=take.settings,gain=take.gain||1;
 for(let c=0;c<2;c++){const a=band.getChannelData(c%band.numberOfChannels),b=guide.getChannelData(c%guide.numberOfChannels),mix=new Float32Array(a.length);for(let i=0;i<a.length;i++)mix[i]=(a[i]*(s.music??1)+(b[i]||0)*(s.vocal??.1))*gain;song.copyToChannel(mix,c);}
 const parts=take.timeline.map((seg,i)=>({...seg,end:i+1<take.timeline.length?take.timeline[i+1].voice:take.length})).filter(seg=>seg.rate&&seg.end>Math.max(0,seg.voice));
 for(const [n,seg] of parts.entries()){
  status(`Preparando la música (${n+1} de ${parts.length})…`);
  const begin=Math.max(0,seg.voice),seconds=seg.end-begin,start=seg.song+(begin-seg.voice)*seg.rate;
  const channels=await piece(song,start,seconds,seg.rate,seg.key),at=Math.round(begin*RATE),fade=FADE*RATE;
  for(let c=0;c<2;c++){
   const target=out.getChannelData(c),data=channels[c],count=Math.min(data.length,length-at);
   for(let i=0;i<count;i++){const edge=Math.min(1,i/fade,(count-1-i)/fade);target[at+i]+=data[i]*edge;}
  }
 }
 return out;
}

async function open(take){
 stop();current=take;from=0;$('player').hidden=false;$('controls').hidden=true;$('error').textContent='';
 $('now').textContent=`${take.song.title} · ${take.singer||'Sin nombre'}`;
 for(const row of document.querySelectorAll('#saved .take'))row.setAttribute('aria-current',row.dataset.id===take.id);
 context??=new AudioContext({sampleRate:RATE});await context.resume();
 const status=text=>{if(current===take)$('status').textContent=text;};
 status('Preparando…');
 const [band,sung]=await Promise.all([accompaniment(take,status),decode(`/api/performances/${take.id}/voice.opus`)]);
 if(current!==take)return;
 music=band;voice=sung;
 $('voice').value=take.settings.mic_level??1;$('music').value=1;$('seek').max=take.length;$('seek').value=0;show();
 status(take.music?'Listo.':'La canción se borró de la biblioteca: suena solo la voz.');$('controls').hidden=false;
}

// The voice's sound as the singer chose it, always with the dry voice (the take is the voice, whatever they heard).
function chain(ctx,take,level){
 const sound=createVoice(ctx,{native:true}),gain=ctx.createGain();
 sound.apply({...take.settings,mic_monitor:'app',mic_level:1});gain.gain.value=level;sound.output.connect(gain);
 return {input:sound.input,output:gain};
}
function play(at=from){
 stop();if(!music)return;
 const when=context.currentTime+.05,nudge=current.nudge||0,bed=context.createBufferSource(),sung=context.createBufferSource(),musicGain=context.createGain(),sound=chain(context,current,Number($('voice').value));
 bed.buffer=music;sung.buffer=voice;musicGain.gain.value=Number($('music').value);
 bed.connect(musicGain).connect(context.destination);sung.connect(sound.input);sound.output.connect(context.destination);
 bed.start(when,at);sung.start(when+Math.max(0,nudge-at),Math.max(0,at-nudge));  // + nudge: the voice later
 sources={bed,sung,musicGain,voiceGain:sound.output};startedAt=when-at;from=at;$('play').textContent='❚❚ Pausa';
 bed.onended=()=>{if(sources?.bed===bed){stop();from=0;show();}};
 tick();
}
function stop(){if(!sources)return;const s=sources;sources=null;for(const n of [s.bed,s.sung])try{n.stop();}catch{}$('play').textContent='▶ Escuchar';}
function position(){return sources?Math.min(current.length,context.currentTime-startedAt):from;}
function tick(){if(!sources)return;$('seek').value=position();$('where').textContent=clock(position());requestAnimationFrame(tick);}
function show(){$('music-value').textContent=`${Math.round($('music').value*100)}%`;$('voice-value').textContent=`${Math.round($('voice').value*100)}%`;$('nudge').textContent=`${Math.round((current?.nudge||0)*1000)} ms`;$('where').textContent=clock(position());}
$('play').onclick=()=>{if(sources){from=position();stop();}else play();};
$('seek').oninput=()=>{from=Number($('seek').value);if(sources)play(from);else show();};
$('music').oninput=()=>{if(sources)sources.musicGain.gain.value=Number($('music').value);show();};
$('voice').oninput=()=>{if(sources)sources.voiceGain.gain.value=Number($('voice').value);show();};
function nudge(delta){
 current.nudge=Math.round(Math.max(-.5,Math.min(.5,(current.nudge||0)+delta))*1000)/1000;show();
 if(sources)play(position());
 clearTimeout(saving);const id=current.id,value=current.nudge;saving=setTimeout(()=>api(`/api/performances/${id}?nudge=${value}`,{method:'PATCH'}).catch(fail),600);
}
$('earlier').onclick=()=>nudge(-.01);$('later').onclick=()=>nudge(.01);

// The mix as a WAV file, rendered offline with the levels and timing set here.
$('download').onclick=async()=>{
 const take=current,button=$('download');button.disabled=true;$('status').textContent='Armando el archivo…';
 try{
  const tail=3,offline=new OfflineAudioContext(2,music.length+tail*RATE,RATE),bed=offline.createBufferSource(),sung=offline.createBufferSource(),musicGain=offline.createGain(),sound=chain(offline,take,Number($('voice').value));
  bed.buffer=music;sung.buffer=voice;musicGain.gain.value=Number($('music').value);
  bed.connect(musicGain).connect(offline.destination);sung.connect(sound.input);sound.output.connect(offline.destination);
  const nudge=take.nudge||0;bed.start(0);sung.start(Math.max(0,nudge),Math.max(0,-nudge));
  const out=await offline.startRendering(),link=el('a');
  link.href=URL.createObjectURL(wav(out));link.download=`${take.singer||'KTVibes'} - ${take.song.title}.wav`.replace(/[\\/:*?"<>|]/g,'_');link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),60000);$('status').textContent='Listo.';
 }catch(e){fail(e);}finally{button.disabled=false;}
};
function wav(buffer){
 const channels=[0,1].map(c=>buffer.getChannelData(c)),frames=buffer.length,data=new DataView(new ArrayBuffer(44+frames*4));
 let peak=0;for(const c of channels)for(const x of c)peak=Math.max(peak,Math.abs(x));
 const scale=peak>.99?.99/peak:1;  // a mix that would clip is turned down rather than distorted
 const text=(at,s)=>[...s].forEach((ch,i)=>data.setUint8(at+i,ch.charCodeAt(0)));
 text(0,'RIFF');data.setUint32(4,36+frames*4,true);text(8,'WAVEfmt ');data.setUint32(16,16,true);data.setUint16(20,1,true);data.setUint16(22,2,true);
 data.setUint32(24,RATE,true);data.setUint32(28,RATE*4,true);data.setUint16(32,4,true);data.setUint16(34,16,true);text(36,'data');data.setUint32(40,frames*4,true);
 for(let i=0,at=44;i<frames;i++)for(const c of channels){data.setInt16(at,Math.round(Math.max(-1,Math.min(1,c[i]*scale))*32767),true);at+=2;}
 return new Blob([data],{type:'audio/wav'});
}
list().catch(fail);
addEventListener('pageshow',e=>{if(e.persisted)list().catch(fail);});
window.recordings={open,list,get music(){return music;},get voice(){return voice;}};  // for tests
