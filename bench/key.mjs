// Old against new key change, on signals whose right answer is known.  node bench/key.mjs [--json]
import {shift,RATE} from './engines.mjs';
const {STRETCH}=await import('../static/key.js');
const KEYS=[-6,-4,-2,-1,1,2,4,6],TONES=[98,110,131,147,175,196,220,294,440],SECONDS=4;
const stereo=f=>{const a=Float32Array.from({length:RATE*SECONDS},(_,i)=>f(i/RATE,i));return [a,a.slice()];};
const sine=hz=>stereo(t=>.3*Math.sin(2*Math.PI*hz*t));
const power=(x,from,to)=>{let s=0;for(let i=from;i<to;i++)s+=x[i]*x[i];return s/(to-from);};
// Loudness swing of what should be a steady tone, in dB.
function wobble(x){const e=[];for(let i=RATE;i+960<RATE*3.8;i+=480)e.push(power(x,i,i+960));return 10*Math.log10(Math.max(...e)/Math.max(1e-12,Math.min(...e)));}
// Pitch error from interpolated zero crossings.
function cents(x,hz){
 let first,last,turns=-1;
 for(let i=RATE;i<RATE*3.8;i++)if(x[i]<0&&x[i+1]>=0){last=i-x[i]/(x[i+1]-x[i]);first??=last;turns++;}
 return 1200*Math.log2(turns*RATE/(last-first)/hz);
}
// Drum-like hits over a quiet chord: the level just before each hit against the hit itself. Higher than the
// original's means a hit is smeared, or heard twice.
const hits=(()=>{let seed=7;const noise=()=>(seed=seed*16807%2147483647)/1073741823-1;return stereo(t=>{const s=t%.5;return .05*Math.sin(2*Math.PI*220*t)+.05*Math.sin(2*Math.PI*331*t)+(s<.08?.5*noise()*Math.exp(-s*60):0);});})();
function early(x,latency){const r=[];for(let n=2;n<7;n++){const at=Math.round((n*.5+latency)*RATE);r.push(power(x,at-1440,at-240)/power(x,at,at+1440));}return 10*Math.log10(mean(r));}
const max=a=>Math.max(...a),mean=a=>a.reduce((x,y)=>x+y,0)/a.length,results={original:{early:early(hits[0],0)}},run=(engine,x,key)=>shift(engine,x,key,engine==='stretch'?STRETCH:undefined);
for(const engine of ['granular','stretch']){
 const rows=[];let load=[],worst=0,latency;
 for(const key of KEYS){
  const w=[],c=[];
  for(const hz of TONES){const r=await run(engine,sine(hz),key);w.push(wobble(r.out[0]));c.push(Math.abs(cents(r.out[0],hz*2**(key/12))));load.push(r.load);worst=Math.max(worst,r.worst);latency=r.latency;}
  const drum=await run(engine,hits,key);
  rows.push({key,wobble:max(w),wobbleMean:mean(w),cents:max(c),early:early(drum.out[0],latency)});
 }
 // One burst of a 440 Hz tone, off-grid: when it comes out, and how long it lasts.
 const burst=stereo(t=>t>=1&&t<2?.3*Math.sin(2*Math.PI*440*t):0),lengths=[],middles=[];
 for(const key of KEYS){const {out:[x]}=await run(engine,burst,key);const e=[];for(let i=0;i+240<x.length;i+=240)e.push(power(x,i,i+240));const on=e.map((p,i)=>p>max(e)/8?i:-1).filter(i=>i>=0);lengths.push((on.at(-1)-on[0]+1)*.005);middles.push((on.at(-1)+on[0]+1)/2*.005-1.5);}
 // Sliding the key: no sudden level change when it moves mid-note.
 const moved=await run(engine,sine(220),[[0,2],[2,4]]);let dip=1;const steady=power(moved.out[0],RATE,RATE*1.8);
 for(let i=RATE*1.9;i<RATE*2.5;i+=480)dip=Math.min(dip,power(moved.out[0],i,i+960)/steady);
 const same=await run(engine,sine(220),0);
 results[engine]={latency,rows,wobble:max(rows.map(r=>r.wobble)),wobbleMean:mean(rows.map(r=>r.wobbleMean)),cents:max(rows.map(r=>r.cents)),early:max(rows.map(r=>r.early)),
  burstError:max(lengths.map(l=>Math.abs(l-1))),middle:mean(middles),changeDip:10*Math.log10(dip),load:mean(load),worst};
}
if(process.argv.includes('--json'))console.log(JSON.stringify(results));
else{
 const {granular:a,stretch:b}=results,row=(name,f,unit='')=>console.log(name.padEnd(44),`${f(a)}${unit}`.padStart(12),`${f(b)}${unit}`.padStart(12));
 console.log(''.padEnd(44),'granular'.padStart(12),'stretch'.padStart(12));
 row('Loudness swing on a steady tone, worst',r=>r.wobble.toFixed(1),' dB');row('  mean',r=>r.wobbleMean.toFixed(2),' dB');
 for(const key of KEYS)row(`  worst at ${key>0?'+':''}${key}`,r=>r.rows.find(x=>x.key===key).wobble.toFixed(1),' dB');
 row('Pitch error, worst',r=>r.cents.toFixed(2),' cents');row(`Level before a drum hit (original ${results.original.early.toFixed(1)})`,r=>r.early.toFixed(1),' dB');
 row('1 s note, worst length error',r=>(r.burstError*1000).toFixed(0),' ms');row('Reported delay',r=>(r.latency*1000).toFixed(0),' ms');row('Measured delay',r=>(r.middle*1000).toFixed(0),' ms');
 row('Deepest dip on a key change mid-note',r=>r.changeDip.toFixed(1),' dB');row('CPU, one core',r=>(r.load*100).toFixed(2),' %');row('99.9th percentile block (limit 2.67)',r=>r.worst.toFixed(2),' ms');
}
