"""Summarise merged tracker CSVs into JSON behaviour profiles.

Reads 03_Merged_files/YYYY/MM/*.csv (1-min samples) and writes, per tracker,
the distribution of Angolo Target / Angolo attuale / (attuale-target) in every
5-minute slot of the day, per month and over all months.

Percentiles come from histograms (p05/p50/p95) so partial-coverage days and
outliers do not distort the "normal" band; min/max are kept alongside.

Output: 03_Merged_files/_summary_json/
    index.json                  trackers, months, schema
    months/YYYY-MM.json         per tracker x slot stats for that month
    tracker_profiles.json       same, pooled over all months
    fleet_profile.json          per month x slot, all trackers pooled
    tracker_month_summary.json  one scalar row per tracker per month
"""
import json
import os
import re
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "03_Merged_files")
OUT = os.path.join(ROOT, "_summary_json")

S = 288                      # 5-minute slots per day
SERIES = ["target", "actual", "delta"]
ANG_LO, ANG_STEP, ANG_BINS = 0.0, 1.0, 180      # 0..180 deg
DEL_LO, DEL_STEP, DEL_BINS = -20.0, 0.5, 80     # -20..+20 deg
MAXT = 1000                  # tracker slots preallocated (739 seen)
Q = (0.05, 0.5, 0.95)


def new_acc():
    n = MAXT * S * 3
    return {
        "n": np.zeros(n, np.int64),
        "s": np.zeros(n, np.float64),
        "s2": np.zeros(n, np.float64),
        "mn": np.full(n, np.inf),
        "mx": np.full(n, -np.inf),
        "days": np.zeros(MAXT * S, np.int32),
        "hang": np.zeros(MAXT * S * 2 * ANG_BINS, np.uint32),
        "hdel": np.zeros(MAXT * S * DEL_BINS, np.uint32),
    }


def add_acc(dst, src):
    for k in ("n", "s", "s2", "days", "hang", "hdel"):
        dst[k] += src[k]
    np.minimum(dst["mn"], src["mn"], out=dst["mn"])
    np.maximum(dst["mx"], src["mx"], out=dst["mx"])


