"""Public authored balance rules. The caller supplies world observations."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Balance:
    grace: int
    entropy: int

    def check(self, minimum=0, *, grace_weight=1, entropy_weight=1):
        return self.grace * grace_weight - self.entropy * entropy_weight >= minimum


def allows(fabric, scopes, rule):
    if not isinstance(rule, dict):
        raise ValueError("A balance rule must be an object")
    if "all" in rule or "any" in rule:
        op = "all" if "all" in rule else "any"
        children = rule[op]
        if not isinstance(children,list) or not children:
            raise ValueError("A compound balance rule needs conditions")
        return (all if op=="all" else any)(allows(fabric,scopes,c) for c in children)
    balance = fabric.balance(scopes)
    measure = rule.get("measure","balance")
    floor = rule.get("minimum",0)
    if not isinstance(floor,(int,float)) or isinstance(floor,bool) or not math.isfinite(floor):
        raise ValueError("Invalid balance threshold")
    if measure=="balance":
        return balance.check(floor, grace_weight=rule.get("grace_weight",1),
                             entropy_weight=rule.get("entropy_weight",1))
    # The author supplies a local reference or relationship. A quiet room
    # with no evidence cannot establish resonance by passing a zero test.
    if measure=="resonance":
        target = rule.get("reference",[1,1])
        if not isinstance(target,list) or len(target)!=2 or not all(type(x) is int and x>=0 for x in target):
            raise ValueError("Invalid resonance reference")
        length = math.hypot(balance.grace,balance.entropy)*math.hypot(*target)
        return bool(length and (balance.grace*target[0]+balance.entropy*target[1])/length>=floor)
    if measure in {"coherence","parallelism","harmony","progressive_peace"}:
        return fabric.relationship(scopes,measure,rule.get("interval",0),floor)
    raise ValueError("Unknown authored measure")
