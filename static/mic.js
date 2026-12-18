// Live microphone effects in the browser, for computers without PipeWire (see ktvibes/voice.py): the singer's voice gets reverb and echo and joins the music at the speakers.
// It stays outside the key change, so shifting a song never shifts the singer. Nothing is recorded or sent.
const PRESETS={  // reverb seconds and send; echo seconds, feedback and send
 natural:{decay:.5,reverb:.25,time:.1,feedback:0,echo:0},
 room:{decay:1.1,reverb:.7,time:.1,feedback:0,echo:0},
 hall:{decay:2.8,reverb:.9,time:.12,feedback:.1,echo:.15},
 echo:{decay:.9,reverb:.3,time:.28,feedback:.38,echo:.75},
 stage:{decay:1.8,reverb:.6,time:.19,feedback:.25,echo:.45},
};
const DEVICE='ktvibes.mic-device';
function impulse(context,seconds){
 const rate=context.sampleRate,buffer=context.createBuffer(2,Math.ceil(rate*seconds),rate);
 for(let c=0;c<2;c++){
  const data=buffer.getChannelData(c);let smooth=0,energy=0;
  // Noise that fades 60 dB over `seconds` and darkens as it fades, like a real room.
  for(let i=0;i<data.length;i++){const t=i/data.length;smooth+=(Math.random()*2-1-smooth)*(.75-.55*t);data[i]=smooth*10**(-3*t);energy+=data[i]**2;}
  for(let i=0;i<data.length;i++)data[i]/=Math.sqrt(energy);  // equally loud whatever the length
 }
 return buffer;
}
function chosen(){try{return localStorage.getItem(DEVICE)||'';}catch{return '';}}
// The voice's sound: high-pass, equaliser, compressor, reverb and echo. `native` sets the compressor as voice.py sets
// PipeWire's, for playing back recordings made there (static/recordings.js); live in the browser it stays as it was.
export function createVoice(context,{native=false}={}){
 const input=context.createGain(),low=context.createBiquadFilter(),bass=context.createBiquadFilter(),mid=context.createBiquadFilter(),treble=context.createBiquadFilter(),level=context.createDynamicsCompressor(),makeup=context.createGain();
 const dry=context.createGain(),wet=context.createGain(),reverb=context.createConvolver(),reverbSend=context.createGain();
 const delay=context.createDelay(1),feedback=context.createGain(),damp=context.createBiquadFilter(),echoSend=context.createGain(),out=context.createGain();
 input.channelCount=1;input.channelCountMode='explicit';  // one voice, centred, whichever channel it arrives on
 low.type='highpass';low.frequency.value=80;bass.type='lowshelf';bass.frequency.value=250;mid.type='peaking';mid.frequency.value=1200;mid.Q.value=.8;treble.type='highshelf';treble.frequency.value=4000;
 level.threshold.value=-20;level.ratio.value=3;level.attack.value=.004;level.release.value=.18;reverb.normalize=false;damp.type='lowpass';damp.frequency.value=3200;
 input.connect(low).connect(bass).connect(mid).connect(treble).connect(level).connect(makeup);makeup.connect(dry).connect(out);
 makeup.connect(reverbSend).connect(reverb).connect(wet);
 makeup.connect(echoSend).connect(delay).connect(damp).connect(wet);damp.connect(feedback).connect(delay);
 wet.connect(out);out.gain.value=0;
 const glide=(param,value)=>param.setTargetAtTime(value,context.currentTime,.03);
 let preset;
 return {input,output:out,
  apply(state){
   const on=state.mic in PRESETS;
   if(on&&state.mic!==preset){
    const p=PRESETS[preset=state.mic];
    reverb.buffer=impulse(context,p.decay);glide(reverbSend.gain,p.reverb);glide(echoSend.gain,p.echo);glide(feedback.gain,p.feedback);glide(delay.delayTime,p.time);
   }
   glide(out.gain,on?state.mic_level:0);glide(wet.gain,state.mic_effect);
   glide(bass.gain,state.mic_bass??0);glide(mid.gain,state.mic_mid??0);glide(treble.gain,state.mic_treble??0);
   if(native){const squeeze=state.mic_compress??0;level.threshold.value=-12-36*squeeze;level.ratio.value=squeeze?3:1;level.knee.value=6;level.attack.value=.005;level.release.value=.1;makeup.gain.value=10**(3*squeeze/20);}
   // "direct": the singer hears their own voice with no delay, so add only the effects.
   glide(dry.gain,state.mic_monitor==='direct'?0:1);
   return on;
  }};
}
export function createMic(context,{onError,onDevices}){
 const voice=createVoice(context),input=voice.input;voice.output.connect(context.destination);
 let stream,source,wanted=false,attempt=0;
 function close(){attempt++;source?.disconnect();source=null;stream?.getTracks().forEach(track=>{track.onended=null;track.stop();});stream=null;}
 async function open(){
  close();const mine=attempt,id=chosen();
  try{
   if(!navigator.mediaDevices?.getUserMedia)throw new Error('The microphone only works when the TV page is opened at http://localhost.');
   // Call processing (echo cancelling, noise gate, auto gain) mangles singing and adds delay.
   const audio={echoCancellation:false,noiseSuppression:false,autoGainControl:false};
   let next;
   try{next=await navigator.mediaDevices.getUserMedia({audio:id?{...audio,deviceId:{exact:id}}:audio});}
   catch(e){if(!id||!['OverconstrainedError','NotFoundError'].includes(e.name))throw e;next=await navigator.mediaDevices.getUserMedia({audio});}  // the remembered one is unplugged
   if(mine!==attempt){next.getTracks().forEach(track=>track.stop());return;}
   stream=next;source=context.createMediaStreamSource(stream);source.connect(input);
   const track=stream.getAudioTracks()[0];track.onended=()=>{close();onError('The microphone was disconnected. Turn it off and on to retry.');};
   onError('');
   const devices=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='audioinput');
   if(mine===attempt)onDevices(devices,track.getSettings().deviceId);
  }catch(e){if(mine===attempt)onError(e.name==='NotAllowedError'?'Microphone blocked. Allow it in the browser, then turn it off and on.':`Microphone: ${e.message}`);}
 }
 return {
  apply(state){
   const on=voice.apply(state);
   if(on!==wanted){wanted=on;if(on)open();else{close();onError('');}}
  },
  choose(id){try{localStorage.setItem(DEVICE,id);}catch{}if(wanted)open();},
 };
}
