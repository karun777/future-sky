const F=Formation, canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d'),keys=new Set();
const flightRecord = document.querySelector('#flight-record');
let s=F.create(),paused=Boolean(flightRecord);
if (flightRecord) {
 flightRecord.addEventListener('submit', () => {
  paused = true;
  const {coherence, worst} = F.measure(s);
  flightRecord.elements.flight.value = JSON.stringify({
   ticks: s.tick, disturbed: s.disturbed, coherence, worst
  });
 });
}
const colors=['#eab76b','#ef4444','#fb923c','#4ade80','#38bdf8','#818cf8','#c084fc'];
const controls=['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','a','d','w','s'];
addEventListener('keydown',e=>{if(controls.includes(e.key)){e.preventDefault();keys.add(e.key)}});
addEventListener('keyup',e=>keys.delete(e.key));addEventListener('blur',()=>{keys.clear();paused=true});
document.querySelector('#disturb').onclick=()=>F.disturb(s);
document.querySelector('#reset').onclick=()=>{s=F.create();keys.clear()};
document.querySelector('#pause').onclick=()=>{paused=!paused;keys.clear()};
function draw(){
 let w=canvas.width;ctx.clearRect(0,0,w,w);
 ctx.strokeStyle='#36516b';ctx.beginPath();s.ships.forEach((p,i)=>{if(i===0)ctx.moveTo(p.x*w,p.y*w);else ctx.lineTo(p.x*w,p.y*w)});ctx.closePath();ctx.stroke();
 s.ships.forEach((p,i)=>{let [x,y]=F.target(i,s.tick*F.DT);ctx.strokeStyle=colors[i];ctx.setLineDash([4,5]);ctx.beginPath();ctx.arc(x*w,y*w,16,0,Math.PI*2);ctx.stroke();ctx.setLineDash([]);ctx.fillStyle=colors[i];ctx.beginPath();ctx.moveTo(p.x*w,p.y*w-13);ctx.lineTo(p.x*w+12,p.y*w+9);ctx.lineTo(p.x*w,p.y*w+4);ctx.lineTo(p.x*w-12,p.y*w+9);ctx.closePath();ctx.fill();ctx.fillText(String(i+1),p.x*w+15,p.y*w)});
 let m=F.measure(s);document.querySelector('#meter').value=m.coherence;document.querySelector('#status').textContent=(paused?'Paused · ':'')+'Spatial coherence '+Math.round(m.coherence*100)+'% · Largest deviation '+Math.round(m.worst*100)+'% of field';
 document.querySelector('#pause').textContent=paused?'Resume':'Pause';
 if (flightRecord) flightRecord.querySelector('button').disabled = s.tick === 0;
}
setInterval(()=>{if(!paused)F.step(s,{x:Number(keys.has('d')||keys.has('ArrowRight'))-Number(keys.has('a')||keys.has('ArrowLeft')),y:Number(keys.has('s')||keys.has('ArrowDown'))-Number(keys.has('w')||keys.has('ArrowUp'))});draw()},50);draw();
