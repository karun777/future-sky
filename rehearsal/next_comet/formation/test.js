const assert=require('node:assert/strict'),F=require('./engine');
let s=F.create();assert.equal(s.ships.length,7);assert.equal(s.ships.filter(p=>p.controller==='simulation').length,6);assert.equal(F.measure(s).coherence,1);
let before=s.ships[0].x;F.step(s,{x:1});assert(s.ships[0].x>before);
assert(F.disturb(s));assert(!F.disturb(s));let initial=F.measure(s).errors[3];
for(let i=0;i<100;i++)F.step(s);
assert(F.measure(s).errors[3]<initial);
assert(s.ships.every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)));
console.log('Formation checks passed: seven ships, six simulations, independent input, disturbance, simulated recovery.');
