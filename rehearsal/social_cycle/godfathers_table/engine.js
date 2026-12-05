/* The Lower Docks table. Card IDs distinguish physical copies in the two packs. */
"use strict";
const Table = (() => {
  const ranks = ["3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2"];
  const suits = ["♣", "♦", "♥", "♠"];
  const suitNames = ["Clubs", "Diamonds", "Hearts", "Spades"];
  const suitPrints = ["Passage", "Domefront", "Terrace", "Flight deck"];
  const seats = [
    {name:"Efiishent", faction:"Free Pilots", mark:"✧"},
    {name:"Mother Latch", faction:"Berthkeepers", mark:"⌑"},
    {name:"Silk Venn", faction:"The Quiet Wire", mark:"≋"},
    {name:"Ninepins", faction:"Black Freight", mark:"⠿"},
    {name:"Auntie Ash", faction:"Glass Salvage", mark:"◇"},
    {name:"Low Cantor", faction:"Sump Choir", mark:"≡"},
    {name:"Morrow", faction:"Cold Ledger", mark:"⊞"},
    {name:"Sister Hex", faction:"Hatch Union", mark:"⬡"}
  ];
  const titles = ["Godfather", "Underboss", "Third seat", "Fourth seat", "Fifth seat", "Sixth seat", "Runner", "Fall Guy"];
  const pairs = [[0, 7, 2], [1, 6, 1]];
  const joker = c => c >= 104;
  const rank = c => joker(c) ? 13 : Math.floor((c % 52) / 4);
  const suit = c => joker(c) ? -1 : c % 4;
  const pack = c => joker(c) ? c-103 : 1+Math.floor(c/52);
  const label = c => joker(c) ? "Joker" : ranks[rank(c)] + suits[suit(c)];
  const labels = cards => cards.map(label).join(" ");
  const sort = hand => hand.sort((a,b) => rank(a)-rank(b) || suit(a)-suit(b) || a-b);
  const threeClubs = c => c===0 || c===52;
  const allTrump = (cards,trump) => cards.length>0 && cards.every(c => !joker(c) && suit(c)===trump);
  const name = id => seats[id].name;

  function nextSeat(after, eligible) {
    for (let step=1; step<=seats.length; step++) {
      const seat=(after+step)%seats.length;
      if (eligible(seat)) return seat;
    }
    return -1;
  }
  function log(s, who, what) {
    s.log.push({who, what});
    if (s.log.length>256) s.log.shift();
  }
  function deal(prior=null, random=Math.random) {
    if (prior && prior.phase!=="settled") throw Error("Finish the hand before dealing.");
    const deck=Array.from({length:106}, (_,i)=>i);
    for (let i=deck.length-1; i>0; i--) {
      const j=Math.floor(random()*(i+1));
      [deck[i],deck[j]]=[deck[j],deck[i]];
    }
    const dealer=prior ? (prior.dealer+1)%seats.length : seats.length-1;
    const hands=seats.map(()=>[]);
    deck.forEach((c,i)=>hands[(dealer+1+i)%seats.length].push(c));
    hands.forEach(sort);
    const s={version:2, hand:(prior?.hand||0)+1, dealer, hands, phase:prior?"exchange":"play",
      oldOrder:prior?[...prior.order]:[], order:[], pile:[], owner:-1, passed:[], opening:!prior,
      turn:prior?prior.order[0]:nextSeat(dealer,i=>hands[i].some(threeClubs)),
      trump:prior?null:Math.floor(random()*4), receipts:seats.map(()=>null), blackout:null,
      history:[...(prior?.history||[])], tenure:prior?.tenure||0, log:[]};
    log(s,"Dealer",prior?"Tribute due. The chair calls trump after the exchange.":
      suitNames[s.trump]+" drawn as trump. "+name(s.turn)+" opens with 3♣.");
    return s;
  }
  function exchange(s) {
    if (s.phase!=="exchange") throw Error("Tribute has already been settled.");
    for (const [highPos,lowPos,n] of pairs) {
      const high=s.oldOrder[highPos], low=s.oldOrder[lowPos];
      const least=s.hands[high].slice(0,n), best=s.hands[low].slice(-n);
      s.hands[high]=sort(s.hands[high].filter(c=>!least.includes(c)).concat(best));
      s.hands[low]=sort(s.hands[low].filter(c=>!best.includes(c)).concat(least));
      s.receipts[high]={other:low,sent:least,got:best};
      s.receipts[low]={other:high,sent:best,got:least};
      log(s,"Dealer",name(high)+" and "+name(low)+" exchange "+n+(n===1?" card":" cards")+" each.");
    }
    s.phase="trump";
  }
  function chooseTrump(s,seat,trump) {
    if (s.phase!=="trump" || seat!==s.oldOrder[0] || !Number.isInteger(trump) || trump<0 || trump>3)
      throw Error("Only the reigning Godfather can call trump after tribute.");
    s.trump=trump;
    s.phase="play";
    log(s,name(seat),"Calls "+suitNames[trump]+" and leads.");
  }
  function preferredTrump(hand) {
    const scores=suits.map(()=>0);
    for (const c of hand) if (!joker(c)) scores[suit(c)] += 2 + rank(c)/20;
    return scores.indexOf(Math.max(...scores));
  }
  function legal(s,seat,cards) {
    if (s.phase!=="play" || seat!==s.turn || !cards.length || cards.length>8 ||
        new Set(cards).size!==cards.length || !cards.every(c=>s.hands[seat].includes(c))) return false;
    if (s.opening && !cards.some(threeClubs)) return false;
    if (cards.some(joker)) return cards.length===1;
    if (!cards.every(c=>rank(c)===rank(cards[0]))) return false;
    if (!s.pile.length) return true;
    if (cards.length!==s.pile.length) return false;
    const trumpPlay=allTrump(cards,s.trump), trumpPile=allTrump(s.pile,s.trump);
    return trumpPlay!==trumpPile ? trumpPlay : rank(cards[0])>rank(s.pile[0]);
  }

  // Both copies of a rank matter: a mixed pair and an all-trump pair have different strength.
  function options(s,seat) {
    if (s.phase!=="play" || seat!==s.turn) return [];
    const byRank=Array.from({length:14},()=>[]);
    s.hands[seat].forEach(c=>byRank[rank(c)].push(c));
    const plays=[];
    for (const group of byRank) {
      for (let bits=1; bits<2**group.length; bits++) {
        const cards=group.filter((_,i)=>bits & (1<<i));
        if (legal(s,seat,cards)) plays.push(cards);
      }
    }
    return plays;
  }
  function settle(s) {
    s.order.push(s.hands.findIndex(h=>h.length));
    s.phase="settled"; s.turn=-1;
    const winner=s.order[0], previous=s.oldOrder[0]??null;
    s.tenure=previous===winner?s.tenure+1:1;
    s.history.push({hand:s.hand,winner,previous,order:[...s.order],tenure:s.tenure,trump:s.trump});
    if(s.history.length>48) s.history.shift();
    log(s,"Dealer",name(winner)+(winner===previous?" keeps":" takes")+" the chair.");
  }
  function clearPile(s,owner) {
    s.turn=s.hands[owner].length?owner:nextSeat(owner,i=>s.hands[i].length);
    s.pile=[]; s.passed=[]; s.owner=-1;
    log(s,"Dealer","Pile cleared. "+name(s.turn)+" leads.");
  }
  function advance(s,after) {
    const next=nextSeat(after,i=>s.hands[i].length && i!==s.owner && !s.passed.includes(i));
    if (next<0) clearPile(s,s.owner);
    else s.turn=next;
  }
  function play(s,seat,cards) {
    if (!legal(s,seat,cards)) throw Error("That play does not meet the lead.");
    const nuke=joker(cards[0]);
    s.blackout=nuke?{seat,pack:pack(cards[0]),count:s.pile.length}:null;
    s.hands[seat]=s.hands[seat].filter(c=>!cards.includes(c));
    s.opening=false; s.pile=sort([...cards]); s.owner=seat;
    log(s,name(seat),nuke?"Joker. Blackout clears the pile.":labels(s.pile));
    if (!s.hands[seat].length) {
      s.order.push(seat);
      log(s,name(seat),"Goes out · "+titles[s.order.length-1]+".");
      if(s.order.length===seats.length-1) {if(nuke){s.pile=[];s.passed=[];s.owner=-1;}settle(s);return;}
    }
    if (nuke) clearPile(s,seat);
    else advance(s,seat);
  }
  function pass(s,seat) {
    if (s.phase!=="play" || seat!==s.turn || !s.pile.length) throw Error("A fresh pile needs a lead.");
    s.passed.push(seat); log(s,name(seat),"Passes."); advance(s,seat);
  }
  function suggest(s,seat,plays=options(s,seat)) {
    if(!plays.length) return null;
    const win=plays.find(p=>p.length===s.hands[seat].length);
    if(win) return win;
    const score=cards=>{
      if(joker(cards[0])) return 55;
      const r=rank(cards[0]), held=s.hands[seat].filter(c=>rank(c)===r).length;
      return r+(held-cards.length)*1.8-cards.length*1.9 + cards.filter(c=>suit(c)===s.trump).length*3;
    };
    return plays.reduce((best,p)=>score(p)<score(best)?p:best);
  }
  return {ranks,suits,suitNames,suitPrints,seats,titles,joker,rank,suit,pack,label,labels,sort,allTrump,
    deal,exchange,chooseTrump,preferredTrump,legal,options,play,pass,suggest};
})();
if(typeof module!=="undefined" && module.exports) module.exports=Table;
