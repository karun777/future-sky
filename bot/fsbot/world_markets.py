"""Multi-asset settlement. Triton cash stays in the existing character purse."""
from copy import deepcopy
import hashlib
import hmac
import json
import secrets
import time

from fsbot.bar_shop import balances

CURRENCIES = {
    "triton": "Triton credits", "earth": "Earth dollars", "favour": "favours",
    "contract": "contract claims", "egg": "dragon eggs", "seam": "seam marks",
}
SYNDICATE = "faction:seam-assembly"
TRADER = "faction:dock-exchange"
DDL = """
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(uid TEXT, faction TEXT, PRIMARY KEY(uid,faction));
CREATE TABLE IF NOT EXISTS accounts(owner TEXT, asset TEXT, qty INTEGER NOT NULL CHECK(qty>=0),
 PRIMARY KEY(owner,asset));
CREATE TABLE IF NOT EXISTS postings(id TEXT PRIMARY KEY, lines TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS undertakings(uid TEXT PRIMARY KEY, stage TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quotes(uid TEXT PRIMARY KEY, ticket TEXT UNIQUE, room TEXT, give_asset TEXT,
 give_qty INTEGER, take_asset TEXT, take_qty INTEGER, expires INTEGER);
CREATE TABLE IF NOT EXISTS market_calls(id TEXT PRIMARY KEY, uid TEXT, reply TEXT);
"""
def pc(uid):
    return "character:"+uid


