import {$,el,api} from './shared.js';
const NAMES=['Do','Do♯','Re','Re♯','Mi','Fa','Fa♯','Sol','Sol♯','La','La♯','Si'];
const name=midi=>`${NAMES[(midi%12+12)%12]}${Math.floor(midi/12)-1}`;
const STEPS=[
 {title:'Antes de empezar',text:'Pausá la música y poné la boca a unos 15 cm del micrófono. Calentá un poco la voz tarareando y escribí tu nombre.',next:'Empezar'},
 {title:'1. Tus notas graves',text:'Cantá una “aaa” cómoda y bajá de a poco, sosteniendo cada nota un segundo. Pará cuando ya no salga clara.',next:'Listo, ahora las agudas',end:0,label:'Más grave hasta ahora'},
 {title:'2. Tus notas agudas',text:'Desde una nota cómoda, subí de a poco sosteniendo cada una. Sin gritar ni forzar: si molesta, pará.',next:'Ver mi resultado',end:1,label:'Más aguda hasta ahora'},
 {title:'Listo',text:'Tu rango quedó guardado. Ahora podés ajustar el sonido de tu voz acá abajo.',next:'Medir otra voz'},
];
let step=0,socket,range=null,low=null,high=null,trail=[],quiet=0,singers=[],who='';
const SINGER='ktvibes.singer';  // the remote on this device preselects it
const error=text=>$('error').textContent=text;
function show(){
 const s=STEPS[step];$('step-title').textContent=s.title;$('step-text').textContent=s.text;$('next').textContent=s.next;$('again').hidden=s.end===undefined;
 $('who').hidden=step!==0;checkName();$('reached').textContent=s.end!==undefined&&range?`${s.label}: ${name(range[s.end])}`:'';
}
const typed=()=>$('name').value.trim().replace(/\s+/g,' ');
const same=name=>singers.find(s=>s.name.toLowerCase()===name.toLowerCase());
function checkName(){$('next').disabled=step===0?!canListen||!typed():STEPS[step].end!==undefined&&!range;$('replace').hidden=!typed()||!same(typed());}
let canListen=false;
// A second tap confirms, so a stray one can't lose a measurement.
function confirmed(button,run){button.onclick=()=>{
 if(button.dataset.sure){run();return;}
 button.dataset.sure=1;button.textContent='¿Seguro?';setTimeout(()=>{delete button.dataset.sure;button.textContent='Borrar';},3000);
};}
function showLog(who,box,entries){
 const when=new Intl.DateTimeFormat('es',{dateStyle:'medium',timeStyle:'short'});
 box.replaceChildren(...entries.map(e=>{
  const row=el('div',undefined,'entry'),info=el('div'),remove=el('button','Borrar');
  info.append(el('b',when.format(e.at*1000)));
  if(e.kind==='range')info.append(el('span',`Rango: ${name(e.low)} a ${name(e.high)} (${e.high-e.low} semitonos)`));
  else{const audio=el('audio');audio.controls=true;audio.preload='none';audio.src=`/api/singers/recording?name=${encodeURIComponent(who)}&id=${e.id}`;info.append(el('span',`Grabación. Elegiste: graves ${db(e.tone.bass)}, medios ${db(e.tone.mid)}, agudos ${db(e.tone.treble)}`),audio);}
  confirmed(remove,()=>api(`/api/singers/history?name=${encodeURIComponent(who)}&id=${e.id}`,{method:'DELETE'}).then(left=>showLog(who,box,left)).catch(x=>error(x.message)));
  row.append(info,remove);return row;
 }));
 if(!entries.length)box.append(el('span','Todavía no hay nada guardado.'));
}
function voices(data){
 singers=data.singers;canListen=data.can_listen;$('result').hidden=!singers.length;
 $('voices').replaceChildren(...singers.map(s=>{
  const card=el('div',undefined,`voice${s.name===who?' new':''}`),info=el('div'),remove=el('button','Borrar');
  info.append(el('b',s.name),el('span',`Rango: ${name(s.low)} a ${name(s.high)} (${s.high-s.low} semitonos)`),el('span',`Zona cómoda estimada: ${name(s.easy_low)} a ${name(s.easy_high)}`));
  remove.setAttribute('aria-label',`Borrar la voz de ${s.name}`);
  confirmed(remove,()=>api(`/api/singers?name=${encodeURIComponent(s.name)}`,{method:'DELETE'}).then(voices).catch(e=>error(e.message)));
  if(s.tone)info.append(el('span',`Sonido: graves ${db(s.tone.bass)}, medios ${db(s.tone.mid)}, agudos ${db(s.tone.treble)}`));
  const sound=el('button','Sonido'),buttons=el('div',undefined,'buttons');sound.setAttribute('aria-label',`Ajustar el sonido de ${s.name}`);sound.disabled=!canListen;sound.onclick=()=>openTone(s);
  const log=el('div',undefined,'log'),history=el('button','Historial');log.hidden=true;history.setAttribute('aria-label',`Historial de ${s.name}`);history.setAttribute('aria-expanded','false');
  history.onclick=async()=>{log.hidden=!log.hidden;history.setAttribute('aria-expanded',!log.hidden);if(!log.hidden)try{showLog(s.name,log,await api(`/api/singers/history?name=${encodeURIComponent(s.name)}`));}catch(e){error(e.message);}};
  buttons.append(sound,history,remove);card.append(info,buttons,log);return card;
 }));checkName();
}
function stop(){if(socket){socket.onclose=null;socket.close();socket=null;}trail=[];reading(null);}
function listen(){
 stop();error('');socket=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/pitch`);
 socket.onmessage=e=>{const data=JSON.parse(e.data);if(data.error){error(`No puedo oír el micrófono: ${data.error}`);return;}range=data.range;reading(data.midi);show();};
 socket.onclose=()=>error('Se cortó la conexión con el micrófono. Recargá la página para seguir.');
}
function reset(){range=null;if(socket?.readyState===WebSocket.OPEN)socket.send('restart');show();}
function reading(midi){
 trail.push(midi);if(trail.length>200)trail.shift();
 if(midi===null){if(++quiet>6){$('note').textContent='–';$('tuning').textContent='Sin nota clara';}}
 else{quiet=0;const note=Math.round(midi),cents=Math.round((midi-note)*100);$('note').textContent=name(note);$('tuning').textContent=Math.abs(cents)<=15?'Afinado':cents<0?'Un poco bajo':'Un poco alto';}
 draw();
}
function draw(){
 const canvas=$('trail'),ratio=devicePixelRatio||1,w=canvas.clientWidth,h=canvas.clientHeight;
 if(canvas.width!==Math.round(w*ratio)){canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);}
 const c=canvas.getContext('2d');c.setTransform(ratio,0,0,ratio,0,0);c.clearRect(0,0,w,h);
 const notes=trail.filter(m=>m!==null),from=Math.floor(Math.min(48,...notes))-2,to=Math.ceil(Math.max(67,...notes))+2,y=m=>h-(m-from)/(to-from)*h;
 c.font='12px system-ui';c.textBaseline='middle';
 for(let m=from;m<=to;m++)if([0,4,7].includes(m%12)){c.fillStyle='#ffffff14';c.fillRect(40,y(m),w-40,1);c.fillStyle='#9aa39c';c.fillText(name(m),0,y(m));}
 c.fillStyle='#d7fc70';trail.forEach((m,i)=>{if(m!==null){c.beginPath();c.arc(44+(w-50)*i/199,y(m),2.5,0,7);c.fill();}});
}
$('next').onclick=async()=>{
 if(step===0){if(!canListen||!typed())return;who=typed();step=1;range=null;listen();show();return;}
 if(step===1){low=range[0];step=2;reset();return;}
 if(step===2){
  high=range[1];
  try{const saved=await api('/api/singers',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:who,low:Math.min(low,range[0]),high})});stop();try{localStorage.setItem(SINGER,who);}catch{}voices(saved);step=3;show();openTone(same(who));}
  catch{error('El rango quedó muy chico para ser real. Repetí este paso cantando más agudo.');}
  return;
 }
 step=0;who='';$('name').value='';show();$('name').focus();
};
$('again').onclick=reset;
// Sound: record a phrase, then compare it with and without the equaliser. Same filters as ktvibes/voice.py.
const TONE=['bass','mid','treble'],db=v=>`${v>0?'+':''}${Math.round(v)} dB`;
// Taste, added to the suggestion: an analysis can tell what a recording has, not how someone wants to sound.
const STYLES={warm:{bass:3,mid:-1,treble:-4},natural:{bass:0,mid:0,treble:0},clear:{bass:-1,mid:1,treble:3}};
const styled=style=>Object.fromEntries(TONE.map(t=>[t,Math.max(-12,Math.min(12,suggested[t]+STYLES[style][t]))]));
function explain(){
 const words={bass:['graves'],mid:['medios'],treble:['agudos']},more=TONE.filter(t=>suggested[t]<0).map(t=>words[t][0]),less=TONE.filter(t=>suggested[t]>0).map(t=>words[t][0]);
 $('reading').textContent=!more.length&&!less.length?'Esta grabación ya tiene un equilibrio parecido al de voces de estudio.':`Comparada con voces de estudio, esta grabación tiene ${[more.length&&`más ${more.join(' y ')}`,less.length&&`menos ${less.join(' y ')}`].filter(Boolean).join(' y ')}.`;
}
let singer=null,suggested=null,context,buffer=null,playing=null,recording=false,matching=0;
function filters(c){
 const cut=c.createBiquadFilter(),bass=c.createBiquadFilter(),mid=c.createBiquadFilter(),treble=c.createBiquadFilter();
 cut.type='highpass';cut.frequency.value=80;bass.type='lowshelf';bass.frequency.value=250;mid.type='peaking';mid.frequency.value=1200;mid.Q.value=.8;treble.type='highshelf';treble.frequency.value=4000;
 cut.connect(bass).connect(mid).connect(treble);return {cut,bass,mid,treble};
}
const loudness=b=>{const d=b.getChannelData(0);let sum=0;for(const x of d)sum+=x*x;return Math.sqrt(sum/d.length);};
const chosenTone=()=>Object.fromEntries(TONE.map(t=>[t,Number($(`t-${t}`).value)]));
function setTone(values){for(const t of TONE)$(`t-${t}`).value=values[t];toneChanged();}
async function toneChanged(){
 const values=chosenTone();for(const b of document.querySelectorAll('[data-style]')){const s=suggested&&styled(b.dataset.style);b.setAttribute('aria-pressed',!!s&&TONE.every(t=>s[t]===values[t]));}for(const t of TONE)$(`t-${t}-value`).textContent=db(values[t]);
 if(playing)for(const t of TONE)playing.chain[t].gain.setTargetAtTime(values[t],context.currentTime,.02);
 // Louder always sounds better, so level the two versions before comparing them.
 const mine=++matching;if(!buffer)return;
 const offline=new OfflineAudioContext(1,buffer.length,buffer.sampleRate),chain=filters(offline),source=offline.createBufferSource();
 for(const t of TONE)chain[t].gain.value=values[t];
 source.buffer=buffer;source.connect(chain.cut);chain.treble.connect(offline.destination);source.start();
 const level=loudness(buffer)/Math.max(1e-6,loudness(await offline.startRendering()));
 if(mine===matching){matched=level;if(playing)playing.after.gain.setTargetAtTime(playing.which==='after'?volume()*matched:0,context.currentTime,.02);}
}
let matched=1;
const volume=()=>Math.min(8,.12/Math.max(1e-4,loudness(buffer)));
function hush(){if(playing){playing.source.stop();playing.source.disconnect();playing=null;}mark();}
function mark(){for(const [id,which,label] of [['hear-before','before','Antes'],['hear-after','after','Después']]){const on=playing?.which===which;$(id).setAttribute('aria-pressed',on);$(id).textContent=`${on?'⏸':'▶'} ${label}`;}}
function hear(which){
 if(playing?.which===which){hush();return;}
 if(!playing){
  const chain=filters(context),source=context.createBufferSource(),before=context.createGain(),after=context.createGain(),values=chosenTone();
  for(const t of TONE)chain[t].gain.value=values[t];
  before.gain.value=after.gain.value=0;source.buffer=buffer;source.loop=true;source.connect(before).connect(context.destination);source.connect(chain.cut);chain.treble.connect(after).connect(context.destination);
  context.resume();source.start();playing={source,chain,before,after};
 }
 playing.which=which;
 playing.before.gain.setTargetAtTime(which==='before'?volume():0,context.currentTime,.02);playing.after.gain.setTargetAtTime(which==='after'?volume()*matched:0,context.currentTime,.02);mark();
}
function openTone(s){
 if(!s||recording)return;hush();singer=s.name;buffer=null;suggested=null;$('tone').hidden=false;$('tone-name').textContent=s.name;$('tone-edit').hidden=true;$('tone-status').textContent='';$('record').textContent='Grabar 8 segundos';
 $('tone').scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
}
$('record').onclick=async()=>{
 hush();recording=true;$('record').disabled=$('tone-close').disabled=true;$('tone-edit').hidden=true;context??=new AudioContext();context.resume();
 let left=8;const tick=()=>{$('tone-status').textContent=left>0?`Cantá ahora… ${left}`:'Analizando…';left--;};tick();const timer=setInterval(tick,1000);
 try{
  const result=await api('/api/lab/take',{method:'POST'});
  buffer=await context.decodeAudioData(await (await fetch('/api/lab/take.wav')).arrayBuffer());
  suggested=result.suggestion;explain();$('tone-edit').hidden=false;setTone(suggested);
  $('tone-status').textContent=result.clipped?'Saturó: bajá la ganancia de la placa y grabá de nuevo.':'Esta es mi sugerencia. Escuchá las dos y cambiá lo que quieras.';$('record').textContent='Grabar de nuevo';
 }catch(e){$('tone-status').textContent=e.message;}
 finally{clearInterval(timer);recording=false;$('record').disabled=$('tone-close').disabled=false;}
};
for(const t of TONE)$(`t-${t}`).oninput=toneChanged;
$('hear-before').onclick=()=>hear('before');$('hear-after').onclick=()=>hear('after');
for(const b of document.querySelectorAll('[data-style]'))b.onclick=()=>setTone(styled(b.dataset.style));
$('tone-suggested').onclick=()=>setTone(suggested);$('tone-flat').onclick=()=>setTone({bass:0,mid:0,treble:0});
$('tone-save').onclick=async()=>{
 try{voices(await api(`/api/singers/tone?keep=${$('keep').checked}&name=${encodeURIComponent(singer)}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(chosenTone())}));$('tone-status').textContent=`Guardado para ${singer}, y ya está en uso.`;}
 catch(e){$('tone-status').textContent=e.message;}
};
function forget(){hush();buffer=null;navigator.sendBeacon('/api/lab/forget');}
$('tone-close').onclick=()=>{forget();$('tone').hidden=true;};
addEventListener('pagehide',()=>{stop();forget();$('tone').hidden=true;});addEventListener('resize',draw);
$('name').oninput=checkName;$('name').onkeydown=e=>{if(e.key==='Enter'&&!$('next').disabled)$('next').click();};
api('/api/singers').then(data=>{voices(data);if(!canListen){error('La medición necesita Linux con PipeWire o PulseAudio.');}}).catch(e=>error(e.message));
show();draw();
