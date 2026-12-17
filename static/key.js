// Key change for both stems. Three paths, all equally late, so switching between them never jumps:
//   dry     the song untouched, at its original key
//   stretch Signalsmith Stretch (spectral, WASM)
//   grains  the older granular shifter (pitch.js), used when the other can't load and to compare against
// Whoever shows something in time with the music subtracts `latency` from its position.
import SignalsmithStretch from './vendor/signalsmith-stretch.mjs';
// Blocks this dense keep low notes within 5 cents; the library's default (120/30) strays by up to 25 (bench/key.mjs).
export const STRETCH={blockMs:140,intervalMs:10,splitComputation:false};
const GRAIN_DELAY=.03;  // pitch.js: half a grain on average
const FADE=.015;  // time constant of the switch between paths; settled in about 60 ms
const params=new URLSearchParams(globalThis.location?.search);
export async function createKey(context,{engine=params.get('key-engine')||'stretch'}={}){
 const input=context.createGain(),output=context.createGain(),paths={};let stretch,grains;
 const path=(name,seconds,node)=>{
  const gain=context.createGain();gain.gain.value=name==='dry'?1:0;
  let from=input;
  if(seconds>0){const delay=context.createDelay(1);delay.delayTime.value=seconds;from.connect(delay);from=delay;}
  if(node){from.connect(node);from=node;}
  from.connect(gain).connect(output);paths[name]=gain.gain;
 };
 if(engine!=='granular')try{stretch=await SignalsmithStretch(context,{numberOfInputs:1,numberOfOutputs:1,outputChannelCount:[2]});await stretch.configure(STRETCH);}catch(e){stretch=null;console.warn('Signalsmith Stretch unavailable; using the granular shifter',e);}
 let latency=stretch?await stretch.latency():0;
 try{await context.audioWorklet.addModule('/static/pitch.js');grains=new AudioWorkletNode(context,'pitch-shifter',{outputChannelCount:[2]});latency||=GRAIN_DELAY;}catch(e){console.warn('Granular shifter unavailable',e);}
 if(stretch)path('stretch',0,stretch);
 if(grains)path('grains',latency-GRAIN_DELAY,grains);
 path('dry',latency);
 let key=0,timer;
 const show=(name,when=context.currentTime)=>{for(const [other,gain] of Object.entries(paths)){gain.cancelScheduledValues(0);gain.setTargetAtTime(other===name?1:0,when,FADE);}};
 return {input,output,latency,engine:stretch?'stretch':grains?'granular':'none',
  set(semitones){
   if(semitones===key)return;
   const from=key;key=semitones;clearTimeout(timer);
   if(!semitones){
    show('dry');
    // Let the fade finish, then rest: an inactive stretcher costs almost nothing.
    if(stretch)timer=setTimeout(()=>stretch.schedule({active:false}),300);
    return;
   }
   if(stretch){
    stretch.schedule({active:true,semitones});  // between two keys, its overlapping blocks blend by themselves
    if(!from)show('stretch',context.currentTime+latency+.02);  // it starts empty: stay on dry until it has sound
   }else if(grains){grains.parameters.get('ratio').value=2**(semitones/12);if(!from)show('grains');}
  }};
}
