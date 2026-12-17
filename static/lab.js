import {$,api} from './shared.js';
const NAMES=['Do','Do♯','Re','Re♯','Mi','Fa','Fa♯','Sol','Sol♯','La','La♯','Si'];
const name=midi=>`${NAMES[(midi%12+12)%12]}${Math.floor(midi/12)-1}`;
const STEPS=[
 {title:'Antes de empezar',text:'Pausá la música y poné la boca a unos 15 cm del micrófono. Calentá un poco la voz tarareando.',next:'Empezar'},
 {title:'1. Tus notas graves',text:'Cantá una “aaa” cómoda y bajá de a poco, sosteniendo cada nota un segundo. Pará cuando ya no salga clara.',next:'Listo, ahora las agudas',end:0,label:'Más grave hasta ahora'},
 {title:'2. Tus notas agudas',text:'Desde una nota cómoda, subí de a poco sosteniendo cada una. Sin gritar ni forzar: si molesta, pará.',next:'Ver mi resultado',end:1,label:'Más aguda hasta ahora'},
 {title:'Listo',text:'Si cambiás de micrófono o un día estás ronco, podés volver a medirte.',next:'Medir de nuevo'},
];
let step=0,socket,range=null,low=null,high=null,trail=[],quiet=0;
const error=text=>$('error').textContent=text;
function show(){
 const s=STEPS[step];$('step-title').textContent=s.title;$('step-text').textContent=s.text;$('next').textContent=s.next;$('again').hidden=s.end===undefined;
 $('next').disabled=s.end!==undefined&&!range;$('reached').textContent=s.end!==undefined&&range?`${s.label}: ${name(range[s.end])}`:'';
}
function result(singer){
 $('result').hidden=!singer;if(!singer)return;
 $('full').textContent=`${name(singer.low)} a ${name(singer.high)} (${singer.high-singer.low} semitonos)`;$('easy').textContent=`${name(singer.easy_low)} a ${name(singer.easy_high)}`;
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
 if(step===0){step=1;range=null;listen();show();return;}
 if(step===1){low=range[0];step=2;reset();return;}
 if(step===2){
  high=range[1];
  try{const saved=await api('/api/singer',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({low:Math.min(low,range[0]),high})});stop();result(saved.singer);step=3;show();$('result').scrollIntoView({behavior:'smooth'});}
  catch{error('El rango quedó muy chico para ser real. Repetí este paso cantando más agudo.');}
  return;
 }
 step=0;show();
};
$('again').onclick=reset;
addEventListener('pagehide',stop);addEventListener('resize',draw);
api('/api/singer').then(({singer,can_listen})=>{result(singer);if(!can_listen){$('next').disabled=true;error('La medición necesita Linux con PipeWire o PulseAudio.');}}).catch(e=>error(e.message));
show();draw();