def prep(d, tidx):
    """Add tid / minute-of-day / slot / series columns; extend the tracker index.

    A tracker is (NCU, TCU): TC 04 carries its Angolo Target, TC 05 its Angolo
    attuale. 370 trackers, of which 02-005 has no target channel at all.
    """
    d = d[d.Valore.notna() & (d.Valore != 0)]   # exactly 0 deg = comms error, not an angle
    key = d.NCU * 1000 + d.TCU
    for k in pd.unique(key):
        if k not in tidx:
            tidx[k] = len(tidx)
    d["tid"] = key.map(tidx).astype(np.int32)
    ts = d.Timestamp
    d["mod"] = (ts.str.slice(11, 13).astype(np.int32) * 60
                + ts.str.slice(14, 16).astype(np.int32))
    d["slot"] = (d["mod"] // 5).astype(np.int32)
    d["series"] = np.where(d.Parametro.astype(str) == "Angolo Target", 0, 1).astype(np.int32)
    return d


def read_day(path, tidx):
    return prep(pd.read_csv(
        path,
        usecols=["NCU", "TCU", "TC", "Parametro", "Timestamp", "Valore"],
        dtype={"NCU": "int32", "TCU": "int32", "TC": "int32",
               "Parametro": "category", "Valore": "float64"},
    ), tidx)


def accumulate(acc, d):
    t = d[d.series == 0][["tid", "mod", "slot", "Valore"]]
    a = d[d.series == 1][["tid", "mod", "Valore"]]
    m = t.merge(a, on=["tid", "mod"], suffixes=("_t", "_a"))
    dl = pd.DataFrame({"tid": m.tid, "slot": m.slot, "series": 2,
                       "Valore": m.Valore_a - m.Valore_t})

    long = pd.concat([d[["tid", "slot", "series", "Valore"]], dl], ignore_index=True)
    long["v2"] = long.Valore * long.Valore
    g = (long.groupby(["tid", "slot", "series"], sort=False, observed=True)
              .agg(n=("Valore", "count"), s=("Valore", "sum"), s2=("v2", "sum"),
                   mn=("Valore", "min"), mx=("Valore", "max"))
              .reset_index())

    flat = (g.tid.values * S + g.slot.values) * 3 + g.series.values  # unique per file
    acc["n"][flat] += g.n.values
    acc["s"][flat] += g.s.values
    acc["s2"][flat] += g.s2.values
    acc["mn"][flat] = np.minimum(acc["mn"][flat], g.mn.values)
    acc["mx"][flat] = np.maximum(acc["mx"][flat], g.mx.values)

    ts_flat = np.unique(g.tid.values * S + g.slot.values)
    acc["days"][ts_flat] += 1                                    # one file == one day

    ang = long[long.series < 2]
    b = np.clip(((ang.Valore.values - ANG_LO) / ANG_STEP).astype(np.int64), 0, ANG_BINS - 1)
    idx = ((ang.tid.values * S + ang.slot.values) * 2 + ang.series.values) * ANG_BINS + b
    u, c = np.unique(idx, return_counts=True)
    acc["hang"][u] += c.astype(np.uint32)

    b = np.clip(((dl.Valore.values - DEL_LO) / DEL_STEP).astype(np.int64), 0, DEL_BINS - 1)
    idx = (dl.tid.values * S + dl.slot.values) * DEL_BINS + b
    u, c = np.unique(idx, return_counts=True)
    acc["hdel"][u] += c.astype(np.uint32)


def pctiles(hist, lo, step):
    """hist (..., B) -> dict q -> value at that quantile (bin midpoint)."""
    tot = hist.sum(-1)
    cum = np.cumsum(hist, axis=-1)
    out = {}
    for q in Q:
        i = (cum < (tot * q)[..., None]).sum(-1)
        i = np.clip(i, 0, hist.shape[-1] - 1)
        out[q] = np.where(tot > 0, lo + (i + 0.5) * step, np.nan)
    return out


def r(a, nd=2):
    return [None if not np.isfinite(v) else round(float(v), nd) for v in a]


def build(acc, ntr):
    """-> per-tracker dict, fleet-level dict, per-tracker scalar summary."""
    n = acc["n"].reshape(MAXT, S, 3)[:ntr]
    s = acc["s"].reshape(MAXT, S, 3)[:ntr]
    s2 = acc["s2"].reshape(MAXT, S, 3)[:ntr]
    mn = acc["mn"].reshape(MAXT, S, 3)[:ntr]
    mx = acc["mx"].reshape(MAXT, S, 3)[:ntr]
    days = acc["days"].reshape(MAXT, S)[:ntr]
    hang = acc["hang"].reshape(MAXT, S, 2, ANG_BINS)[:ntr]
    hdel = acc["hdel"].reshape(MAXT, S, DEL_BINS)[:ntr]

    with np.errstate(invalid="ignore", divide="ignore"):
        mean = s / n
        var = np.maximum(s2 / n - mean ** 2, 0)
        std = np.sqrt(var)
    pa = pctiles(hang, ANG_LO, ANG_STEP)
    pd_ = pctiles(hdel, DEL_LO, DEL_STEP)

    per_tracker, scalars = {}, {}
    for i in range(ntr):
        act = np.nonzero(n[i, :, 1] > 0)[0]
        if act.size == 0:
            continue
        rec = {"slots": act.tolist(), "days": days[i, act].tolist(),
               "n": n[i, act, 1].astype(int).tolist()}
        for si, name in enumerate(SERIES[:2]):
            rec[name] = {
                "p05": r(pa[0.05][i, act, si], 1),
                "p50": r(pa[0.5][i, act, si], 1),
                "p95": r(pa[0.95][i, act, si], 1),
                "min": r(mn[i, act, si], 1),
                "max": r(mx[i, act, si], 1),
                "mean": r(mean[i, act, si], 1),
            }
        rec["delta"] = {
            "p05": r(pd_[0.05][i, act], 2),
            "p50": r(pd_[0.5][i, act], 2),
            "p95": r(pd_[0.95][i, act], 2),
            "min": r(mn[i, act, 2], 2),
            "max": r(mx[i, act, 2], 2),
            "mean": r(mean[i, act, 2], 2),
            "std": r(std[i, act, 2], 2),
        }
        per_tracker[i] = rec

        paired = act[n[i, act, 2] > 0]        # target/actual both present in that slot
        dm = np.abs(mean[i, paired, 2]) if paired.size else None
        scalars[i] = {
            "slots_active": int(act.size),
            "first_slot": int(act[0]), "last_slot": int(act[-1]),
            "days_max": int(days[i, act].max()),
            "samples": int(n[i, act, 1].sum()),
            "angle_p05": round(float(np.nanmin(pa[0.05][i, act, 1])), 1),
            "angle_p95": round(float(np.nanmax(pa[0.95][i, act, 1])), 1),
            "angle_min": round(float(mn[i, act, 1].min()), 1),
            "angle_max": round(float(mx[i, act, 1].max()), 1),
            "delta_mean_abs": None if dm is None else round(float(dm.mean()), 2),
            "delta_worst_slot": None if dm is None else int(paired[int(dm.argmax())]),
            "delta_worst_mean": None if dm is None else round(float(dm.max()), 2),
        }

    fh_ang = hang.sum(0)          # (S, 2, B)
    fh_del = hdel.sum(0)
    fpa, fpd = pctiles(fh_ang, ANG_LO, ANG_STEP), pctiles(fh_del, DEL_LO, DEL_STEP)
    fn = n.sum(0)
    with np.errstate(invalid="ignore", divide="ignore"):
        fmean = s.sum(0) / fn
    fslots = np.nonzero(fn[:, 1] > 0)[0]
    fleet = {
        "slots": fslots.tolist(),
        "trackers_reporting": (n[:, fslots, 1] > 0).sum(0).astype(int).tolist(),
        "n": fn[fslots, 1].astype(int).tolist(),
        "target": {"p05": r(fpa[0.05][fslots, 0], 1), "p50": r(fpa[0.5][fslots, 0], 1),
                   "p95": r(fpa[0.95][fslots, 0], 1), "mean": r(fmean[fslots, 0], 1)},
        "actual": {"p05": r(fpa[0.05][fslots, 1], 1), "p50": r(fpa[0.5][fslots, 1], 1),
                   "p95": r(fpa[0.95][fslots, 1], 1), "mean": r(fmean[fslots, 1], 1)},
        "delta": {"p05": r(fpd[0.05][fslots], 2), "p50": r(fpd[0.5][fslots], 2),
                  "p95": r(fpd[0.95][fslots], 2), "mean": r(fmean[fslots, 2], 2)},
    }
    return per_tracker, fleet, scalars


def hhmm(slot):
    return f"{slot // 12:02d}:{slot % 12 * 5:02d}"


def evolution(month_fleet, month_scalars):
    """How the daily angle curve changes month over month (season + drift)."""
    months = sorted(month_fleet)
    fleet = {m: {} for m in months}
    for m in months:
        f = month_fleet[m]
        pairs = [(s, v) for s, v in zip(f["slots"], f["actual"]["p50"]) if v is not None]
        night = sorted(v for s, v in pairs if s < 48)                 # 00:00-04:00 = stow
        stow = night[len(night) // 2] if night else None
        mov = [(s, v) for s, v in pairs if stow is not None and abs(v - stow) > 2]
        dmean = [v for v in f["delta"]["mean"] if v is not None]
        east, west = min(pairs, key=lambda p: p[1]), max(pairs, key=lambda p: p[1])
        fleet[m] = {
            "days_of_data": None,
            "covered_from": hhmm(pairs[0][0]), "covered_to": hhmm(pairs[-1][0]),
            "slots_covered": len(pairs),
            # night coverage is missing in the early months, so stow/move can be null
            "stow_angle": stow,
            "move_start": hhmm(mov[0][0]) if mov else None,
            "move_end": hhmm(mov[-1][0]) if mov else None,
            "moving_minutes": (mov[-1][0] - mov[0][0] + 1) * 5 if mov else None,
            "east_angle": east[1], "east_time": hhmm(east[0]),
            "west_angle": west[1], "west_time": hhmm(west[0]),
            "travel": round(west[1] - east[1], 1),
            "delta_mean": round(sum(dmean) / len(dmean), 2) if dmean else None,
        }

    trk = {}
    for m in months:
        for name, sc in month_scalars[m].items():
            r = trk.setdefault(name, {"months": [], "angle_p05": [], "angle_p95": [],
                                      "travel": [], "delta_mean_abs": [], "days_max": []})
            r["months"].append(m)
            r["angle_p05"].append(sc["angle_p05"])
            r["angle_p95"].append(sc["angle_p95"])
            r["travel"].append(round(sc["angle_p95"] - sc["angle_p05"], 1))
            r["delta_mean_abs"].append(sc["delta_mean_abs"])
            r["days_max"].append(sc["days_max"])
    for r in trk.values():
        dm = [(v, m) for v, m in zip(r["delta_mean_abs"], r["months"]) if v is not None]
        r["trend"] = {
            "travel_change": round(r["travel"][-1] - r["travel"][0], 1),
            "delta_change": round(dm[-1][0] - dm[0][0], 2) if len(dm) > 1 else None,
            "delta_worst_month": max(dm)[1] if dm else None,
            "delta_worst": max(dm)[0] if dm else None,
        }
    return {
        "note": "actual-angle (TC 05) median curve per month. stow_angle is the night "
                "resting angle, moving_* the daylight tracking window, east/west the "
                "extremes of the sweep. 0 deg readings are excluded as comms errors.",
        "months": months,
        "fleet": fleet,
        "trackers": trk,
    }


def tname(key):
    ncu, tcu = divmod(int(key), 1000)
    return f"{ncu:02d}-{tcu:03d}"


def dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"), allow_nan=False)
    return os.path.getsize(path)


def main(only=None):
    files = sorted(
        p for p in (os.path.join(dp, f) for dp, _, fs in os.walk(ROOT) for f in fs)
        if p.endswith("_merged.csv")   # skips strays like 2026-01-22_Master.csv (Tag schema)
    )
    bymonth = {}
    for p in files:
        m = re.search(r"(\d{4})-(\d{2})-\d{2}", os.path.basename(p))
        if m and (only is None or f"{m.group(1)}-{m.group(2)}" in only):
            bymonth.setdefault(f"{m.group(1)}-{m.group(2)}", []).append(p)
    files = [p for ps in bymonth.values() for p in ps]
    print(f"{len(files)} files, {len(bymonth)} months: {sorted(bymonth)}", flush=True)

    tidx = {}
    total = new_acc()
    months_meta, month_scalars, month_fleet = {}, {}, {}
    t0 = time.time()

    for month in sorted(bymonth):
        acc = new_acc()
        for p in bymonth[month]:
            d = read_day(p, tidx)
            assert len(tidx) <= MAXT, f"more than {MAXT} trackers"
            accumulate(acc, d)
            print(f"  [{time.time()-t0:6.0f}s] {os.path.basename(p)} {len(d):>9,} rows "
                  f"{len(tidx)} trackers", flush=True)
        add_acc(total, acc)

        ntr = len(tidx)
        per_tracker, fleet, scalars = build(acc, ntr)
        ids = {i: tname(k) for k, i in tidx.items()}
        size = dump(os.path.join(OUT, "months", f"{month}.json"), {
            "month": month, "days": len(bymonth[month]),
            "trackers": {ids[i]: rec for i, rec in per_tracker.items()},
        })
        months_meta[month] = {"days": len(bymonth[month]),
                              "trackers_reporting": len(per_tracker),
                              "file": f"months/{month}.json", "bytes": size}
        month_scalars[month] = {ids[i]: sc for i, sc in scalars.items()}
        month_fleet[month] = fleet
        del acc, per_tracker
        print(f"[{time.time()-t0:6.0f}s] {month} written ({size/1e6:.1f} MB)", flush=True)

    ntr = len(tidx)
    ids = {i: tname(k) for k, i in tidx.items()}
    per_tracker, fleet_all, scalars = build(total, ntr)

    dump(os.path.join(OUT, "tracker_profiles.json"), {
        "scope": "all months pooled",
        "months": sorted(bymonth),
        "trackers": {ids[i]: rec for i, rec in per_tracker.items()},
    })
    dump(os.path.join(OUT, "fleet_profile.json"), {
        "all": fleet_all, "by_month": month_fleet,
    })
    dump(os.path.join(OUT, "tracker_month_summary.json"), {
        "all": {ids[i]: sc for i, sc in scalars.items()},
        "by_month": month_scalars,
    })
    evo = evolution(month_fleet, month_scalars)
    for m in evo["months"]:
        evo["fleet"][m]["days_of_data"] = len(bymonth[m])
    dump(os.path.join(OUT, "angle_evolution.json"), evo)
    dump(os.path.join(OUT, "index.json"), {
        "generated_from": ROOT,
        "files_read": len(files),
        "slot_minutes": 5,
        "slots_per_day": S,
        "slot_time": "slot i covers local clock time [i*5, i*5+5) minutes from 00:00",
        "series": {
            "target": "Angolo Target (deg)",
            "actual": "Angolo attuale (deg)",
            "delta": "attuale - target (deg), paired on identical timestamp",
        },
        "stats": {
            "p05/p50/p95": "histogram percentiles (angles 1 deg bins, delta 0.5 deg bins) "
                           "- use p05..p95 as the normal band, it ignores outliers",
            "min/max": "absolute extremes, includes anomalies",
            "n": "samples in that slot over the period",
            "days": "number of daily files that contained data for that slot "
                    "- coverage varies, low days means a weak sample",
        },
        "months": months_meta,
        "trackers": [ids[i] for i in range(ntr)],
        "excluded": "Valore == 0 (comms error) and blank readings",
        "files": ["tracker_profiles.json", "fleet_profile.json", "tracker_month_summary.json",
                  "angle_evolution.json"] + [m["file"] for m in months_meta.values()],
    })
    print(f"[{time.time()-t0:6.0f}s] done -> {OUT}", flush=True)


def demo():
    """Self-check: synthetic day (10:00..10:59, actual = target + 0.5) end to end."""
    global MAXT
    MAXT = 4
    mods = range(600, 660)
    d = pd.DataFrame({
        "NCU": 1, "TCU": 2,
        "TC": [4] * 60 + [5] * 60,                       # target channel, actual channel
        "Parametro": ["Angolo Target"] * 60 + ["Angolo attuale"] * 60,
        "Timestamp": [f"2026-01-01 {m // 60:02d}:{m % 60:02d}:00" for m in mods] * 2,
        "Valore": [30 + m / 100 for m in mods] + [30.5 + m / 100 for m in mods],
    })
    tidx = {}
    acc = new_acc()
    accumulate(acc, prep(d, tidx))
    assert len(tidx) == 1 and tname(next(iter(tidx))) == "01-002", tidx   # TC is not part of the id
    per, fleet, sc = build(acc, len(tidx))
    rec = per[0]
    assert rec["slots"] == list(range(120, 132)), rec["slots"]
    assert all(x == 5 for x in rec["n"]), rec["n"]
    assert all(x == 1 for x in rec["days"]), rec["days"]
    assert abs(rec["delta"]["p50"][0] - 0.5) <= DEL_STEP, rec["delta"]["p50"][:3]
    assert abs(rec["actual"]["mean"][0] - 36.52) <= 0.05, rec["actual"]["mean"][0]
    assert rec["target"]["max"][-1] == 36.6, rec["target"]["max"][-1]
    assert sc[0]["slots_active"] == 12 and sc[0]["first_slot"] == 120
    assert fleet["trackers_reporting"] == [1] * 12
    print("demo ok")


if __name__ == "__main__":
    # usage: tracker_profile_summary.py [--demo | YYYY-MM ...]   no month = every month
    if "--demo" in sys.argv:
        demo()
    else:
        main(set(sys.argv[1:]) or None)
