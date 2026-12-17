// Runs the two key-change worklets outside a browser, one 128-sample block at a time as Web Audio does.
export const RATE=48000,BLOCK=128;
const registered={};
globalThis.sampleRate=RATE;globalThis.currentTime=0;
globalThis.AudioWorkletProcessor=class{constructor(){this.port={onmessage:null,postMessage:m=>this.reply?.(m)};}};
globalThis.registerProcessor=(name,type)=>registered[name]=type;
await import('../static/pitch.js');
await import('../static/vendor/signalsmith-stretch.mjs');

async function stretch(config){
 const node=new registered['signalsmith-stretch']({numberOfInputs:1,numberOfOutputs:1,outputChannelCount:[2]});
 const waiting={};node.reply=([id,value])=>waiting[id]?.(value);
 await new Promise(done=>waiting.ready=done);
 let id=0;const call=(...args)=>new Promise(done=>{waiting[id]=done;node.port.onmessage({data:[id++,...args]});});
 if(config)await call('configure',config);
 return {node,latency:await call('latency'),key:semitones=>call('schedule',{active:true,semitones})};
}
function granular(){
 const node=new registered['pitch-shifter']();let ratio=1;
 return {node,latency:.03,parameters:()=>({ratio:[ratio]}),key:semitones=>{ratio=2**(semitones/12);}};
}
// Shift stereo samples. `key` is semitones, or [[seconds, semitones], …] to change it on the way.
export async function shift(engine,channels,key,config){
 globalThis.currentTime=0;
 const unit=engine==='granular'?granular():await stretch(config),changes=Array.isArray(key)?[...key]:[[0,key]];
 const length=channels[0].length,out=channels.map(()=>new Float32Array(length)),times=[];
 for(let at=0;at+BLOCK<=length;at+=BLOCK){
  globalThis.currentTime=at/RATE;
  while(changes.length&&changes[0][0]<=at/RATE)unit.key(changes.shift()[1]);
  const output=channels.map(()=>new Float32Array(BLOCK)),began=performance.now();
  unit.node.process([channels.map(c=>c.subarray(at,at+BLOCK))],[output],unit.parameters?.()||{});
  times.push(performance.now()-began);output.forEach((o,c)=>out[c].set(o,at));
 }
 times.splice(0,400);times.sort((a,b)=>a-b);
 return {out,latency:unit.latency,load:times.reduce((a,b)=>a+b,0)/times.length/(BLOCK/RATE*1000),worst:times[Math.floor(times.length*.999)]};
}
