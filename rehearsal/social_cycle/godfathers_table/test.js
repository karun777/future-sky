"use strict";
const assert=require("node:assert/strict");
const {test}=require("node:test");
const T=require("./engine.js");
function random(seed) {
  return ()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/2**32;};
}
function fixture(hand,pile) {
  const s=T.deal(null,random(4));
  Object.assign(s,{turn:0,opening:false,trump:0,pile,owner:pile.length?7:-1});
  s.hands[0]=hand;
  return s;
}
test("two distinct packs and two jokers, balanced rotating deal, opening rules and first-hand trump",()=>{
  const trumps=new Set();
  for(let seed=1;seed<=48;seed++) {
    const s=T.deal(null,random(seed));
    assert.equal(new Set(s.hands.flat()).size,106);
    assert.deepEqual(s.hands.map(h=>h.length),[14,14,13,13,13,13,13,13]);
    assert.equal(s.hands.flat().filter(T.joker).length,2);
    trumps.add(s.trump);
    const opener=s.hands.findIndex(h=>h.includes(0)||h.includes(52));
    assert.equal(s.turn,opener);
    assert(T.options(s,s.turn).every(p=>p.some(c=>c===0||c===52)));
    const n=T.deal({...s,phase:"settled",order:[0,1,2,3,4,5,6,7]},random(seed+1));
    assert.deepEqual(n.hands.map(h=>h.length),[13,14,14,13,13,13,13,13]);
  }
  assert.equal(trumps.size,4);
});
test("same-size covers, strict rank, and only all-trump plays change group",()=>{
  const s=fixture([0,52,1,53,4,56,49,101,104],[44,45]);
  assert(T.legal(s,0,[0,52])); // Both copies of 3♣ beat a mixed pair of aces.
  assert(!T.legal(s,0,[0,1])); assert(!T.legal(s,0,[0,0])); assert(!T.legal(s,0,[0]));
  assert(T.options(s,0).some(p=>p.includes(0)&&p.includes(52)));
  s.pile=[0,52];
  assert(!T.legal(s,0,[49,101])); // Two off-suit 2s lose to trump.
  assert(!T.legal(s,0,[0,52])); assert(T.legal(s,0,[4,56]));
  assert(T.legal(s,0,[104])); assert(!T.legal(s,0,[104,0]));
  const eight=fixture([0,1,2,3,52,53,54,55],[]);
  assert(T.legal(eight,0,eight.hands[0]));
});
test("either joker wipes every pile size, clears passes, and leads or hands off on going out",()=>{
  for(const j of [104,105]) for(let count=1;count<=8;count++) {
    const pile=[4,5,6,7,56,57,58,59].slice(0,count);
    const s=fixture([j,16],pile);s.passed=[1,2,3];
    T.play(s,0,[j]);assert.equal(s.turn,0);assert.deepEqual(s.pile,[]);assert.deepEqual(s.passed,[]);
    assert.equal(s.blackout.count,count);
    const last=fixture([j],pile);last.passed=[1,2];T.play(last,0,[j]);
    assert.equal(last.turn,1);assert.deepEqual(last.order,[0]);
  }
});
test("ordinary passes last until the pile clears, then the clockwise seat inherits a vacated lead",()=>{
  const s=fixture([0,8],[]);s.hands[1]=[12];T.play(s,0,[0]);T.play(s,1,[12]);
  for(const seat of [2,3,4,5,6,7,0]) T.pass(s,seat);
  assert.equal(s.turn,2);assert.deepEqual(s.passed,[]);assert.deepEqual(s.pile,[]);
  assert.throws(()=>T.pass(s,2));
});
test("mandatory best-for-worst swaps precede the president’s call; middle hands stay intact",()=>{
  const prior={phase:"settled",dealer:2,hand:3,order:[5,2,1,0,3,7,6,4],history:[],tenure:1};
  const s=T.deal(prior,random(65)),before=s.hands.map(h=>[...h]);
  assert.equal(s.trump,null);assert.throws(()=>T.chooseTrump(s,5,2));T.exchange(s);
  for(const [high,low,n] of [[5,4,2],[2,6,1]]) {
    const best=before[low].slice(-n),worst=before[high].slice(0,n);
    assert.deepEqual(s.receipts[high],{other:low,sent:worst,got:best});
    assert.deepEqual(s.receipts[low],{other:high,sent:best,got:worst});
    assert.deepEqual(s.hands[high],T.sort(before[high].slice(n).concat(best)));
    assert.deepEqual(s.hands[low],T.sort(before[low].slice(0,-n).concat(worst)));
  }
  assert.deepEqual(T.sort([52,49,104,105,0,50]),[0,52,49,50,104,105]);
  for(const i of [1,0,3,7]) {assert.deepEqual(s.hands[i],before[i]);assert.equal(s.receipts[i],null);}
  assert.equal(new Set(s.hands.flat()).size,106);assert.throws(()=>T.exchange(s));
  assert.throws(()=>T.chooseTrump(s,2,0));assert.throws(()=>T.chooseTrump(s,5,4));
  assert.equal(T.options(s,5).length,0);T.chooseTrump(s,5,3);assert.equal(s.trump,3);assert.equal(s.turn,5);assert.throws(()=>T.chooseTrump(s,5,2));
});
test("512 complete hands settle all eight factions, with retained and displaced chairs",()=>{
  let retained=0,displaced=0,blackouts=0;
  for(let seed=1;seed<=64;seed++) {
    const rand=random(seed);let prior=null;
    for(let hand=1;hand<=8;hand++) {
      const s=T.deal(prior,rand);
      if(prior) {T.exchange(s);T.chooseTrump(s,s.turn,T.preferredTrump(s.hands[s.turn]));}
      let turns=0;
      while(s.phase==="play") {
        assert(++turns<900);const p=T.suggest(s,s.turn);
        if(p){if(T.joker(p[0]))blackouts++;T.play(s,s.turn,p);}else T.pass(s,s.turn);
      }
      assert.equal(s.phase,"settled");assert.equal(new Set(s.order).size,8);
      assert.equal(s.hands.filter(h=>h.length).length,1);assert.equal(s.history.at(-1).hand,hand);
      assert.equal(s.history.at(-1).previous,prior?.order[0]??null);
      if(prior?.order[0]===s.order[0]) {retained++;assert.equal(s.tenure,prior.tenure+1);}
      else {if(prior)displaced++;assert.equal(s.tenure,1);}
      prior=s;
    }
  }
  assert(retained>0 && displaced>0 && blackouts>512);
});
