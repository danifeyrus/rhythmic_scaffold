"""
compare.py — сравнение двух CSV после сессий

Использование:
    python compare.py music_session.csv silence_session.csv
"""

import csv, sys

def load(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))

def mean(xs): return sum(xs) / len(xs) if xs else 0.0
def std(xs):
    if len(xs) < 2: return 0.0
    m = mean(xs)
    return (sum((x - m)**2 for x in xs) / (len(xs)-1)) ** 0.5

def analyse(rows):
    act = [float(r["activity"]) for r in rows]
    jit = [float(r["jitter"])   for r in rows]
    fat = [float(r["fatigue"])  for r in rows]
    sts = [r["state"]           for r in rows]
    n   = len(rows)
    mid = n // 2
    return {
        "minutes"        : round(n / 60, 1),
        "activity"       : f"{mean(act):.3f} ± {std(act):.3f}",
        "jitter"         : f"{mean(jit):.3f} ± {std(jit):.3f}",
        "fatigue"        : f"{mean(fat):.3f} ± {std(fat):.3f}",
        "fatigue_growth" : round(mean(fat[mid:]) - mean(fat[:mid]), 3),
        "% FLOW"         : round(100 * sts.count("FLOW")   / n, 1),
        "% STUCK"        : round(100 * sts.count("STUCK")  / n, 1),
        "% TIRED"        : round(100 * sts.count("TIRED")  / n, 1),
    }

if len(sys.argv) != 3:
    print("Uso: python compare.py music.csv silence.csv")
    sys.exit(1)

music_rows   = load(sys.argv[1])
silence_rows = load(sys.argv[2])

m = analyse(music_rows)
s = analyse(silence_rows)

print()
print(f"  {'METRIC':<20}  {'MUSIC':>16}  {'SILENCE':>16}  {'NOTE'}")
print("  " + "─" * 70)
notes = {
    "activity"       : "higher = more productive",
    "jitter"         : "lower = more regular typing",
    "fatigue"        : "lower = less tired",
    "fatigue_growth" : "lower = fatigue builds slower  ← key",
    "% FLOW"         : "higher = better",
    "% STUCK"        : "lower = better",
    "% TIRED"        : "lower = better",
}
for key in m:
    mv, sv = str(m[key]), str(s[key])
    print(f"  {key:<20}  {mv:>16}  {sv:>16}  {notes.get(key,'')}")
print()
