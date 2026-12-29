"""Opt-in translation of an already resolved MFG state, independent of animation.

Gains from SKYRIM_KISS_FACIAL_FORENSICS_REPORT.md section 11. Input is a
snapshot of active controls, e.g. {"E10":40, "M0":100}. Reconstructing reset
and layer history, gaze and OStim-native expressions is outside this function.
"""

GAINS = {
    "P0": {2:50}, "P1": {2:100}, "P2": {45:100},
    "P5": {8:50,31:50,2:25}, "P7": {23:50,12:40,35:40,2:10},
    "P8": {8:40,31:40,2:25},
    "M0": {18:100}, "M1": {41:100}, "M2": {13:50,16:50}, "M3": {36:50,39:50},
    "M12": {10:50,18:20,4:10}, "M13": {33:50,41:20,27:10},
    "E10": {17:50,40:50,4:20,27:20},
    "E4": {3:40,26:40,14:25,37:25,19:20,42:20,2:20},
    "E5": {0:25,14:20,37:20}, "E3": {5:40,28:40,14:20,37:20},
}


def approximate(state):
    weights, omitted = {}, []
    multiple = sum(key.startswith("E") and bool(v) for key,v in state.items()) > 1
    for key,value in state.items():
        reason = None
        if key not in GAINS:
            reason = "unmapped"
        elif key.startswith("E") and multiple:
            reason = "ambiguous expression override"
        elif type(value) not in (int,float) or not 0 <= value <= 100:
            reason = "invalid intensity"
        if reason:
            omitted.append(dict(control=key,value=value,reason=reason))
            continue
        for target,gain in GAINS[key].items():
            weights[target] = weights.get(target,0)+gain*value/100
    return dict(morphs={i:min(100,round(v)) for i,v in weights.items()},omitted=omitted)
