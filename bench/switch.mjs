// The path switching in static/key.js, with a stand-in for Web Audio.
import assert from 'node:assert/strict';
const {createKey}=await import('../static/key.js');
const said=[],gains=[];
const param=()=>({value:0,goal:null,at:null,cancelScheduledValues(){},setTargetAtTime(v,t){this.goal=v;this.at=t;}});
const unit=extra=>({connect(next){this.next=next;return next;},...extra});
class Node{constructor(context,name){if(context.broken)throw new Error('no worklets');Object.assign(this,unit());this.name=name;this.parameters=new Map([['ratio',param()]]);
 this.port={postMessage:([id,method,...args])=>{said.push([method,...args]);queueMicrotask(()=>this.port.onmessage({data:[id,method==='latency'?.14:null]}));}};
 if(name==='signalsmith-stretch')setTimeout(()=>this.port.onmessage({data:['ready',{latency:1,configure:1,schedule:2}]}));}}
globalThis.AudioWorkletNode=Node;
const fake=(broken=false)=>{gains.length=0;said.length=0;return {broken,currentTime:10,audioWorklet:{async addModule(){if(broken)throw new Error('no worklets');}},
 createGain(){const g=unit({gain:param()});gains.push(g);return g;},createDelay(){return unit({delayTime:param()});}};};
const scheduled=()=>said.filter(m=>m[0]==='schedule').map(m=>m[1]);
let key=await createKey(fake(),{engine:'stretch'}),[,,stretch,grains,dry]=gains;
assert.equal(key.latency,.14);assert.equal(key.engine,'stretch');assert.equal(dry.gain.value,1);
key.set(0);assert.equal(scheduled().length,0,'the original key needs no processing');
key.set(2);assert.deepEqual(scheduled(),[{active:true,semitones:2}]);
assert.equal(stretch.gain.goal,1);assert.equal(dry.gain.goal,0);assert.ok(stretch.gain.at>=10.14,'waits until the stretcher has sound');
key.set(2);assert.equal(scheduled().length,1,'state updates repeat the same key');
key.set(0);key.set(-3);await new Promise(done=>setTimeout(done,400));
assert.equal(scheduled().at(-1).active,true,'a quick return must not be put to sleep');
key.set(0);assert.equal(dry.gain.goal,1);await new Promise(done=>setTimeout(done,400));assert.equal(scheduled().at(-1).active,false);
key=await createKey(fake(),{engine:'granular'});assert.equal(key.engine,'granular');assert.equal(key.latency,.03);
console.warn=()=>{};
key=await createKey(fake(true),{engine:'stretch'});assert.equal(key.engine,'none');assert.equal(key.latency,0);key.set(3);
assert.equal(gains.at(-1).gain.goal,null,'without worklets the song keeps playing as it is');
