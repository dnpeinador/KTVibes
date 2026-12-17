import {$,el,api} from './shared.js';
const NAMES=['Do','Do♯','Re','Re♯','Mi','Fa','Fa♯','Sol','Sol♯','La','La♯','Si'];
const name=midi=>`${NAMES[(midi%12+12)%12]}${Math.floor(midi/12)-1}`;
const STEPS=[
 {title:'Antes de empezar',text:'Pausá la música y poné la boca a unos 15 cm del micrófono. Calentá un poco la voz tarareando y escribí tu nombre.',next:'Empezar'},
 {title:'1. Tus notas graves',text:'Cantá una “aaa” cómoda y bajá de a poco, sosteniendo cada nota un segundo. Pará cuando ya no salga clara.',next:'Listo, ahora las agudas',end:0,label:'Más grave hasta ahora'},
 {title:'2. Tus notas agudas',text:'Desde una nota cómoda, subí de a poco sosteniendo cada una. Sin gritar ni forzar: si molesta, pará.',next:'Ver mi resultado',end:1,label:'Más aguda hasta ahora'},
 {title:'Listo',text:'Si cambiás de micrófono o un día estás ronco, podés volver a medirte.',next:'Medir otra voz'},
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
function voices(data){
 singers=data.singers;canListen=data.can_listen;$('result').hidden=!singers.length;
 $('voices').replaceChildren(...singers.map(s=>{
  const card=el('div',undefined,`voice${s.name===who?' new':''}`),info=el('div'),remove=el('button','Borrar');
  info.append(el('b',s.name),el('span',`Rango: ${name(s.low)} a ${name(s.high)} (${s.high-s.low} semitonos)`),el('span',`Zona cómoda estimada: ${name(s.easy_low)} a ${name(s.easy_high)}`));
  remove.setAttribute('aria-label',`Borrar la voz de ${s.name}`);
  // A second tap confirms, so a stray one can't lose a measurement.
  remove.onclick=()=>{
   if(!remove.dataset.sure){remove.dataset.sure=1;remove.textContent='¿Seguro?';setTimeout(()=>{delete remove.dataset.sure;remove.textContent='Borrar';},3000);return;}
   api(`/api/singers?name=${encodeURIComponent(s.name)}`,{method:'DELETE'}).then(voices).catch(e=>error(e.message));
  };
  card.append(info,remove);return card;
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
  try{const saved=await api('/api/singers',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:who,low:Math.min(low,range[0]),high})});stop();try{localStorage.setItem(SINGER,who);}catch{}voices(saved);step=3;show();$('result').scrollIntoView({behavior:'smooth'});}
  catch{error('El rango quedó muy chico para ser real. Repetí este paso cantando más agudo.');}
  return;
 }
 step=0;who='';$('name').value='';show();$('name').focus();
};
$('again').onclick=reset;
addEventListener('pagehide',stop);addEventListener('resize',draw);
$('name').oninput=checkName;$('name').onkeydown=e=>{if(e.key==='Enter'&&!$('next').disabled)$('next').click();};
api('/api/singers').then(data=>{voices(data);if(!canListen){error('La medición necesita Linux con PipeWire o PulseAudio.');}}).catch(e=>error(e.message));
show();draw();