class Markets:
    def __init__(self, fabric, storage, *, clock=time.time):
        self.fabric, self.storage, self.clock = fabric, storage, clock
        with fabric.transaction() as db:
            db.executescript(DDL)
            db.executemany("INSERT OR IGNORE INTO assets VALUES (?,?)", CURRENCIES.items())
            self._post(db, "opening/assembly", [(SYNDICATE,"seam",32768)])
            self._post(db, "opening/exchange", [(TRADER,"triton",24000),(TRADER,"earth",4000)])
            for uid,ch in storage.characters.items():
                if isinstance(ch,dict):
                    self._recover(db,uid)

    def _post(self, db, key, lines):
        body = json.dumps(lines,separators=(",",":"))
        existing = db.execute("SELECT lines FROM postings WHERE id=?", (key,)).fetchone()
        if existing:
            if existing[0] != body:
                raise ValueError("Settlement reference conflicts with an earlier payment.")
            return False
        for owner,asset,qty in lines:
            if type(qty) is not int or not qty or not db.execute("SELECT 1 FROM assets WHERE id=?", (asset,)).fetchone():
                raise ValueError("Invalid settlement.")
            old = db.execute("SELECT qty FROM accounts WHERE owner=? AND asset=?", (owner,asset)).fetchone()
            new = (old[0] if old else 0) + qty
            if new < 0:
                raise ValueError("There are insufficient funds for settlement.")
            db.execute("INSERT OR REPLACE INTO accounts VALUES (?,?,?)", (owner,asset,new))
        db.execute("INSERT INTO postings VALUES (?,?)", (key,body))
        return True

    def register_asset(self, asset, label):
        """Trusted authoring. Issuers may introduce an independent unit."""
        if not asset or not label:
            raise ValueError("An asset needs a stable key and label.")
        with self.fabric.transaction() as db:
            db.execute("INSERT INTO assets VALUES (?,?)", (asset,label))

    def settle(self, reference, faction, recipient, asset, quantity):
        """A trusted script transfers an issued asset from a funded faction."""
        if not reference or type(quantity) is not int or quantity<=0:
            raise ValueError("Invalid payment")
        if not recipient.startswith(("faction:","character:")) or recipient=="faction:"+faction:
            raise ValueError("Invalid payee")
        if recipient.startswith("character:") and (asset=="triton" or recipient[10:] not in self.storage.characters):
            raise ValueError("Native cash must settle through the existing purse.")
        with self.fabric.transaction() as db:
            return self._post(db,"settle/"+reference,[("faction:"+faction,asset,-quantity),(recipient,asset,quantity)])

    def issue(self, reference, faction, asset, quantity):
        if not reference or type(quantity) is not int or quantity<=0:
            raise ValueError("Invalid treasury issue")
        with self.fabric.transaction() as db:
            return self._post(db,"issue/"+reference,[("faction:"+faction,asset,quantity)])

    def authorise_book(self,uid,faction):
        with self.fabric.transaction() as db:
            db.execute("INSERT OR IGNORE INTO members VALUES (?,?)", (uid,faction))

    def _recover(self,db,uid):
        # JSON is atomically replaced before SQLite commits. Reapply the saved side
        # exactly once following a crash between those two durable boundaries.
        saved = self.storage.characters[uid].get("extra",{}).get("market_settlement")
        if saved and self._post(db,saved["id"],saved["lines"]):
            db.execute("DELETE FROM quotes WHERE uid=? AND ticket=?", (uid,saved["ticket"]))
            db.execute("INSERT OR IGNORE INTO market_calls VALUES (?,?,?)", (saved["call"],uid,saved["reply"]))

    def statement(self, uid, faction=""):
        ch = self.storage.characters[uid]
        owner = pc(uid)
        values = []
        if faction:
            with self.fabric.transaction() as db:
                if not db.execute("SELECT 1 FROM members WHERE uid=? AND faction=?", (uid,faction)).fetchone():
                    raise ValueError("You do not hold that faction's books.")
            owner = "faction:"+faction
        else:
            cash,tab = balances(ch)
            values.append(f"{cash} Triton credits")
            if tab:
                values.append(f"{tab} restricted Neptune Lounge bar credits")
        with self.fabric.transaction() as db:
            self._recover(db,uid)
            values += [f"{n} {label}" for label,n in db.execute(
                "SELECT assets.label,qty FROM accounts JOIN assets ON assets.id=accounts.asset WHERE owner=? ORDER BY asset", (owner,))]
        return " · ".join(values) or "No accounts opened."

    def rates(self,room,now):
        epoch = int(now)//300
        digest = hmac.new(self.fabric.key,f"market/{epoch}".encode(),hashlib.sha256).digest()
        if room == "dock_gate":
            return {("earth","triton"): (1,1+digest[0]%6), ("triton","earth"): (2+digest[0]%6,1)}
        if room == "neptune_lounge" and digest[1]%3:
            return {("seam","triton"): (2,1+digest[2]%13)}
        return {}

    def undertaking_stage(self, uid):
        with self.fabric.transaction() as db:
            row = db.execute("SELECT stage FROM undertakings WHERE uid=?", (uid,)).fetchone()
        return row[0] if row else None

    def command(self, uid, args, call):
        room = self.storage.characters[uid].get("current_room")
        if self.storage.characters[uid].get("in_cube"):
            room = ""
        now = int(self.clock())
        needs_trim = False
        if args==["mine"]:
            from fsbot.world_fabric import allows
            local = [("room",room),("sequence","asteroid-partnership")]
            needs_trim = (not allows(self.fabric,local,{"measure":"resonance","reference":[2,1],"minimum":0.72})
                          and self.fabric.voice("room",room)==1)
        with self.fabric.transaction() as db:
            self._recover(db,uid)
            old = db.execute("SELECT uid,reply FROM market_calls WHERE id=?", (call,)).fetchone()
            if old:
                if old[0] != uid:
                    raise ValueError("This receipt belongs to another traveller.")
                return old[1]
            rates = self.rates(room,now)
            job = db.execute("SELECT stage FROM undertakings WHERE uid=?", (uid,)).fetchone()
            stage = job[0] if job else None
            if not args:
                listings = [f"{x} {CURRENCIES[a]} for {y} {CURRENCIES[b]} (market quote {a} {b})" for (a,b),(x,y) in rates.items()]
                if room == "dock_gate" and stage is None:
                    listings.append("Seam Assembly offers eight seam marks for an asteroid core. Type market sign.")
                if stage == "signed":
                    listings.append("Operate the sampling tug at Stardock Overlook with market mine.")
                if stage == "drifting":
                    listings.append("The tug is drifting off the seam. Use market trim at Stardock Overlook.")
                if stage == "loaded":
                    listings.append("Bring the core manifest to Dock Gate and type market deliver.")
                return "\n".join(listings) or "No trader is quoting here."
            if args == ["sign"] and room == "dock_gate" and stage is None:
                db.execute("INSERT INTO undertakings VALUES (?,'signed')", (uid,))
                reply = "You countersign with the Seam Assembly. Their sampling tug answers to the Stardock Overlook console."
            elif args == ["mine"] and room == "lounge_stardock_overlook" and stage == "signed":
                if needs_trim:
                    db.execute("UPDATE undertakings SET stage='drifting' WHERE uid=?", (uid,))
                    reply = "The drill skates across the seam. Fire the lateral thruster with market trim."
                    db.execute("INSERT INTO market_calls VALUES (?,?,?)", (call,uid,reply))
                    return reply
                db.execute("UPDATE undertakings SET stage='loaded' WHERE uid=?", (uid,))
                reply = "You steady the tug against the tumbling rock. A core seats in the return cradle. Customs needs the manifest at Dock Gate."
            elif args == ["trim"] and room == "lounge_stardock_overlook" and stage == "drifting":
                db.execute("UPDATE undertakings SET stage='loaded' WHERE uid=?", (uid,))
                reply = "A short burn settles the drill. The cradle locks around the core. File the manifest at Dock Gate."
            elif args == ["deliver"] and room == "dock_gate" and stage == "loaded":
                self._post(db,"asteroid/"+uid,[(SYNDICATE,"seam",-8),(pc(uid),"seam",8)])
                db.execute("UPDATE undertakings SET stage='paid' WHERE uid=?", (uid,))
                reply = "Customs stamps the core manifest. The Seam Assembly pays eight seam marks into your account."
            elif len(args)==3 and args[0]=="quote":
                pair = tuple(args[1:])
                if pair not in rates:
                    raise ValueError("No trader here is quoting that pair.")
                give,take = rates[pair]
                ticket = secrets.token_hex(5)
                db.execute("INSERT OR REPLACE INTO quotes VALUES (?,?,?,?,?,?,?,?)",
                           (uid,ticket,room,pair[0],give,pair[1],take,now+60))
                reply = f"Give {give} {CURRENCIES[pair[0]]} for {take} {CURRENCIES[pair[1]]}. To accept within sixty seconds, type market trade {ticket}."
            elif len(args)==2 and args[0]=="trade":
                ticket = args[1]
                row = db.execute("SELECT give_asset,give_qty,take_asset,take_qty FROM quotes WHERE uid=? AND ticket=? AND room=? AND expires>?",
                                 (uid,ticket,room,now)).fetchone()
                if not row:
                    raise ValueError("That quote is no longer available here.")
                a,x,b,y = row
                lines = [(TRADER,b,-y),(TRADER,a,x)]
                cash_change = 0
                for asset,qty in ((a,-x),(b,y)):
                    if asset == "triton":
                        cash_change += qty
                    else:
                        lines.append((pc(uid),asset,qty))
                key = "fx/"+uid+"/"+ticket
                reply = f"Settled. You paid {x} {CURRENCIES[a]} and received {y} {CURRENCIES[b]}."
                self._post(db,key,lines)
                db.execute("DELETE FROM quotes WHERE uid=?", (uid,))
                if cash_change:
                    original = self.storage.characters[uid]
                    cash,_ = balances(original)
                    if cash+cash_change < 0:
                        raise ValueError("You have insufficient Triton credits.")
                    updated = deepcopy(original)
                    updated["credits"] = cash+cash_change
                    updated.setdefault("extra",{})["market_settlement"] = dict(
                        id=key,lines=lines,ticket=ticket,call=call,reply=reply)
                    self.storage.characters[uid] = updated
                    try:
                        self.storage.save_characters()
                    except Exception:
                        self.storage.characters[uid] = original
                        raise
            else:
                raise ValueError("That contract or exchange is unavailable here. Type market for the local offers.")
            db.execute("INSERT INTO market_calls VALUES (?,?,?)", (call,uid,reply))
            return reply
