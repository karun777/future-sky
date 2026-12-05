"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const T=Table, who=i=>T.seats[i].name;
  const saveKey="future-sky.godfathers-table.v2", controlsKey=saveKey+".humans";
  function read(key) {
    try { return JSON.parse(localStorage.getItem(key)); } catch { return null; }
  }
  function write(key,value) {
    try { localStorage.setItem(key,JSON.stringify(value)); } catch { /* In-memory play still works. */ }
  }
  function node(tag,cls,text) {
    const el=document.createElement(tag);
    if(cls) el.className=cls;
    if(text!==undefined) el.textContent=text;
    return el;
  }
  let s=read(saveKey);
  if(s?.version!==2 || s.hands?.length!==8 || !Array.isArray(s.history) ||
     !["play","exchange","trump","settled"].includes(s.phase)) s=T.deal();
  const savedHumans=read(controlsKey);
  let humans=Array.isArray(savedHumans)?T.seats.map((_,i)=>i).filter(i=>savedHumans.includes(i)):[];
  if(!humans.length) humans=[0];
  let revealed=null, selected=[], plays=[], ledgerView="hand", timer=null;
  const actor=()=>["play","trump"].includes(s.phase)?s.turn:null;
  const controlling=()=>humans.includes(actor());
  const covered=()=>humans.length>1 && controlling() && revealed!==actor();
  const viewSeat=()=>humans.length===1?humans[0]:(controlling() && !covered()?actor():null);
  const canPlay=()=>s.phase==="play" && controlling() && !covered();
  const quantity=n=>["","single","pair","triple"][n]||n+" of a kind";
  function transition(action) {
    const before=s.phase, priorActor=actor();
    action();
    if(priorActor!==actor()) revealed=null;
    selected=[];write(saveKey,s);render();
    if(before==="play" && s.phase==="settled") {
      const last=s.history.at(-1);
      window.dispatchEvent(new CustomEvent("future-sky:social-cycle:chair-settled",{detail:{
        table:"lower-docks",hand:last.hand,holder:who(last.winner),faction:T.seats[last.winner].faction,
        previous:last.previous===null?null:who(last.previous),tenure:last.tenure,trump:T.suitNames[last.trump],
        order:last.order.map((id,i)=>({name:who(id),faction:T.seats[id].faction,title:T.titles[i]}))
      }}));
    }
  }
  function cardEl(c,interactive) {
    const k=T.suit(c), wild=T.joker(c), deck=T.pack(c)===1?"I":"II";
    const el=node(interactive?"button":"span","card "+(wild?"joker":"suit-"+k)+(k===s.trump?" trump":""));
    el.setAttribute("aria-label",(wild?"Blackout joker":T.ranks[T.rank(c)]+" of "+T.suitNames[k])+
      ", pack "+deck+(k===s.trump?", trump":""));
    const corner=node("span","corner",wild?"JK":T.ranks[T.rank(c)]);
    corner.append(node("small","",wild?"✴":T.suits[k]));
    el.append(corner,node("span","card-edition",deck),node("span","card-print",wild?"Blackout":T.suitPrints[k]));
    if(interactive) {
      el.dataset.card=c;
      el.setAttribute("aria-pressed",String(selected.includes(c)));
      el.setAttribute("aria-disabled",String(!plays.some(p=>p.includes(c))));
      el.onclick=()=>choose(c);
    }
    return el;
  }
  function choose(c) {
    if(!canPlay()) return;
    if(selected.includes(c)) selected=selected.filter(value=>value!==c);
    else {
      const candidates=plays.filter(p=>p.includes(c));
      if(!candidates.length) return;
      const combined=[...selected,c];
      selected=candidates.some(p=>combined.every(value=>p.includes(value)))?combined:[c];
    }
    renderHand(c);renderCommands();
  }
  function renderHand(focus) {
    const hand=$("hand"), oldFocus=document.activeElement?.dataset?.card, seat=viewSeat();
    hand.replaceChildren();$("receipt").replaceChildren();
    if(seat===null) {
      $("seatTitle").textContent="Shared console";$("handName").textContent="Hands covered";$("handCount").textContent="";
      const stage=node("div","covered");
      if(covered()) stage.append(node("b","",who(actor())),document.createTextNode("Pass the console to "+T.seats[actor()].faction+"."));
      else stage.textContent=s.phase==="play" || s.phase==="trump"?"The table is playing.":"Eight faction seats at the table.";
      hand.append(stage);return;
    }
    const cards=s.hands[seat], position=s.order.indexOf(seat);
    const title=position>=0?T.titles[position]:(s.oldOrder.length?T.titles[s.oldOrder.indexOf(seat)]:"");
    $("seatTitle").textContent="Your seat · "+T.seats[seat].faction;
    $("handName").textContent=who(seat)+(title?" · "+title:"");
    $("handCount").textContent=cards.length+" "+(cards.length===1?"card":"cards");
    const width=hand.clientWidth-18, cardWidth=innerWidth>=1450?89:81;
    const overlap=cards.length>1?Math.max(3,(cards.length*cardWidth-width)/(cards.length-1)):0;
    hand.style.setProperty("--overlap",Math.ceil(overlap)+"px");
    cards.forEach((c,i)=>{
      const el=cardEl(c,true),offset=i-(cards.length-1)/2;
      el.style.setProperty("--tilt",offset*.32+"deg");
      el.style.setProperty("--rise",Math.abs(offset)*.52+"px");
      hand.append(el);
    });
    if(!cards.length) hand.append(node("div","covered","Your cards are down. "+T.titles[position]+"."));
    const id=focus??oldFocus;
    if(id!==undefined) hand.querySelector('[data-card="'+Number(id)+'"]')?.focus({preventScroll:true});
    const receipt=s.receipts[seat];
    if(receipt) {
      const details=node("details");details.open=s.phase==="trump";
      details.append(node("summary","","Tribute with "+who(receipt.other)),node("p","","Gave "+T.labels(receipt.sent)+" · Received "+T.labels(receipt.got)));
      $("receipt").append(details);
    }
  }
  function renderSeats() {
    $("bankLeft").replaceChildren();$("bankRight").replaceChildren();
    T.seats.forEach((seat,i)=>{
      const active=actor()===i, pos=s.order.indexOf(i), passed=s.passed.includes(i);
      const tile=node("div","seat"+(active?" active":"")+(passed?" passed":""));
      const block=node("div");
      const status=pos>=0?T.titles[pos]:s.hands[i].length+" left"+(passed?" · passed":active?" · turn":"");
      block.append(node("h3","",seat.name),node("div","faction",seat.faction),node("span","seat-state",status));
      const mark=node("span","sigil",seat.mark);mark.setAttribute("aria-hidden","true");
      tile.append(mark,block);$(i<4?"bankLeft":"bankRight").append(tile);
    });
  }
  function renderCentre() {
    const el=$("centre");el.replaceChildren();
    $("centreInfo").textContent=s.phase==="play"?(s.pile.length?"Current pile":"Open pile"):"Between hands";
    if(s.phase==="play") {
      if(s.pile.length) {
        const pile=node("div","pile");
        pile.style.setProperty("--pile-overlap",Math.max(15,Math.ceil((s.pile.length*71-el.clientWidth+28)/Math.max(1,s.pile.length-1)))+"px");
        s.pile.forEach((c,i)=>{const card=cardEl(c,false);card.style.setProperty("--tilt",(i-(s.pile.length-1)/2)*2.5+"deg");pile.append(card);});
        el.append(pile,node("div","pile-caption",who(s.owner)+" · "+quantity(s.pile.length)+(T.allTrump(s.pile,s.trump)?" · trump":"")));
      } else if(s.blackout) {
        const panel=node("div","flash");
        panel.append(node("span","eyebrow","Joker · Pack "+(s.blackout.pack===1?"I":"II")),node("h2","","Blackout"),
          node("p","",who(s.blackout.seat)+" clears the pile. "+who(s.turn)+" leads."));
        el.append(panel);
      } else el.append(node("div","pile-caption empty-caption",s.opening?who(s.turn)+" opens with 3♣":who(s.turn)+" has the fresh lead"));
      return;
    }
    const panel=node("div","centre-panel");
    if(s.phase==="settled") {
      panel.append(node("span","new-chair","Hand "+s.hand+" settled"),
        node("h2","",who(s.order[0])+(s.oldOrder[0]===s.order[0]?" keeps the chair":" takes the chair")));
      const list=node("div","results");
      s.order.forEach((seat,i)=>{const row=node("span");row.append(node("b","",String(i+1)),document.createTextNode(who(seat)));list.append(row);});
      panel.append(list);
    } else if(s.phase==="exchange") {
      panel.append(node("div","new-chair","Before the lead"),node("h2","","Tribute is due"),
        node("p","",who(s.oldOrder[7])+" ↔ "+who(s.oldOrder[0])+" · two cards"),
        node("p","",who(s.oldOrder[6])+" ↔ "+who(s.oldOrder[1])+" · one card"));
    } else {
      panel.append(node("div","new-chair","Tribute settled"),node("h2","",who(s.turn)+" calls trump"));
      if(controlling() && !covered()) {
        const choices=node("div","trump-choice");
        T.suits.forEach((suit,k)=>{const b=node("button","",suit+" "+T.suitNames[k]);b.dataset.suit=k;b.onclick=()=>transition(()=>T.chooseTrump(s,s.turn,k));choices.append(b);});
        panel.append(choices);
      } else panel.append(node("p","","The Godfather chooses after inspecting the exchanged hand."));
    }
    el.append(panel);
  }
  function renderLedger() {
    $("playTab").setAttribute("aria-pressed",String(ledgerView==="hand"));$("historyTab").setAttribute("aria-pressed",String(ledgerView==="history"));
    const list=$("entries");list.replaceChildren();
    const rows=ledgerView==="hand"?s.log.slice().reverse().map(e=>[e.who,e.what]):
      s.history.slice().reverse().map(h=>["Hand "+h.hand,who(h.winner)+(h.winner===h.previous?" holds for "+h.tenure+" hands.":h.previous===null?" takes the first chair.":" takes the chair from "+who(h.previous)+".")]);
    if(!rows.length) rows.push(["Succession","First out claims the chair."]);
    rows.forEach(([by,what])=>{const li=node("li");li.append(node("b","",by),document.createTextNode(what));list.append(li);});
    const last=s.log.at(-1);$("lastEntry").textContent=last.who+" · "+last.what;
  }
  function renderCommands() {
    const action=$("actionBtn"),pass=$("passBtn"),hint=$("hintBtn");
    pass.hidden=hint.hidden=s.phase!=="play"||covered();
    pass.disabled=!canPlay()||!s.pile.length;hint.disabled=!plays.length;
    action.hidden=false;
    let title,prompt,verb,enabled;
    if(covered()) {
      title="Seat handover";prompt="Only "+who(actor())+" should reveal this hand.";verb="Reveal hand";enabled=true;
    } else if(s.phase==="settled") {
      title="Hand settled";prompt="The finish order sets tribute on the next deal.";verb="Deal next hand";enabled=true;
    } else if(s.phase==="exchange") {
      title="Tribute due";prompt="Strongest cards go up. Weakest come back down.";verb="Exchange tribute";enabled=true;
    } else if(s.phase==="trump") {
      title="Call trump";prompt=controlling()?"Inspect your hand, then select a suit above.":who(s.turn)+" is choosing a suit.";
      action.hidden=true;
    } else if(canPlay()) {
      title="Your turn";verb="Play cards";enabled=T.legal(s,s.turn,selected);
      if(s.opening) prompt="Lead the 3♣, alone or with other threes.";
      else if(!s.pile.length) prompt="Lead a single or a set of matching ranks.";
      else if(!plays.length) prompt="No legal cover. Pass to sit out until the pile clears.";
      else prompt="Cover the "+quantity(s.pile.length)+", play a joker, or pass.";
      if(selected.length) {
        prompt+=" Selected "+T.labels(selected)+".";
        if(T.joker(selected[0])) verb="Play blackout";
      }
    } else {
      title="At the table";prompt=who(s.turn)+" is choosing a play.";verb="Play cards";enabled=false;
    }
    $("turnLabel").textContent=title;$("prompt").textContent=prompt;
    if(verb) action.textContent=verb;
    action.disabled=!enabled;
    const summary=title+". "+prompt;if($("announce").textContent!==summary) $("announce").textContent=summary;
  }
  function schedule() {
    clearTimeout(timer);
    if(actor()===null || controlling() || $("rules").open || $("seats").open) return;
    timer=setTimeout(()=>{
      const seat=s.turn;
      if(s.phase==="trump") {transition(()=>T.chooseTrump(s,seat,T.preferredTrump(s.hands[seat])));return;}
      const cards=T.suggest(s,seat);
      transition(()=>cards?T.play(s,seat,cards):T.pass(s,seat));
    },s.blackout?1160:humans.some(i=>s.hands[i].length && !s.passed.includes(i))?610:290);
  }
  function render() {
    $("handNo").textContent=String(s.hand).padStart(2,"0");
    $("trumpRead").textContent=s.trump===null?"Pending":T.suits[s.trump]+" "+T.suitNames[s.trump];
    const chair=s.order[0]??s.oldOrder[0];
    $("chairRead").textContent=chair===undefined?"Unclaimed":who(chair)+" · "+T.seats[chair].faction;
    plays=canPlay()?T.options(s,s.turn):[];
    renderSeats();renderCentre();renderHand();renderLedger();renderCommands();schedule();
  }
  function act() {
    if($("actionBtn").disabled || $("actionBtn").hidden) return;
    if(covered()) {revealed=actor();render();return;}
    if(s.phase==="settled") {transition(()=>{s=T.deal(s);ledgerView="hand";});return;}
    if(s.phase==="exchange") {transition(()=>T.exchange(s));return;}
    if(canPlay()) transition(()=>T.play(s,s.turn,selected));
  }
  $("actionBtn").onclick=act;
  $("passBtn").onclick=()=>{if(!$("passBtn").disabled) transition(()=>T.pass(s,s.turn));};
  $("hintBtn").onclick=()=>{if(canPlay()) {selected=T.suggest(s,s.turn,plays)||[];renderHand();renderCommands();}};
  $("rulesBtn").onclick=()=>{$("rules").showModal();clearTimeout(timer);};
  $("rules").addEventListener("close",schedule);
  function checks() {return [...$("seatList").querySelectorAll("input")];}
  function countChecked() {$("applySeats").disabled=!checks().some(el=>el.checked);}
  $("seatsBtn").onclick=()=>{
    $("seatList").replaceChildren();
    T.seats.forEach((seat,i)=>{
      const label=node("label"),check=node("input");check.type="checkbox";check.value=i;check.checked=humans.includes(i);check.onchange=countChecked;
      label.append(check,document.createTextNode(" "+seat.name),node("small","",seat.faction));$("seatList").append(label);
    });
    countChecked();$("seats").showModal();clearTimeout(timer);
  };
  $("soloBtn").onclick=()=>{checks().forEach(el=>el.checked=el.value==="0");countChecked();};
  $("allBtn").onclick=()=>{checks().forEach(el=>el.checked=true);countChecked();};
  $("applySeats").onclick=()=>{
    const chosen=checks().filter(el=>el.checked).map(el=>Number(el.value));if(!chosen.length)return;
    humans=chosen;write(controlsKey,chosen);selected=[];revealed=null;$("seats").close();render();
  };
  $("seats").addEventListener("close",schedule);
  $("playTab").onclick=()=>{ledgerView="hand";renderLedger();};
  $("historyTab").onclick=()=>{ledgerView="history";renderLedger();};
  document.addEventListener("keydown",e=>{
    if(e.repeat || e.ctrlKey || e.altKey || e.metaKey || $("rules").open || $("seats").open) return;
    if(e.key.toLowerCase()==="p" && canPlay() && s.pile.length) {e.preventDefault();$("passBtn").click();}
    if(e.key==="Enter" && (e.target.dataset?.card!==undefined || e.target===document.body) && !$("actionBtn").disabled && !covered()) {
      e.preventDefault();act();
    }
  });
  window.addEventListener("resize",()=>{renderHand();renderCentre();});
  write(saveKey,s);render();
})();
