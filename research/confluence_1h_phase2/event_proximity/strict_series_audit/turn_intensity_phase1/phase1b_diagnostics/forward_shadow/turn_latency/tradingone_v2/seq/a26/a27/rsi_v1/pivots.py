"""Strict five-bar pivots, identical usable levels to seq.Frame, without M15 rebuilds."""
from copy import deepcopy
from ....maths import M


def advance(state, row):
    t = int(row[0])
    if state.get("last") is not None and t != state["last"]+M:
        raise ValueError("M15_PIVOT_GAP")
    record = dict(available_at=t+M, close=float(row[4]),
                  known_high=deepcopy(state.get("high")), known_low=deepcopy(state.get("low")))
    window = state.get("window", [])+[list(row)]
    if len(window) >= 5:
        five = window[-5:]
        center = five[2]
        for name, col, side in (("high",2,1),("low",3,-1)):
            others = [r[col] for i,r in enumerate(five) if i != 2]
            if all(side*center[col] > side*x for x in others):
                state[name] = dict(price=float(center[col]), pivot_at=int(center[0]), known_at=t+M)
    state["window"], state["last"], state["record"] = window[-4:], t, record
    return record
