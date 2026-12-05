// Isolated formation exercise; normalized coordinates, not orbital physics.
(function(root){
const N=7, DT=0.05, clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
function create(){
 return {tick:0, disturbed:false, ships:Array.from({length:N},(_,i)=>({id:i,x:0.5+0.24*Math.sin(i*2*Math.PI/N),y:0.5-0.24*Math.cos(i*2*Math.PI/N),vx:0,vy:0,controller:i===0?'local':'simulation'}))};
}
function target(i,t){let a=i*2*Math.PI/N+t*0.12;return [0.5+0.24*Math.sin(a),0.5-0.24*Math.cos(a)]}
function measure(s){
 let errors=s.ships.map((p,i)=>{let [x,y]=target(i,s.tick*DT);return Math.hypot(p.x-x,p.y-y)});
 return {errors,coherence:clamp(1-errors.reduce((a,b)=>a+b,0)/N/0.24,0,1),worst:Math.max(...errors)};
}
function step(s,input={}){
 s.tick++;
 for(const p of s.ships){
  let [x,y]=target(p.id,s.tick*DT);
  let u=p.controller==='local'?[clamp(input.x||0,-1,1),clamp(input.y||0,-1,1)]:[clamp((x-p.x)*8,-1,1),clamp((y-p.y)*8,-1,1)];
  p.vx=0.82*p.vx+0.18*u[0]*0.3;p.vy=0.82*p.vy+0.18*u[1]*0.3;
  p.x=clamp(p.x+p.vx*DT,0.04,0.96);p.y=clamp(p.y+p.vy*DT,0.04,0.96);
 }
 return measure(s);
}
function disturb(s){if(s.disturbed)return false;s.disturbed=true;s.ships[3].x=clamp(s.ships[3].x+0.22,0.04,0.96);s.ships[0].x=clamp(s.ships[0].x-0.15,0.04,0.96);return true}
const api={create,target,measure,step,disturb,DT,N};if(typeof module!=='undefined')module.exports=api;else root.Formation=api;
})(globalThis);
