import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os, csv, glob, re, shutil
import pandas as pd
import threading, multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
import sys, time, gc, queue
from datetime import datetime, timedelta
from collections import Counter

try:
    from tkcalendar import Calendar as TkCalendar
    HAS_TKCALENDAR = True
except ImportError:
    HAS_TKCALENDAR = False

try:
    from astral import LocationInfo
    from astral.sun import sun
    import pytz
    HAS_ASTRAL = True
except ImportError:
    HAS_ASTRAL = False

from PIL import Image, ImageTk
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# ==============================================================================
# CONSTANTS
# ==============================================================================

ITALIAN_MONTHS = {
    1: "Gennaio", 2: "Febbraio", 3: "Marzo", 4: "Aprile",
    5: "Maggio", 6: "Giugno", 7: "Luglio", 8: "Agosto",
    9: "Settembre", 10: "Ottobre", 11: "Novembre", 12: "Dicembre"
}
DEFAULT_ROOT = r"//S01/get/2025.01 Mazara 01 A2A/03 - REPORT/Report/04 Tracker report"
TEMPLATE_FILENAME = "YYYY.MM.DD - Report Tracker.docx"

# Angle range thresholds
ANGLE_MIN = 31.0
ANGLE_MAX = 142.0
ANGLE_MIN_STUCK = 31.7
ANGLE_STOW = 88.0
ANGLE_STOW_MAX = 90.0

# ==============================================================================
# SOLAR CALCULATION
# ==============================================================================

def get_sun_times(date_obj, lat=37.7717, lon=12.6304):
    if not HAS_ASTRAL:
        base = datetime.combine(date_obj.date(), datetime.min.time())
        return base + timedelta(hours=7), base + timedelta(hours=18)
    try:
        site = LocationInfo("Mazara", "Italy", "Europe/Rome", lat, lon)
        s = sun(site.observer, date=date_obj)
        tz = pytz.timezone("Europe/Rome")
        sr = s['sunrise'].astimezone(tz).replace(tzinfo=None)
        ss = s['sunset'].astimezone(tz).replace(tzinfo=None)
        return sr, ss
    except Exception:
        base = datetime.combine(date_obj.date(), datetime.min.time())
        return base + timedelta(hours=7), base + timedelta(hours=18)

# ==============================================================================
# WORKER FUNCTIONS
# ==============================================================================

def worker_extract(args):
    infile, outfile = args
    filename = os.path.basename(infile)
    possible_encodings = ["utf-8-sig", "utf-16", "latin1"]
    lines = None
    for enc in possible_encodings:
        try:
            with open(infile, "r", encoding=enc) as f:
                lines = f.readlines()
            break
        except UnicodeDecodeError:
            continue
    if not lines:
        return f"FAILED:{filename}"
    count = 0
    try:
        with open(outfile, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Tag", "Name", "Value", "Unit", "Type", "Timestamp"])
            for line in lines:
                if "Angolo" in line or "angolo" in line:
                    parts = [p.strip() for p in line.strip().split(";")]
                    if len(parts) >= 6:
                        name = parts[1].lower()
                        if "angolo target" in name or "angolo attuale" in name:
                            writer.writerow(parts[:6])
                            count += 1
        del lines
        return f"OK:{filename}:{count}"
    except Exception as e:
        return f"ERROR:{filename}:{e}"


def worker_read_csv(filepath):
    filename = os.path.basename(filepath)
    pattern = re.compile(r"Data_Mod_NCU_(\d+)_TCU_(\d+)\.TC(\d+),([^,]+),([^,]+),([^,]+),([^,]+),(.+)")
    rows = []
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = pattern.match(line.strip())
                if m:
                    rows.append({
                        "NCU": int(m.group(1)), "TCU": int(m.group(2)), "TC": int(m.group(3)),
                        "Parametro": m.group(4), "Valore": float(m.group(5).replace(',', '.')),
                        "Timestamp": m.group(8)
                    })
        return pd.DataFrame(rows)
    except Exception as e:
        print(f"[MERGE] Error reading {filename}: {e}", flush=True)
        return pd.DataFrame()


def worker_plot_file(args):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')
    ncu, tcu, data_dict, out_path = args
    try:
        df = pd.DataFrame(data_dict)
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        target = df[df["TC"] == 4].sort_values("Timestamp")
        actual = df[df["TC"] == 5].sort_values("Timestamp")
        if target.empty and actual.empty:
            return "Empty"
        fig, ax = plt.subplots(figsize=(10, 6))
        if not target.empty:
            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue", lw=1)
        if not actual.empty:
            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", lw=1)
        tracker_name = f"Tracker {tcu} - NCU {ncu} - TCU {tcu}"
        ax.set_title(tracker_name)
        ax.grid(True)
        ax.legend(loc="upper right")
        if not actual.empty:
            stats = f"Min: {actual['Valore'].min():.1f}\u00b0 | Max: {actual['Valore'].max():.1f}\u00b0"
            ax.text(0.02, 0.02, stats, transform=ax.transAxes, fontsize=9,
                    verticalalignment='bottom',
                    bbox=dict(boxstyle="round,pad=0.3", facecolor='white', alpha=0.8, edgecolor='#cccccc'))
        fig.tight_layout()
        fig.savefig(out_path, dpi=600)
        plt.close(fig)
        del df, target, actual
        return "OK"
    except Exception:
        plt.close('all')
        return "Error"


def worker_overview_analysis(input_csv, output_dir, date_str, threshold=28.0):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')
    print(f"[OVERVIEW] Starting analysis for {date_str}...", flush=True)
    try:
        os.makedirs(output_dir, exist_ok=True)
        base_name = f"NCU_TCU_{date_str}"

        df = pd.read_csv(input_csv, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
        df = df.dropna(subset=["Timestamp"])
        df = df[df["TC"].isin([4, 5])]
        all_ncus = sorted(df["NCU"].unique())

        series_by_ncu = {}
        below_thresh_rows = []

        for ncu in all_ncus:
            df_ncu = df[df["NCU"] == ncu]
            tcu_map = {}
            for tcu in df_ncu["TCU"].unique():
                part = df_ncu[df_ncu["TCU"] == tcu]
                target = part[part["TC"] == 4][["Timestamp", "Valore"]].rename(columns={"Valore": "target"})
                actual = part[part["TC"] == 5][["Timestamp", "Valore"]].rename(columns={"Valore": "actual"})
                merged = pd.merge_asof(
                    target.sort_values("Timestamp"),
                    actual.sort_values("Timestamp"),
                    on="Timestamp", direction="nearest",
                    tolerance=pd.Timedelta("1s")
                ).dropna()
                if not merged.empty:
                    tcu_map[tcu] = merged
                    low = merged[merged["actual"] < threshold]
                    for _, row in low.iterrows():
                        below_thresh_rows.append({"NCU": ncu, "TCU": tcu, "Timestamp": row["Timestamp"], "Angle": row["actual"]})
            series_by_ncu[ncu] = tcu_map

        def make_plot(ncus, fname, title):
            print(f"[OVERVIEW] Generating: {os.path.basename(fname)}", flush=True)
            fig, ax = plt.subplots(figsize=(15, 4))
            colors = {1: plt.cm.Blues, 2: plt.cm.Greens, 3: plt.cm.Reds}
            for ncu in ncus:
                tmap = series_by_ncu.get(ncu, {})
                if not tmap:
                    continue
                cmap = colors.get(ncu, plt.cm.tab10)
                tcus = sorted(tmap.keys())
                N = max(len(tcus) - 1, 1)
                for i, tcu in enumerate(tcus):
                    ax.plot(tmap[tcu]["Timestamp"], tmap[tcu]["actual"], color=cmap(i / N), lw=0.8)
            ax.axhline(threshold, color='red', linestyle='--', lw=0.8, label=f"Threshold {threshold}")
            ax.set_title(title)
            ax.grid(True, alpha=0.3)
            ax.legend(loc="upper right", fontsize=8)
            fig.tight_layout()
            fig.savefig(fname, dpi=1800)
            plt.close(fig)
            plt.clf()

        make_plot(all_ncus, os.path.join(output_dir, f"{base_name}_ALL.png"), "All Trackers")
        for ncu in all_ncus:
            make_plot([ncu], os.path.join(output_dir, f"{base_name}_NCU{ncu}.png"), f"NCU {ncu} Overview")

        if below_thresh_rows:
            pd.DataFrame(below_thresh_rows).to_csv(
                os.path.join(output_dir, f"{base_name}_below_{int(threshold)}deg.csv"),
                index=False, sep=";"
            )

        del df, series_by_ncu, below_thresh_rows
        gc.collect()
        return "Overview Generation Complete"
    except Exception as e:
        print(f"[OVERVIEW] Error: {e}", flush=True)
        return f"Error: {e}"


def worker_health_check(csv_path, date_str, angle_th=28.0, dev_th=5.0):
    issues = []
    print(f"[HEALTH] Reading CSV: {csv_path}", flush=True)
    try:
        df = pd.read_csv(csv_path, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        df = df[df["TC"].isin([4, 5])].dropna(subset=["Valore"])

        dt_obj = datetime.strptime(date_str, "%Y-%m-%d")
        sr, ss = get_sun_times(dt_obj)
        start_check = sr + timedelta(minutes=30)
        end_check = ss - timedelta(minutes=30)

        print(f"  Sunrise: {sr.strftime('%H:%M')}  Sunset: {ss.strftime('%H:%M')}", flush=True)

        groups = list(df.groupby(["NCU", "TCU"]))
        print(f"[HEALTH] Analyzing {len(groups)} trackers...", flush=True)

        for i, ((ncu, tcu), g) in enumerate(groups):
            if i % 50 == 0:
                print(f"[HEALTH] {i}/{len(groups)} analyzed...", flush=True)

            actual_df = g[g["TC"] == 5].sort_values("Timestamp").reset_index(drop=True)
            target_df = g[g["TC"] == 4].sort_values("Timestamp").reset_index(drop=True)

            if actual_df.empty:
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "NO DATA",
                               "Msg": "No actual angle data", "Sev": "High"})
                continue

            # COMM ERROR: values outside valid angle range (31-142) or zero
            if (actual_df["Valore"] == 0).any() or (target_df["Valore"] == 0).any():
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "COMM ERROR",
                               "Msg": "Zero value detected (comms error)", "Sev": "Communication Error"})
                continue

            if (actual_df["Valore"] < ANGLE_MIN).any() or (actual_df["Valore"] > ANGLE_MAX).any():
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "COMM ERROR",
                               "Msg": f"Value outside {ANGLE_MIN}-{ANGLE_MAX} range", "Sev": "Communication Error"})
                continue

            # SUDDEN JUMP: check if both target and actual jump together to 0 or 90 (wind safety)
            diff_series = actual_df["Valore"].diff().abs()
            prev_vals = actual_df["Valore"].shift(1)
            target_diff = target_df["Valore"].diff().abs() if not target_df.empty else pd.Series(dtype=float)
            target_prev = target_df["Valore"].shift(1) if not target_df.empty else pd.Series(dtype=float)

            # Check for jumps where both go to ~90 (wind safety) - not an issue
            wind_jumps = pd.Series(False, index=actual_df.index)
            if not target_df.empty and not actual_df.empty:
                for idx in actual_df.index:
                    if idx == 0:
                        continue
                    curr_act = actual_df.loc[idx, "Valore"]
                    prev_act = actual_df.loc[idx - 1, "Valore"]
                    curr_tgt = target_df.loc[idx, "Valore"] if idx < len(target_df) else None
                    prev_tgt = target_df.loc[idx - 1, "Valore"] if idx - 1 < len(target_df) else None
                    if curr_tgt is not None and prev_tgt is not None:
                        if abs(curr_act - 90) < 2 and abs(prev_act - 90) < 2 and abs(curr_tgt - 90) < 2 and abs(prev_tgt - 90) < 2:
                            wind_jumps.loc[idx] = True
                        # Both go to 0 = comm error
                        if curr_act == 0 and prev_act == 0 and curr_tgt == 0 and prev_tgt == 0:
                            pass  # Already caught by zero check above

            # Check for real sudden jumps (not wind, not comm error)
            valid_jumps = actual_df[(diff_series > 15) & (actual_df["Valore"] > 30) & (prev_vals > 30)]
            # Remove wind jumps from the list
            real_jumps = valid_jumps[~wind_jumps.loc[valid_jumps.index]]
            if not real_jumps.empty:
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "SUDDEN JUMP",
                               "Msg": f"Max jump {diff_series.max():.1f} deg", "Sev": "Medium"})

            # STUCK / HIGH WIND detection with night/day awareness
            daylight = actual_df[
                (actual_df["Timestamp"] >= start_check) & (actual_df["Timestamp"] <= end_check)
            ].copy()

            if len(daylight) > 15:
                daylight_idx = daylight.set_index("Timestamp")
                rolling_std = daylight_idx["Valore"].rolling("15min").std()
                stuck_timestamps = rolling_std[rolling_std == 0].index

                if not stuck_timestamps.empty:
                    stuck_period = daylight[daylight["Timestamp"].isin(stuck_timestamps)]
                    merged_df = pd.merge_asof(
                        stuck_period.sort_values("Timestamp"),
                        target_df.sort_values("Timestamp"),
                        on="Timestamp", direction="nearest",
                        tolerance=pd.Timedelta("2min"),
                        suffixes=("_act", "_tgt")
                    )
                    if "Valore_act" in merged_df.columns and "Valore_tgt" in merged_df.columns:
                        merged_df["deviation"] = (merged_df["Valore_act"] - merged_df["Valore_tgt"]).abs()
                        problematic = merged_df[merged_df["deviation"] > dev_th]
                        if not problematic.empty:
                            stuck_val = problematic["Valore_act"].mean()
                            t_start = problematic["Timestamp"].min()
                            t_end = problematic["Timestamp"].max()
                            duration_min = (t_end - t_start).total_seconds() / 60

                            # Check if it's nighttime (stow position is normal)
                            is_night_stuck = False
                            if len(daylight) > 0:
                                all_daylight = actual_df[
                                    (actual_df["Timestamp"] >= sr) & (actual_df["Timestamp"] <= ss)
                                ]
                                if len(all_daylight) == 0:
                                    is_night_stuck = True
                                else:
                                    is_night_stuck = False
                            else:
                                is_night_stuck = True

                            # Check if stuck at 31.7 (physical problem - always flag)
                            is_stuck_317 = abs(stuck_val - ANGLE_MIN_STUCK) < 0.5

                            if is_stuck_317:
                                issues.append({
                                    "NCU": ncu, "TCU": tcu, "Type": "STUCK",
                                    "Msg": f"STUCK at {stuck_val:.1f} deg (PHYSICAL PROBLEM) | Dev>{dev_th} | {duration_min:.0f} min",
                                    "Sev": "Critical",
                                    "StuckAngle": stuck_val, "StuckStart": t_start,
                                    "StuckEnd": t_end, "AvgDev": problematic["deviation"].mean()
                                })
                            elif is_night_stuck:
                                pass  # Nighttime stow, normal
                            elif 85 <= stuck_val <= 98:
                                issues.append({
                                    "NCU": ncu, "TCU": tcu, "Type": "HIGH WIND MODE",
                                    "Msg": f"Stowed at {stuck_val:.1f} deg | Dev>{dev_th} | {duration_min:.0f} min",
                                    "Sev": "Low",
                                    "StuckAngle": stuck_val, "StuckStart": t_start,
                                    "StuckEnd": t_end, "AvgDev": problematic["deviation"].mean()
                                })
                            else:
                                issues.append({
                                    "NCU": ncu, "TCU": tcu, "Type": "STUCK",
                                    "Msg": f"Stuck at {stuck_val:.1f} deg | Dev>{dev_th} | {duration_min:.0f} min",
                                    "Sev": "Medium",
                                    "StuckAngle": stuck_val, "StuckStart": t_start,
                                    "StuckEnd": t_end, "AvgDev": problematic["deviation"].mean()
                                })

            # LOW ANGLE
            min_val = actual_df["Valore"].min()
            if 0.1 < min_val < angle_th:
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "LOW ANGLE",
                               "Msg": f"Min angle {min_val:.1f} deg", "Sev": "Low"})

            # DATA LOSS
            if len(actual_df) < 10:
                issues.append({"NCU": ncu, "TCU": tcu, "Type": "DATA LOSS",
                               "Msg": f"{len(actual_df)} pts", "Sev": "High"})

        del df, groups
        gc.collect()
        return issues

    except Exception as e:
        print(f"[HEALTH] Error: {e}", flush=True)
        return [{"NCU": 0, "TCU": 0, "Type": "ERROR", "Msg": str(e), "Sev": "Critical"}]


def worker_generate_pdf_from_images(overview_dir, plots_dir, output_pdf, date_str):
    import matplotlib.pyplot as plt
    import matplotlib.image as mpimg
    from matplotlib.backends.backend_pdf import PdfPages
    matplotlib.use('Agg')

    print(f"[PDF] Building full PDF from saved images...", flush=True)
    try:
        os.makedirs(os.path.dirname(output_pdf), exist_ok=True)
        with PdfPages(output_pdf) as pdf:
            for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                img_path = os.path.join(overview_dir, f"NCU_TCU_{date_str}_{sfx}.png")
                if os.path.exists(img_path):
                    print(f"  -> Overview: {sfx}", flush=True)
                    img = mpimg.imread(img_path)
                    fig, ax = plt.subplots(figsize=(15.5, 11.2))
                    ax.imshow(img)
                    ax.axis('off')
                    pdf.savefig(fig, orientation='landscape', bbox_inches='tight', dpi=1800)
                    plt.close(fig)
                    del img

            img_files = sorted(
                glob.glob(os.path.join(plots_dir, "TX_*.png")),
                key=lambda p: (
                    int(re.search(r"TX_(\d+)_", p).group(1)) if re.search(r"TX_(\d+)_", p) else 0,
                    int(re.search(r"TCU_(\d+)", p).group(1)) if re.search(r"TCU_(\d+)", p) else 0
                )
            )

            total = len(img_files)
            print(f"[PDF] Adding {total} tracker images...", flush=True)
            for count, img_path in enumerate(img_files, 1):
                if count % 50 == 0:
                    print(f"[PDF] {count}/{total} pages done...", flush=True)
                    gc.collect()
                try:
                    img = mpimg.imread(img_path)
                    fig, ax = plt.subplots(figsize=(10, 6))
                    ax.imshow(img)
                    ax.axis('off')
                    pdf.savefig(fig, bbox_inches='tight', dpi=600)
                    plt.close(fig)
                    del img
                except Exception as e:
                    print(f"  [WARNING] Could not add {os.path.basename(img_path)}: {e}", flush=True)

        return f"Full PDF saved to:\n{output_pdf}"
    except Exception as e:
        return f"Error generating PDF: {e}"


def worker_generate_random_pdf(csv_path, img_folder, output_pdf, date_str):
    import matplotlib.pyplot as plt
    import matplotlib.image as mpimg
    from matplotlib.backends.backend_pdf import PdfPages
    import random
    matplotlib.use('Agg')

    print(f"[RANDOM PDF] Building random sample PDF...", flush=True)
    try:
        os.makedirs(os.path.dirname(output_pdf), exist_ok=True)
        df = pd.read_csv(csv_path, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        df = df.dropna(subset=["Valore"])
        overview_dir = os.path.dirname(img_folder)

        with PdfPages(output_pdf) as pdf:
            for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                img_path = os.path.join(overview_dir, f"NCU_TCU_{date_str}_{sfx}.png")
                if os.path.exists(img_path):
                    print(f"  -> Overview: {sfx}", flush=True)
                    img = mpimg.imread(img_path)
                    fig, ax = plt.subplots(figsize=(15.5, 11.2))
                    ax.imshow(img)
                    ax.axis('off')
                    pdf.savefig(fig, orientation='landscape', bbox_inches='tight', dpi=1800)
                    plt.close(fig)
                    del img

            for ncu, ncu_data in df.groupby("NCU"):
                tcus = list(ncu_data["TCU"].unique())
                selected = sorted(random.sample(tcus, k=min(len(tcus), 5)))
                print(f"  -> NCU {int(ncu)}: {selected}", flush=True)

                for tcu in selected:
                    img_name = f"TX_{int(ncu)}_TCU_{int(tcu)}.png"
                    img_path = os.path.join(img_folder, img_name)

                    fig, ax = plt.subplots(figsize=(10, 6))
                    if os.path.exists(img_path):
                        try:
                            img = mpimg.imread(img_path)
                            ax.imshow(img)
                            ax.axis('off')
                            del img
                        except Exception as e:
                            print(f"    Error loading {img_name}: {e}", flush=True)
                    else:
                        group = ncu_data[ncu_data["TCU"] == tcu]
                        target = group[group["TC"] == 4].sort_values("Timestamp")
                        actual = group[group["TC"] == 5].sort_values("Timestamp")
                        if not target.empty:
                            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue", lw=1)
                        if not actual.empty:
                            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", lw=1)
                        ax.set_title(f"Tracker {int(tcu)} - NCU {int(ncu)} - TCU {int(tcu)}")
                        ax.set_ylabel("Angle (deg)")
                        ax.grid(True)
                        ax.legend(loc="upper right")
                    pdf.savefig(fig, dpi=600, bbox_inches='tight')
                    plt.close(fig)

                del ncu_data
                gc.collect()

        del df
        gc.collect()
        return f"Random PDF saved to:\n{output_pdf}"
    except Exception as e:
        return f"Error: {e}"


def worker_generate_multiday_plots(base, start_date, end_date, selected_ncus, output_dir):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')

    print(f"[MULTIDAY] Generating plots {start_date} to {end_date} | NCUs: {selected_ncus}", flush=True)
    os.makedirs(output_dir, exist_ok=True)

    dates = []
    cur = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    while cur <= end:
        dates.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)

    all_dfs = []
    for d in dates:
        y, m = d[:4], d[5:7]
        csv_path = os.path.join(base, "03_Merged_files", y, m, f"{d}_1min_merged.csv")
        if os.path.exists(csv_path):
            try:
                df = pd.read_csv(csv_path, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
                df["Timestamp"] = pd.to_datetime(df["Timestamp"])
                all_dfs.append(df)
                print(f"[MULTIDAY] Loaded {d}", flush=True)
            except Exception as e:
                print(f"[MULTIDAY] Skipped {d}: {e}", flush=True)
        else:
            print(f"[MULTIDAY] Not found: {d}", flush=True)

    if not all_dfs:
        return "No CSV data found for the selected date range."

    combined = pd.concat(all_dfs, ignore_index=True)
    combined = combined[combined["TC"] == 5]
    date_range_str = f"{start_date}_to_{end_date}"

    saved = []
    for ncu in selected_ncus:
        ncu_data = combined[combined["NCU"] == ncu]
        if ncu_data.empty:
            continue
        fig, ax = plt.subplots(figsize=(15, 5))
        for tcu in sorted(ncu_data["TCU"].unique()):
            t = ncu_data[ncu_data["TCU"] == tcu]
            ax.plot(t["Timestamp"], t["Valore"], lw=0.5, alpha=0.7)
        ax.set_title(f"NCU {ncu} - Multi-day Overview ({start_date} to {end_date})")
        ax.set_ylabel("Angle (deg)")
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        fname = os.path.join(output_dir, f"Multiday_{date_range_str}_NCU{ncu}.png")
        fig.savefig(fname, dpi=600, bbox_inches="tight")
        plt.close(fig)
        saved.append(fname)
        print(f"[MULTIDAY] Saved NCU {ncu}: {fname}", flush=True)

    del combined, all_dfs
    gc.collect()

    if saved:
        os.startfile(os.path.normpath(output_dir))
        return f"Multi-day plots saved ({len(saved)} files):\n{output_dir}"
    return "No plots were generated (check NCU selection and data availability)."


def worker_generate_official_report(base, date_str, template_path, output_path, sample_n=0):
    try:
        from docx import Document
        from docx.shared import Cm
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        import random as rnd
    except ImportError:
        return "Error: python-docx not installed. Run: pip install python-docx"

    def _tw(cm_val):
        return int(round(cm_val * 1440 / 2.54))

    def _set_para_section(para, w_cm, h_cm, mt=1.5, mb=1.5, ml=1.5, mr=1.5):
        pPr = para._element.get_or_add_pPr()
        for old in pPr.findall(qn('w:sectPr')):
            pPr.remove(old)
        s = OxmlElement('w:sectPr')
        pgSz = OxmlElement('w:pgSz')
        pgSz.set(qn('w:w'), str(_tw(w_cm)))
        pgSz.set(qn('w:h'), str(_tw(h_cm)))
        if w_cm > h_cm:
            pgSz.set(qn('w:orient'), 'landscape')
        s.append(pgSz)
        pgMar = OxmlElement('w:pgMar')
        pgMar.set(qn('w:top'),    str(_tw(mt)))
        pgMar.set(qn('w:right'),  str(_tw(mr)))
        pgMar.set(qn('w:bottom'), str(_tw(mb)))
        pgMar.set(qn('w:left'),   str(_tw(ml)))
        pgMar.set(qn('w:header'), str(_tw(0.5)))
        pgMar.set(qn('w:footer'), str(_tw(0.5)))
        pgMar.set(qn('w:gutter'), '0')
        s.append(pgMar)
        pPr.append(s)

    def _set_body_section(w_cm, h_cm, mt=1.5, mb=1.5, ml=1.5, mr=1.5):
        body = doc.element.body
        s = body.find(qn('w:sectPr'))
        if s is None:
            s = OxmlElement('w:sectPr')
            body.append(s)
        pgSz = s.find(qn('w:pgSz'))
        if pgSz is None:
            pgSz = OxmlElement('w:pgSz')
            s.insert(0, pgSz)
        pgSz.set(qn('w:w'), str(_tw(w_cm)))
        pgSz.set(qn('w:h'), str(_tw(h_cm)))
        if w_cm > h_cm:
            pgSz.set(qn('w:orient'), 'landscape')
        else:
            pgSz.attrib.pop(qn('w:orient'), None)
        pgMar = s.find(qn('w:pgMar'))
        if pgMar is None:
            pgMar = OxmlElement('w:pgMar')
            s.append(pgMar)
        pgMar.set(qn('w:top'),    str(_tw(mt)))
        pgMar.set(qn('w:right'),  str(_tw(mr)))
        pgMar.set(qn('w:bottom'), str(_tw(mb)))
        pgMar.set(qn('w:left'),   str(_tw(ml)))

    def _insert_image(anchor, img_path, w_cm):
        ip = doc.add_paragraph()
        ip.alignment = 1
        run = ip.add_run()
        try:
            run.add_picture(img_path, width=Cm(w_cm))
        except Exception:
            run.text = f"[Image unavailable: {os.path.basename(img_path)}]"
        anchor._element.addnext(ip._element)
        return ip

    NCU_W, NCU_H   = 42.0, 15.0
    NCU_IMG_W      = 38.5
    NCU_MARGIN     = (1.0, 1.75, 1.0, 1.75)
    TRK_W, TRK_H   = 29.7, 21.0
    TRK_IMG_W      = 26.0
    TRK_MARGIN     = (1.5, 1.5, 1.5, 1.5)

    print(f"[REPORT] Building {'sample' if sample_n else 'full'} report for {date_str}...", flush=True)

    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        dd, mm_s, yyyy = dt.strftime("%d"), dt.strftime("%m"), dt.strftime("%Y")
        mmmm = ITALIAN_MONTHS[dt.month]
        mese_str = f"{mmmm} {yyyy}"

        replacements = {
            "MESE 2026": mese_str, "MESE 2025": mese_str,
            "DD/MM/YYYY": f"{dd}/{mm_s}/{yyyy}",
            "(DD MMMM 2026)": f"({dd} {mmmm} {yyyy})",
            "(DD MMMM 2025)": f"({dd} {mmmm} {yyyy})",
            "DD MMMM YYYY": f"{dd} {mmmm} {yyyy}",
            "MMMM": mmmm, "YYYY": yyyy, "DD": dd, "MM": mm_s,
        }

        shutil.copy2(template_path, output_path)
        doc = Document(output_path)

        def repl_para(para):
            if not para.runs:
                return
            full = "".join(r.text for r in para.runs)
            new = full
            for old, nv in replacements.items():
                new = new.replace(old, nv)
            if new != full:
                para.runs[0].text = new
                for r in para.runs[1:]:
                    r.text = ""

        for para in doc.paragraphs:
            repl_para(para)
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    for para in cell.paragraphs:
                        repl_para(para)

        allegato_a_anchor = next((p for p in doc.paragraphs if p.text.strip() == "Riepilogo complessivo"), None)
        allegato_b_anchor = next((p for p in doc.paragraphs if p.text.strip() == "Riepilogo di ogni tracker"), None)

        y, m = date_str[:4], date_str[5:7]
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str)
        plots_dir    = os.path.join(overview_dir, "each_tracker_plots")

        if allegato_a_anchor:
            _set_para_section(allegato_a_anchor, 21.0, 29.7, mt=2.0, mb=2.0, ml=2.5, mr=2.0)
            last = allegato_a_anchor
            ncu_added = 0
            for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                img = os.path.join(overview_dir, f"NCU_TCU_{date_str}_{sfx}.png")
                if os.path.exists(img):
                    last = _insert_image(last, img, NCU_IMG_W)
                    ncu_added += 1
                    print(f"[REPORT] Added NCU overview: {sfx}", flush=True)
                else:
                    print(f"[REPORT] Missing NCU overview: {sfx}", flush=True)
            if ncu_added:
                _set_para_section(last, NCU_W, NCU_H,
                                  mt=NCU_MARGIN[0], mb=NCU_MARGIN[1],
                                  ml=NCU_MARGIN[2], mr=NCU_MARGIN[3])
        else:
            print("[REPORT] Warning: 'Riepilogo complessivo' not found.", flush=True)

        if allegato_b_anchor:
            def _sort_key(path):
                n = re.search(r"TX_(\d+)_TCU_(\d+)", os.path.basename(path))
                return (int(n.group(1)), int(n.group(2))) if n else (999, 999)

            all_files = sorted(glob.glob(os.path.join(plots_dir, "TX_*.png")), key=_sort_key)

            if sample_n > 0:
                by_ncu = {}
                for f in all_files:
                    n = re.search(r"TX_(\d+)_TCU_", os.path.basename(f))
                    if n:
                        by_ncu.setdefault(int(n.group(1)), []).append(f)
                img_files = []
                for ncu_id in sorted(by_ncu):
                    pool = by_ncu[ncu_id]
                    img_files.extend(sorted(rnd.sample(pool, min(sample_n, len(pool))), key=_sort_key))
            else:
                img_files = all_files

            total = len(img_files)
            print(f"[REPORT] Adding {total} tracker pages (A4 landscape)...", flush=True)
            last = allegato_b_anchor

            for idx, img_path in enumerate(img_files):
                if idx % 50 == 0:
                    print(f"[REPORT] {idx}/{total}...", flush=True)
                last = _insert_image(last, img_path, TRK_IMG_W)
        else:
            print("[REPORT] Warning: 'Riepilogo di ogni tracker' not found.", flush=True)

        _set_body_section(TRK_W, TRK_H,
                          mt=TRK_MARGIN[0], mb=TRK_MARGIN[1],
                          ml=TRK_MARGIN[2], mr=TRK_MARGIN[3])

        doc.save(output_path)
        label = "Sample" if sample_n else "Full"
        return f"{label} official report saved to:\n{output_path}"

    except Exception as e:
        import traceback
        return f"Error generating report:\n{e}\n{traceback.format_exc()}"


def check_missing_hours(base, date_str):
    y, m = date_str[:4], date_str[5:7]
    warnings = []

    def format_gaps(missing):
        if not missing:
            return ""
        parts = []
        start = prev = missing[0]
        for h in missing[1:]:
            if h != prev + 1:
                parts.append(f"{start:02d}:00" if start == prev else f"{start:02d}:00-{prev + 1:02d}:00")
                start = h
            prev = h
        parts.append(f"{start:02d}:00" if start == prev else f"{start:02d}:00-{prev + 1:02d}:00")
        return ", ".join(parts)

    src_dir = os.path.join(base, "01_Original_files", y, m, date_str)
    if os.path.exists(src_dir):
        files = sorted(glob.glob(os.path.join(src_dir, "*.csv")) + glob.glob(os.path.join(src_dir, "*.txt")))
        if files:
            hours_found = set()
            for f in files:
                for enc in ["utf-8-sig", "utf-16", "latin1"]:
                    try:
                        with open(f, "r", encoding=enc, errors="ignore") as fh:
                            for line in fh:
                                hit = re.search(r"\d{2}/\d{2}/\d{4}\s+(\d{2}):", line)
                                if hit:
                                    hours_found.add(int(hit.group(1)))
                                    break
                        break
                    except UnicodeDecodeError:
                        continue
            if hours_found:
                missing = sorted(set(range(24)) - hours_found)
                if missing:
                    warnings.append(f"SOURCE FILES: Missing hours {format_gaps(missing)}")
            else:
                warnings.append(f"SOURCE FILES: {len(files)} files found but timestamps not parseable")
        else:
            warnings.append("SOURCE FILES: No CSV/TXT files found in source folder")
    else:
        warnings.append(f"SOURCE FILES: Folder not found:\n{src_dir}")

    merged = os.path.join(base, "03_Merged_files", y, m, f"{date_str}_1min_merged.csv")
    if os.path.exists(merged):
        try:
            df = pd.read_csv(merged, usecols=["Timestamp"])
            df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce").dropna()
            if not df.empty:
                present = set(df["Timestamp"].dt.hour.unique())
                missing = sorted(set(range(24)) - present)
                if missing:
                    warnings.append(f"MERGED DATA: Missing hours {format_gaps(missing)}")
                else:
                    warnings.append("MERGED DATA: All 24 hours present")
        except Exception as e:
            warnings.append(f"MERGED DATA: Could not read ({e})")
    else:
        warnings.append("MERGED DATA: Merged CSV not found (run Extract + Merge first)")

    return warnings


# ==============================================================================
# CALENDAR POPUP
# ==============================================================================

class CalendarPopup(tk.Frame):
    def __init__(self, parent, initial_year, initial_month, initial_day, callback):
        super().__init__(parent, bg=parent.cget("bg"))
        self.callback = callback

        if HAS_TKCALENDAR:
            cal = TkCalendar(
                self, selectmode="day",
                year=initial_year, month=initial_month, day=initial_day,
                background="#0984e3", foreground="#ffffff",
                selectbackground="#00b894", selectforeground="#ffffff",
                headersbackground="#0a1628", headersforeground="#e0e1dd",
                normalbackground="#131b2e", normalforeground="#e0e1dd",
                weekendbackground="#1a2540", weekendforeground="#00cec9",
                othermonthbackground="#0b0f19", othermonthforeground="#4a5568",
                disabledforeground="#4a5568", bordercolor="#2a3a55",
                font=("Segoe UI", 10, "bold"),
                showweeknumbers=False, cursor="hand2"
            )
            cal.pack(padx=12, pady=12)
            cal.bind("<<CalendarSelected>>", self._on_select)

            btn_frame = tk.Frame(self, bg=parent.cget("bg"))
            btn_frame.pack(fill="x", padx=12, pady=(0, 12))
            tk.Button(
                btn_frame, text="Cancel", bg="#1a2540", fg="#778da9",
                relief="flat", padx=12, pady=6, cursor="hand2",
                command=self.destroy
            ).pack(side="right", padx=(4, 0))
            tk.Button(
                btn_frame, text="Select", bg="#00b894", fg="white",
                relief="flat", padx=12, pady=6, cursor="hand2",
                command=lambda: self._select(cal)
            ).pack(side="right", padx=4)
        else:
            tk.Label(self, text="tkcalendar not installed.\nRun: pip install tkcalendar").pack(padx=20, pady=20)
            ttk.Button(self, text="Close", command=self.destroy).pack(pady=8)
            return

        self._cal = cal

    def _on_select(self, event=None):
        pass

    def _select(self, cal):
        date_str = cal.get_date()
        for fmt in ["%m/%d/%y", "%d/%m/%Y", "%Y-%m-%d"]:
            try:
                dt = datetime.strptime(date_str, fmt)
                self.callback(dt)
                self.destroy()
                return
            except ValueError:
                continue
        messagebox.showerror("Error", f"Could not parse date: {date_str}")
        self.destroy()


# ==============================================================================
# ADVANCED SETTINGS DIALOG
# ==============================================================================

class AdvancedSettingsDialog(tk.Toplevel):

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Advanced Settings")
        self.geometry("520x420")
        self.resizable(False, False)
        self.transient(parent)
        self.app = app

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        tab_hc = ttk.Frame(nb)
        nb.add(tab_hc, text="Health Check")
        ttk.Label(tab_hc, text="Min angle threshold (deg):").grid(row=0, column=0, sticky="w", padx=15, pady=8)
        self.angle_th = tk.StringVar(value=str(app.angle_threshold))
        ttk.Entry(tab_hc, textvariable=self.angle_th, width=8).grid(row=0, column=1, padx=5)
        ttk.Label(tab_hc, text="Deviation threshold (deg):").grid(row=1, column=0, sticky="w", padx=15, pady=8)
        self.dev_th = tk.StringVar(value=str(app.dev_threshold))
        ttk.Entry(tab_hc, textvariable=self.dev_th, width=8).grid(row=1, column=1, padx=5)
        ttk.Label(tab_hc, text="(Stuck: tracker not moving when target is. High wind: stuck at 85-98 deg)",
                  foreground="#778da9", wraplength=380).grid(row=2, column=0, columnspan=2, sticky="w", padx=15, pady=4)

        tab_md = ttk.Frame(nb)
        nb.add(tab_md, text="Multi-day Plot")
        ttk.Label(tab_md, text="Start date (YYYY-MM-DD):").grid(row=0, column=0, sticky="w", padx=15, pady=8)
        self.md_start = tk.StringVar(value=app.date_val.get())
        ttk.Entry(tab_md, textvariable=self.md_start, width=14).grid(row=0, column=1, padx=5)
        ttk.Label(tab_md, text="End date (YYYY-MM-DD):").grid(row=1, column=0, sticky="w", padx=15, pady=8)
        self.md_end = tk.StringVar(value=app.date_val.get())
        ttk.Entry(tab_md, textvariable=self.md_end, width=14).grid(row=1, column=1, padx=5)
        ttk.Label(tab_md, text="Include NCUs:").grid(row=2, column=0, sticky="w", padx=15, pady=8)
        ncu_frame = ttk.Frame(tab_md)
        ncu_frame.grid(row=2, column=1, sticky="w")
        self.ncu1_var = tk.BooleanVar(value=True)
        self.ncu2_var = tk.BooleanVar(value=True)
        self.ncu3_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ncu_frame, text="NCU1", variable=self.ncu1_var).pack(side="left")
        ttk.Checkbutton(ncu_frame, text="NCU2", variable=self.ncu2_var).pack(side="left")
        ttk.Checkbutton(ncu_frame, text="NCU3", variable=self.ncu3_var).pack(side="left")
        ttk.Label(tab_md, text="Output saved to 04_Tracker_plots_angles/multiday/",
                  foreground="#778da9").grid(row=3, column=0, columnspan=2, sticky="w", padx=15, pady=4)
        tk.Button(
            tab_md, text="Generate Multi-day Plots", bg="#1a73e8", fg="white",
            relief="flat", padx=10, pady=6, cursor="hand2",
            command=self._run_multiday
        ).grid(row=4, column=0, columnspan=2, pady=15)

        tab_hr = ttk.Frame(nb)
        nb.add(tab_hr, text="Hour Check")
        ttk.Label(tab_hr, text="Check for missing hourly data files\nand gaps in the merged CSV.",
                  justify="left").pack(padx=15, pady=15)
        tk.Button(
            tab_hr, text="Check Missing Hours", bg="#34a853", fg="white",
            relief="flat", padx=10, pady=6, cursor="hand2",
            command=self._run_hour_check
        ).pack(pady=5)
        self.hr_result = tk.Text(tab_hr, height=8, state="disabled", bg=self.CLR_CARD, wrap="word")
        self.hr_result.pack(fill="both", expand=True, padx=10, pady=5)

        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", padx=10, pady=(0, 10))
        ttk.Button(btn_frame, text="Apply & Close", command=self._apply).pack(side="right", padx=5)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side="right")

        self.grab_set()

    def _apply(self):
        try:
            self.app.angle_threshold = float(self.angle_th.get())
            self.app.dev_threshold = float(self.dev_th.get())
        except ValueError:
            messagebox.showerror("Invalid", "Thresholds must be numbers.", parent=self)
            return
        self.destroy()

    def _run_multiday(self):
        ncus = []
        if self.ncu1_var.get():
            ncus.append(1)
        if self.ncu2_var.get():
            ncus.append(2)
        if self.ncu3_var.get():
            ncus.append(3)
        if not ncus:
            messagebox.showwarning("No NCU", "Select at least one NCU.", parent=self)
            return
        start = self.md_start.get().strip()
        end = self.md_end.get().strip()
        try:
            datetime.strptime(start, "%Y-%m-%d")
            datetime.strptime(end, "%Y-%m-%d")
        except ValueError:
            messagebox.showerror("Invalid date", "Dates must be YYYY-MM-DD format.", parent=self)
            return
        base = self.app.folder_path.get()
        out_dir = os.path.join(base, "04_Tracker_plots_angles", "multiday", f"{start}_to_{end}")
        print(f"\n[MULTIDAY] Starting: {start} to {end} | NCUs: {ncus}")

        def run():
            msg = worker_generate_multiday_plots(base, start, end, ncus, out_dir)
            self.app.root.after(0, lambda: messagebox.showinfo("Multi-day Plot", msg, parent=self.app.root))

        threading.Thread(target=run, daemon=True).start()

    def _run_hour_check(self):
        base = self.app.folder_path.get()
        date = self.app.date_val.get()
        warnings = check_missing_hours(base, date)
        self.hr_result.config(state="normal")
        self.hr_result.delete("1.0", "end")
        if not warnings:
            self.hr_result.insert("end", "No issues found - all hours present.")
        else:
            for w in warnings:
                self.hr_result.insert("end", w + "\n\n")
        self.hr_result.config(state="disabled")


# ==============================================================================
# TEXT REDIRECTOR
# ==============================================================================

class TextRedirector:
    def __init__(self, widget):
        self.widget = widget
        self.terminal = sys.__stdout__

    def write(self, s):
        try:
            self.widget.config(state="normal")
            self.widget.insert("end", s)
            self.widget.see("end")
            self.widget.config(state="disabled")
            self.widget.update_idletasks()
        except Exception:
            pass
        if self.terminal:
            self.terminal.write(s)
            self.terminal.flush()

    def flush(self):
        if self.terminal:
            self.terminal.flush()


# ==============================================================================
# FILE VALIDATION
# ==============================================================================

def validate_merged_file(csv_path, expected_date):
    if not os.path.isfile(csv_path):
        return False, "MERGE FILE NOT FOUND", "File unità merged non trovato"
    fname = os.path.basename(csv_path)
    m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
    file_date = m.group(1) if m else ""
    try:
        with open(csv_path, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline().strip()
        parts = first.split(";")
        if len(parts) < 6:
            msg_it = f"FORMATO NON VALIDO: {fname} — prima riga incomprensibile"
            msg_en = f"INVALID FORMAT: {fname} — first line unreadable"
            return False, msg_en, msg_it
        timestamp = parts[-1].strip()
        data_date = timestamp[:10]
        if file_date and data_date and file_date != data_date:
            msg_it = f"FILE NON VALIDO: {fname} — data nome ({file_date}) ≠ data dati ({data_date}). Non processare!"
            msg_en = f"INVALID FILE: {fname} — filename date ({file_date}) ≠ data date ({data_date}). Do not process!"
            return False, msg_en, msg_it
        return True, "VALID", "VALIDO"
    except Exception as e:
        msg_it = f"ERRORE LETTURA: {fname} — {e}"
        msg_en = f"READ ERROR: {fname} — {e}"
        return False, msg_en, msg_it


# ==============================================================================
# MAIN APPLICATION
# ==============================================================================

class TrackerSuiteApp:

    # -- Slate/Zinc Dark Theme Palette --
    CLR_BG        = "#0B0F17"      # deep slate page background
    CLR_CARD      = "#1E293B"      # card / panel surface
    CLR_CARD_HV   = "#263348"      # card hover
    CLR_TEXT      = "#F8FAFC"      # crisp white headings
    CLR_TEXT_SEC  = "#94A3B8"      # muted labels
    CLR_BORDER    = "#334155"      # subtle border

    # Primary action
    CLR_PRIMARY   = "#3B82F6"      # electric blue
    CLR_PRIMARY_DK= "#2563EB"      # deeper blue
    CLR_PRIMARY_LT= "#1E3A5F"      # light blue bg

    # Semantic
    CLR_GREEN     = "#10B981"      # emerald
    CLR_GREEN_DK  = "#059669"
    CLR_GREEN_LT  = "#064E3B"
    CLR_RED       = "#EF4444"      # red
    CLR_RED_DK    = "#DC2626"
    CLR_RED_LT    = "#450A0A"
    CLR_AMBER     = "#F59E0B"      # amber
    CLR_AMBER_DK  = "#D97706"
    CLR_PURPLE    = "#8B5CF6"      # violet
    CLR_PURPLE_DK = "#7C3AED"
    CLR_PURPLE_LT = "#2E1065"
    CLR_ORANGE    = "#F97316"      # orange
    CLR_TEAL      = "#14B8A6"      # teal

    # Neutral
    CLR_SLATE_50  = "#F8FAFC"
    CLR_SLATE_200 = "#CBD5E1"
    CLR_SLATE_400 = "#94A3B8"
    CLR_SLATE_600 = "#475569"
    CLR_SLATE_700 = "#334155"

    def __init__(self, root):
        self.root = root
        self.root.title("GET - SCADA Tracker Suite v2.13")
        self.root.geometry("960x890")
        self.root.minsize(820, 720)
        self.root.configure(bg=self.CLR_BG)

        if hasattr(sys, '_MEIPASS'):
            self.logo_path = os.path.join(sys._MEIPASS, "logo.png")
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            new_logo = os.path.join(base_dir, "tracker_suite_v2.13_logo.jpg")
            old_logo = os.path.join(base_dir, "logo.png")
            self.logo_path = new_logo if os.path.exists(new_logo) else old_logo

        self.cpu_cores = min(multiprocessing.cpu_count(), 8)
        self.folder_path = tk.StringVar(value=DEFAULT_ROOT)
        self.date_val = tk.StringVar()
        today = datetime.now()
        self.var_year = tk.StringVar(value=str(today.year))
        self.var_month = tk.StringVar(value=str(today.month).zfill(2))
        self.var_day = tk.StringVar(value=str(today.day).zfill(2))
        self.update_date_str()

        self.angle_threshold = 28.0
        self.dev_threshold = 5.0
        self.health_issues = {}
        self._progress_max = 0

        self._configure_styles()
        self._build_ui()
        sys.stdout = TextRedirector(self.log_text)
        print("=== GET - SCADA Tracker Suite v2.13 ===")
        print(f"    Cores: {self.cpu_cores}  |  Date: {self.date_val.get()}")

        self.var_year.trace_add("write", self.update_date_str)
        self.var_month.trace_add("write", self.update_date_str)
        self.var_day.trace_add("write", self.update_date_str)
        self.folder_path.trace_add("write", lambda *a: self.root.after(500, self.check_status))
        self.date_val.trace_add("write", lambda *a: self.root.after(300, self.check_status))

    def _configure_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", font=("Segoe UI", 9), background=self.CLR_BG)
        style.configure("TFrame", background=self.CLR_BG)
        style.configure("TLabel", background=self.CLR_BG, foreground=self.CLR_TEXT_SEC)
        style.configure("Card.TFrame", background=self.CLR_CARD)
        style.configure("Card.TLabel", background=self.CLR_CARD, foreground=self.CLR_TEXT)
        style.configure("Heading.TLabel", background=self.CLR_BG, foreground=self.CLR_TEXT,
                         font=("Segoe UI", 11, "bold"))

        # Notebook - dark tabs with bottom accent on active
        style.layout("TNotebook.Tab", [
            ("Notebook.tab", {
                "children": [
                    ("Notebook.padding", {
                        "children": [
                            ("Notebook.focus", {
                                "children": [
                                    ("Notebook.label", {})
                                ],
                                "border": [0, 0, 2, 0],
                                "sticky": "nsew"
                            })
                        ]
                    })
                ]
            })
        ])
        style.configure("TNotebook", background=self.CLR_BG, borderwidth=0, tabmargins=[2, 5, 2, 2])
        style.configure("TNotebook.Tab", background=self.CLR_BG, foreground=self.CLR_TEXT_SEC,
                         font=("Segoe UI", 10, "bold"), padding=[24, 10],
                         borderwidth=0, lightcolor=self.CLR_BG, darkcolor=self.CLR_BG)
        style.map("TNotebook.Tab",
                  background=[("selected", self.CLR_CARD), ("active", self.CLR_BG)],
                  foreground=[("selected", self.CLR_SLATE_50), ("active", self.CLR_TEXT_SEC)])
        style.configure("Notebook.focus", borderwidth=[0, 0, 2, 0],
                          lightcolor=self.CLR_PRIMARY, darkcolor=self.CLR_PRIMARY)

        # Entry & Spinbox - dark
        style.configure("TEntry", fieldbackground=self.CLR_CARD, bordercolor=self.CLR_BORDER,
                         font=("Segoe UI", 9))
        style.map("TEntry", bordercolor=[("focus", self.CLR_PRIMARY)])
        style.configure("TSpinbox", fieldbackground=self.CLR_CARD, arrowsize=14,
                         bordercolor=self.CLR_BORDER)
        style.map("TSpinbox", bordercolor=[("focus", self.CLR_PRIMARY)])

        # Progressbar
        style.configure("TProgressbar", troughcolor="#0F172A",
                         background=self.CLR_PRIMARY, thickness=6)
        style.configure("Horizontal.TProgressbar", troughcolor="#0F172A",
                          background=self.CLR_PRIMARY, thickness=6)

        # Treeview - dark
        style.configure("Dashboard.Treeview",
                         rowheight=28, font=("Segoe UI", 9),
                         background=self.CLR_CARD, fieldbackground=self.CLR_CARD,
                         foreground=self.CLR_TEXT, borderwidth=0)
        style.configure("Dashboard.Treeview.Heading",
                         font=("Segoe UI", 9, "bold"),
                         background=self.CLR_CARD, foreground="#E2E8F0",
                         borderwidth=0, padding=[8, 6])
        style.map("Dashboard.Treeview",
                  background=[("selected", "#1E3A5F")],
                  foreground=[("selected", "white")])

    def update_date_str(self, *args):
        try:
            y = self.var_year.get()
            m = self.var_month.get().zfill(2)
            d = self.var_day.get().zfill(2)
            self.date_val.set(f"{y}-{m}-{d}")
        except Exception:
            pass

    # ---- Helper: modern flat button with hover ----
    def _mk_btn(self, parent, text, bg, fg, command=None, font_args=None,
                 padx=14, pady=9, width=None, state=None, hover_fg=None):
        opts = dict(text=text, bg=bg, fg=fg, relief="flat", bd=0,
                    padx=padx, pady=pady, cursor="hand2",
                    highlightthickness=0, overrelief="flat",
                    font=font_args or ("Segoe UI", 9, "bold"))
        if command:
            opts["command"] = command
        if width:
            opts["width"] = width
        if state:
            opts["state"] = state
        b = tk.Button(parent, **opts)
        bg_orig, fg_orig = bg, fg
        hover_fg = hover_fg or fg_orig
        def on_enter(e): b.configure(bg=self._lighten(bg_orig), fg=hover_fg)
        def on_leave(e): b.configure(bg=bg_orig, fg=fg_orig)
        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)
        return b

    @staticmethod
    def _lighten(hex_color, factor=1.25):
        hex_color = hex_color.lstrip("#")
        r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
        r = min(255, int(r * factor))
        g = min(255, int(g * factor))
        b = min(255, int(b * factor))
        return f"#{r:02x}{g:02x}{b:02x}"

    def _build_ui(self):
        # ---- HEADER BAR (light, clean) ----
        header = tk.Frame(self.root, bg=self.CLR_CARD, height=68)
        header.pack(fill="x")
        header.pack_propagate(False)

        # Left color accent strip
        tk.Frame(header, bg=self.CLR_PRIMARY, width=6).pack(side="left", fill="y")

        header_inner = tk.Frame(header, bg=self.CLR_CARD)
        header_inner.pack(fill="both", expand=True, padx=14)

        if os.path.exists(self.logo_path):
            try:
                img = Image.open(self.logo_path)
                aspect = img.width / img.height
                img = img.resize((int(48 * aspect), 48), Image.LANCZOS)
                self._logo_img = ImageTk.PhotoImage(img)
                tk.Label(header_inner, image=self._logo_img, bg=self.CLR_CARD
                         ).pack(side="left", padx=(4, 14), pady=10)
            except Exception:
                pass

        title_frame = tk.Frame(header_inner, bg=self.CLR_CARD)
        title_frame.pack(side="left", fill="y", pady=10)
        tk.Label(title_frame, text="SCADA Tracker Suite", bg=self.CLR_CARD,
                 font=("Segoe UI", 16, "bold"), fg=self.CLR_TEXT).pack(anchor="w")
        tk.Label(title_frame, text="GET Engineering  \u2022  Solar Tracker Analysis Pipeline",
                 bg=self.CLR_CARD, font=("Segoe UI", 8), fg=self.CLR_TEXT_SEC).pack(anchor="w")

        # Version badge (pill)
        ver_frame = tk.Frame(header_inner, bg=self.CLR_PRIMARY_DK, padx=14, pady=4)
        ver_frame.pack(side="right", pady=16, padx=10)
        ver_frame.configure(highlightbackground=self.CLR_PRIMARY, highlightthickness=1, relief="flat")
        tk.Label(ver_frame, text="v2.13", bg=self.CLR_PRIMARY_DK, fg="white",
                  font=("Segoe UI", 10, "bold")).pack()

        # Bottom border
        tk.Frame(self.root, bg=self.CLR_BORDER, height=1).pack(fill="x")

        # ---- CONFIGURATION CARD ----
        cfg_card = tk.Frame(self.root, bg=self.CLR_CARD, bd=0,
                            highlightbackground=self.CLR_BORDER, highlightthickness=1)
        cfg_card.pack(fill="x", padx=14, pady=(10, 6))

        cfg_header = tk.Frame(cfg_card, bg=self.CLR_CARD)
        cfg_header.pack(fill="x", padx=16, pady=(10, 2))
        tk.Label(cfg_header, text="\u2699  Configuration", bg=self.CLR_CARD,
                 font=("Segoe UI", 11, "bold"), fg=self.CLR_TEXT).pack(side="left")

        cfg_body = tk.Frame(cfg_card, bg=self.CLR_CARD)
        cfg_body.pack(fill="x", padx=16, pady=(2, 12))

        # Row 1: Root folder
        row1 = tk.Frame(cfg_body, bg=self.CLR_CARD)
        row1.pack(fill="x", pady=4)
        tk.Label(row1, text="Root Folder:", bg=self.CLR_CARD,
                 font=("Segoe UI", 9, "bold"), fg=self.CLR_TEXT).pack(side="left")
        tk.Entry(row1, textvariable=self.folder_path, width=60,
                  font=("Segoe UI", 9), relief="solid", bd=1,
                  bg=self.CLR_CARD, fg=self.CLR_TEXT,
                  highlightcolor=self.CLR_PRIMARY, highlightthickness=1
                  ).pack(side="left", padx=8, ipady=4)
        self._mk_btn(row1, "\U0001F4C1 Browse", self.CLR_PRIMARY, "white",
                      command=self.browse,
                      font_args=("Segoe UI", 8, "bold")).pack(side="left", padx=2)

        # Row 2: Date
        self.row2 = tk.Frame(cfg_body, bg=self.CLR_CARD)
        self.row2.pack(fill="x", pady=4)
        tk.Label(self.row2, text="Date:", bg=self.CLR_CARD,
                  font=("Segoe UI", 9, "bold"), fg=self.CLR_TEXT_SEC).pack(side="left")

        date_frame = tk.Frame(self.row2, bg=self.CLR_CARD)
        date_frame.pack(side="left", padx=8)
        ttk.Spinbox(date_frame, from_=2020, to=2035, textvariable=self.var_year,
                       width=6).pack(side="left", padx=(0, 2))
        tk.Label(date_frame, text="-", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC,
                  font=("Segoe UI", 11, "bold")).pack(side="left")
        ttk.Spinbox(date_frame, from_=1, to=12, textvariable=self.var_month,
                       width=3, format="%02.0f").pack(side="left", padx=2)
        tk.Label(date_frame, text="-", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC,
                  font=("Segoe UI", 11, "bold")).pack(side="left")
        ttk.Spinbox(date_frame, from_=1, to=31, textvariable=self.var_day,
                       width=3, format="%02.0f").pack(side="left", padx=2)

        tk.Label(self.row2, textvariable=self.date_val, bg=self.CLR_CARD,
                  fg=self.CLR_SLATE_200, font=("Segoe UI", 10)).pack(side="left", padx=8)

        self._mk_btn(self.row2, "\U0001F504", self.CLR_PRIMARY_DK, "white",
                       command=self.check_status, padx=10, pady=3,
                       font_args=("Segoe UI", 10)).pack(side="left", padx=4)

        # ---- TABS ----
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=(6, 10))
        self.tab_pipe = ttk.Frame(self.tabs)
        self.tab_dash = ttk.Frame(self.tabs)
        self.tabs.add(self.tab_pipe, text="  \u25B6  Pipeline  ")
        self.tabs.add(self.tab_dash, text="  \u2665  Health Dashboard  ")

        self._build_pipeline_tab()
        self._build_dashboard_tab()

    def _build_pipeline_tab(self):
        outer = tk.Frame(self.tab_pipe, bg=self.CLR_BG)
        outer.pack(fill="both", expand=True)

        # ---- PRIMARY CTA ----
        cta_card = tk.Frame(outer, bg=self.CLR_CARD, bd=0,
                              highlightbackground=self.CLR_PRIMARY, highlightthickness=1,
                              padx=16, pady=14)
        cta_card.pack(fill="x", padx=14, pady=(10, 6))

        cta_inner = tk.Frame(cta_card, bg=self.CLR_CARD)
        cta_inner.pack(fill="x")
        tk.Label(cta_inner, text="\u26A1  QUICK RUN ALL", bg=self.CLR_CARD,
                  font=("Segoe UI", 14, "bold"), fg=self.CLR_TEXT).pack(side="left")
        tk.Label(cta_inner, text="Extract \u2192 Merge \u2192 Overview \u2192 Plots",
                  bg=self.CLR_CARD, font=("Segoe UI", 8), fg=self.CLR_TEXT_SEC
                  ).pack(side="left", padx=(10, 0))
        self.btn_quick = self._mk_btn(cta_inner, "RUN \u2192",
                                       self.CLR_PRIMARY, "white",
                                       command=self.run_quick_all,
                                       font_args=("Segoe UI", 11, "bold"),
                                       padx=24, pady=10)
        self.btn_quick.pack(side="right")

        # Progress bar under CTA
        self.progress_bar = ttk.Progressbar(outer, mode="determinate")
        self.progress_bar.pack(fill="x", padx=14, pady=(4, 2))
        self._progress_label = tk.Label(outer, text="", bg=self.CLR_BG,
                                         font=("Segoe UI", 7), fg=self.CLR_TEXT_SEC)
        self._progress_label.pack(anchor="w", padx=14)

        # ---- COLLAPSIBLE ADVANCED CONTROLS ----
        adv_card = tk.Frame(outer, bg=self.CLR_CARD, bd=0)
        adv_card.pack(fill="x", padx=14, pady=(4, 4))

        self._adv_expanded = False
        self._adv_built = False
        self._adv_card = adv_card
        self._adv_inner = None

        def toggle_advanced():
            self._adv_expanded = not self._adv_expanded
            if self._adv_expanded:
                self._adv_inner.pack(fill="x", padx=0, pady=(8, 10))
                self._adv_arrow.config(text="\u25BC")
                adv_card.configure(highlightbackground=self.CLR_PRIMARY, highlightthickness=1,
                                     bg=self.CLR_CARD)
                if not self._adv_built:
                    self._build_advanced_controls(self._adv_inner)
                    self._adv_built = True
            else:
                self._adv_inner.pack_forget()
                self._adv_arrow.config(text="\u25B6")
                adv_card.configure(highlightbackground=self.CLR_BORDER, highlightthickness=0,
                                     bg=self.CLR_BG)

        adv_header = tk.Frame(adv_card, bg=self.CLR_CARD)
        adv_header.pack(fill="x", padx=14, pady=(8, 4))
        tk.Label(adv_header, text="\u25B6  Advanced Step Controls", bg=self.CLR_CARD,
                  font=("Segoe UI", 9, "bold"), fg=self.CLR_TEXT_SEC,
                  cursor="hand2").pack(side="left")
        self._adv_arrow = tk.Label(adv_header, text="\u25B6", bg=self.CLR_CARD,
                                     font=("Segoe UI", 9), fg=self.CLR_TEXT_SEC)
        self._adv_arrow.pack(side="left", padx=(2, 0))
        adv_header.bind("<Button-1>", lambda e: toggle_advanced())
        self._adv_arrow.bind("<Button-1>", lambda e: toggle_advanced())

        self._adv_inner = tk.Frame(adv_card, bg=self.CLR_BG)

        # ---- CONSOLE LOG ----
        log_card = tk.Frame(outer, bg=self.CLR_CARD, bd=0,
                              highlightbackground=self.CLR_BORDER, highlightthickness=1)
        log_card.pack(fill="both", expand=True, padx=14, pady=(4, 10))

        log_header = tk.Frame(log_card, bg=self.CLR_PRIMARY_DK)
        log_header.pack(fill="x")
        tk.Label(log_header, text="\u25B8  Output Log", bg=self.CLR_PRIMARY_DK, fg="white",
                  font=("Segoe UI", 9, "bold")).pack(side="left", padx=12, pady=5)
        self._mk_btn(log_header, "Clear", self.CLR_PRIMARY_DK, "white",
                       font_args=("Segoe UI", 7, "bold"), padx=10, pady=3,
                       command=lambda: (self.log_text.config(state="normal"),
                                        self.log_text.delete("1.0", "end"),
                                        self.log_text.config(state="disabled"))
                       ).pack(side="right", padx=8, pady=3)

        self.log_text = tk.Text(log_card, height=8, bg=self.CLR_CARD, fg=self.CLR_TEXT,
                                  font=("Consolas", 9), state="disabled", wrap="word",
                                  insertbackground=self.CLR_TEXT,
                                  selectbackground=self.CLR_PRIMARY, selectforeground="white",
                                  bd=0, padx=12, pady=8)
        self.log_text.pack(fill="both", expand=True)

    def _build_advanced_controls(self, parent):
        # ---- Pipeline Steps ----
        tk.Label(parent, text="Pipeline Steps", bg=self.CLR_BG,
                  font=("Segoe UI", 8, "bold"), fg=self.CLR_TEXT_SEC
                  ).pack(anchor="w", pady=(0, 6))
        step_grid = tk.Frame(parent, bg=self.CLR_BG)
        step_grid.pack(fill="x")
        steps = [
            ("1. Extract", self.run_step1, "btn1"),
            ("2. Merge", self.run_step2, "btn2"),
            ("3. Overview", self.run_step3, "btn3"),
            ("4. Plots", self.run_step4, "btn4"),
            ("5. Health", self.run_step5, "btn5"),
        ]
        for i, (txt, cmd, attr) in enumerate(steps):
            f = tk.Frame(step_grid, bg=self.CLR_BG)
            f.grid(row=0, column=i, padx=2, pady=2, sticky="ew")
            step_grid.grid_columnconfigure(i, weight=1)
            btn = self._mk_btn(f, txt, self.CLR_CARD, "#CBD5E1",
                                   command=cmd, font_args=("Segoe UI", 8, "bold"),
                                   padx=6, pady=5, hover_fg=self.CLR_SLATE_50)
            btn.pack(fill="x")
            setattr(self, attr, btn)

        # ---- NCU Scope Filter (segmented pill toggle) ----
        tk.Frame(parent, bg=self.CLR_BG, height=4).pack(fill="x")
        tk.Label(parent, text="NCU Scope", bg=self.CLR_BG,
                  font=("Segoe UI", 8, "bold"), fg=self.CLR_TEXT_SEC
                  ).pack(anchor="w", pady=(6, 4))
        ncu_row = tk.Frame(parent, bg=self.CLR_CARD, bd=1,
                            highlightbackground=self.CLR_BORDER, highlightthickness=1)
        ncu_row.pack(fill="x")
        self._ncu_btns = {}
        ncu_items = [("All", "ALL"), ("NCU 1", "NCU1"), ("NCU 2", "NCU2"), ("NCU 3", "NCU3")]
        for i, (txt, key) in enumerate(ncu_items):
            f = tk.Frame(ncu_row, bg=self.CLR_CARD)
            f.pack(side="left", fill="x", expand=True)
            btn = self._mk_btn(f, txt, self.CLR_CARD, "#CBD5E1",
                                     font_args=("Segoe UI", 8, "bold"), padx=8, pady=5,
                                     hover_fg=self.CLR_SLATE_50)
            btn.pack(fill="x", padx=(1, 0) if i > 0 else (0, 0))
            self._ncu_btns[key] = btn
            if key == "ALL":
                btn.configure(bg=self.CLR_PRIMARY_DK, fg=self.CLR_SLATE_50)

        # ---- Report Exports ----
        tk.Frame(parent, bg=self.CLR_BG, height=4).pack(fill="x")
        tk.Label(parent, text="Report Exports", bg=self.CLR_BG,
                  font=("Segoe UI", 8, "bold"), fg=self.CLR_TEXT_SEC
                  ).pack(anchor="w", pady=(8, 4))
        export_row = tk.Frame(parent, bg=self.CLR_BG)
        export_row.pack(fill="x")
        exports = [
            ("PDF Full", self.run_pdf_full, "btn6"),
            ("PDF Sample", self.run_pdf_random, "btn7"),
            ("DOCX Full", self.run_official_report, "btn8"),
            ("DOCX Sample", self.run_official_report_sample, "btn8b"),
        ]
        for i, (txt, cmd, attr) in enumerate(exports):
            f = tk.Frame(export_row, bg=self.CLR_BG)
            f.grid(row=0, column=i, padx=2, pady=2, sticky="ew")
            export_row.grid_columnconfigure(i, weight=1)
            btn = self._mk_btn(f, txt, self.CLR_CARD, "#CBD5E1",
                                   command=cmd, state="disabled",
                                   font_args=("Segoe UI", 7, "bold"), padx=6, pady=5,
                                   hover_fg=self.CLR_SLATE_50)
            btn.pack(fill="x")
            setattr(self, attr, btn)

    def _build_dashboard_tab(self):
        # Banner
        banner = tk.Frame(self.tab_dash, bg=self.CLR_PRIMARY_DK)
        banner.pack(fill="x")
        self.dash_label = tk.Label(banner,
                                    text="\u2665  Run Health Check (Step 5) to populate this dashboard.",
                                    bg=self.CLR_PRIMARY_DK, fg="white",
                                    font=("Segoe UI", 10, "bold"), pady=10, padx=14, anchor="w")
        self.dash_label.pack(side="left", fill="x", expand=True)
        self._mk_btn(banner, "\U0001F4BE Export CSV", self.CLR_PRIMARY, "white",
                      command=self.export_health_csv,
                      font_args=("Segoe UI", 8, "bold"), padx=14, pady=6
                      ).pack(side="right", padx=12, pady=6)

        # Legend
        legend = tk.Frame(self.tab_dash, bg=self.CLR_CARD, pady=8)
        legend.pack(fill="x", padx=8)
        for label, bg, fg in [
            (" \u25CF STUCK ", "#450A0A", "#FCA5A5"),
            (" \u25CF HIGH WIND ", "#451A03", "#FDBA74"),
            (" \u25CF NO DATA ", "#2E1065", "#D8B4FE"),
            (" \u25CF COMM ERR ", "#422006", "#FDE047"),
            (" \u25CF JUMP ", "#083344", "#67E8F9"),
            (" \u25CF LOW ANGLE ", "#064E3B", "#6EE7B7"),
        ]:
            tk.Label(legend, text=label, bg=bg, fg=fg,
                     font=("Segoe UI", 7, "bold"), padx=8, pady=3,
                     relief="flat").pack(side="left", padx=3, pady=2)
        tk.Label(legend, text="Double-click row \u2192 view plot",
                  bg=self.CLR_CARD, fg="#636e72",
                  font=("Segoe UI", 8, "italic")).pack(side="right", padx=10)

        # Treeview
        cols = ("NCU", "TCU", "Type", "Severity", "Details")
        frame = tk.Frame(self.tab_dash, bg=self.CLR_CARD,
                         highlightbackground=self.CLR_BORDER, highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=10, pady=(4, 10))

        self.tree = ttk.Treeview(frame, columns=cols, show="headings", style="Dashboard.Treeview")
        for col, width, anchor in [
            ("NCU", 56, "center"), ("TCU", 62, "center"),
            ("Type", 160, "w"), ("Severity", 150, "w"), ("Details", 0, "w")
        ]:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, anchor=anchor, minwidth=width,
                             stretch=(col == "Details"))
        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscroll=vsb.set, xscroll=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self.on_dash_double_click)

        for tag, bg, fg in [
            ("stuck",       "#450A0A", "#FCA5A5"),
            ("stuck_multi", "#450A0A", "#FCA5A5"),
            ("wind",        "#451A03", "#FDBA74"),
            ("wind_multi",  "#451A03", "#FDBA74"),
            ("nodata",      "#2E1065", "#D8B4FE"),
            ("nodata_multi","#2E1065", "#D8B4FE"),
            ("comm",        "#422006", "#FDE047"),
            ("comm_multi",  "#422006", "#FDE047"),
            ("jump",        "#083344", "#67E8F9"),
            ("jump_multi",  "#083344", "#67E8F9"),
            ("low",         "#064E3B", "#6EE7B7"),
            ("low_multi",   "#064E3B", "#6EE7B7"),
        ]:
            self.tree.tag_configure(tag, background=bg, foreground=fg)

    def open_calendar(self):
        try:
            y = int(self.var_year.get())
            m = int(self.var_month.get())
            d = int(self.var_day.get())
        except ValueError:
            y, m, d = datetime.now().year, datetime.now().month, datetime.now().day

        def on_pick(dt):
            self.var_year.set(str(dt.year))
            self.var_month.set(str(dt.month).zfill(2))
            self.var_day.set(str(dt.day).zfill(2))

        cal = CalendarPopup(self.row2, y, m, d, on_pick)
        cal.pack(fill="x", padx=8, pady=(0, 8))

    def open_advanced(self):
        AdvancedSettingsDialog(self.root, self)

    def browse(self):
        d = filedialog.askdirectory()
        if d:
            self.folder_path.set(d)

    def run_thread(self, target):
        threading.Thread(target=target, daemon=True).start()

    def check_status(self):
        base = self.folder_path.get()
        date = self.date_val.get()
        if not base or not date or len(date) < 10:
            return
        y, m = date[:4], date[5:7]
        raw_dir = os.path.join(base, "01_Original_files", y, m, date)
        down_dir = os.path.join(base, "02_DownSampled_Files", y, m, date)
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        plots_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")

        has_raw = os.path.isdir(raw_dir)
        has_down = os.path.isdir(down_dir) and bool(glob.glob(os.path.join(down_dir, "*.csv")))
        has_merged = os.path.isfile(merged)
        has_plots = os.path.isdir(plots_dir) and bool(glob.glob(os.path.join(plots_dir, "*.png")))

        def _state(condition, done=False):
            if done:
                return ("normal", "#334155", self.CLR_SLATE_50)
            return ("normal", self.CLR_PRIMARY_DK, self.CLR_SLATE_50) if condition else ("disabled", self.CLR_CARD, "#CBD5E1")

        def _set_btn(btn_name, state, bg=None, fg=None):
            btn = getattr(self, btn_name, None)
            if btn:
                btn.configure(state=state, bg=bg or btn.cget("bg"), fg=fg or btn.cget("fg"))

        s, bg, fg = _state(has_raw)
        _set_btn("btn1", s,
                   bg="#334155" if has_down else bg,
                   fg=self.CLR_SLATE_50 if has_down else fg)
        s, bg, fg = _state(has_down)
        _set_btn("btn2", s,
                   bg="#334155" if has_merged else bg,
                   fg=self.CLR_SLATE_50 if has_merged else fg)
        s, bg, fg = _state(has_merged)
        _set_btn("btn3", s)
        _set_btn("btn4", s)
        _set_btn("btn5", s)
        _set_btn("btn6", "normal" if has_plots else ("normal" if has_merged else "disabled"))
        _set_btn("btn7", s)
        _set_btn("btn8", "normal" if has_merged else "disabled")
        _set_btn("btn8b", "normal" if has_merged else "disabled")
        _set_btn("btn_quick", "normal" if has_raw else "disabled")
        self.root.after(100, self._apply_step_states)

    def _show_progress(self, maximum):
        self.progress_bar.config(maximum=maximum, value=0)
        self.progress_bar.pack(fill="x", pady=2)

    def _update_progress(self, value):
        self.progress_bar.config(value=value)

    def _hide_progress(self):
        self.progress_bar.pack_forget()

    def _detect_step_states(self):
        base, date = self.folder_path.get(), self.date_val.get()
        if not base or not date or len(date) < 10:
            return {}
        y, m = date[:4], date[5:7]
        states = {}
        step_dirs = {
            "btn1": os.path.join(base, "02_DownSampled_Files", y, m, date),
            "btn2": os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv"),
            "btn3": os.path.join(base, "04_Tracker_plots_angles", y, m, date),
            "btn4": os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots"),
            "btn5": os.path.join(base, "04_Tracker_plots_angles", y, m, date),
            "btn6": os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Report_{date}.pdf"),
            "btn7": os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Sample_{date}.pdf"),
            "btn8": os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker.docx"),
            "btn8b": os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker SAMPLE.docx"),
        }
        for key, path in step_dirs.items():
            if key in ("btn3", "btn4", "btn5"):
                states[key] = os.path.isdir(path) and bool(glob.glob(os.path.join(path, "*")))
            elif key == "btn1":
                states[key] = os.path.isdir(path) and bool(os.listdir(path))
            else:
                states[key] = os.path.isfile(path)
        return states

    def _apply_step_states(self):
        states = self._detect_step_states()
        for key, done in states.items():
            btn = getattr(self, key, None)
            if not btn:
                continue
            txt = btn.cget("text").replace(" \u2713", "")
            if done:
                btn.configure(bg="#334155", fg=self.CLR_SLATE_50,
                              activebackground="#3B4B61", text=txt + " \u2713")
            else:
                btn.configure(bg=self.CLR_CARD, fg="#CBD5E1",
                              activebackground=self.CLR_CARD, text=txt)
        has_any = any(states.values())
        self.btn_quick.configure(state="normal" if has_any else "disabled")

    def run_step1(self):
        self.run_thread(self.exec_step1)

    def exec_step1(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        in_d = os.path.join(base, "01_Original_files", y, m, date)
        out_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        os.makedirs(out_d, exist_ok=True)
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 1: EXTRACT")

        for txt in glob.glob(os.path.join(in_d, "*.txt")):
            new = os.path.splitext(txt)[0] + ".csv"
            try:
                os.rename(txt, new)
                print(f"  Renamed: {os.path.basename(txt)} -> {os.path.basename(new)}")
            except Exception as e:
                print(f"  Rename failed: {e}")

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        if total == 0:
            print("  No files found in source folder.")
            return

        print(f"  Found {total} files to extract.")
        self.root.after(0, lambda: self._show_progress(total))
        args_list = [(f, os.path.join(out_d, os.path.basename(f))) for f in files]
        completed = 0

        with ProcessPoolExecutor(self.cpu_cores) as ex:
            futures = {ex.submit(worker_extract, a): a[0] for a in args_list}
            for fut in as_completed(futures):
                completed += 1
                fname = os.path.basename(futures[fut])
                res = fut.result()
                parts = res.split(":")
                status = parts[0]
                rows = parts[2] if len(parts) > 2 else ""
                print(f"  [{completed:>3}/{total}] {status} - {fname}" + (f" ({rows} rows)" if rows else ""))
                c = completed
                self.root.after(0, lambda v=c: self._update_progress(v))

        self.root.after(0, self._hide_progress)
        print(f"  Extract complete ({completed}/{total} files).")
        self.root.after(0, self.check_status)

    def run_step2(self):
        self.run_thread(self.exec_step2)

    def exec_step2(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        in_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        out_d = os.path.join(base, "03_Merged_files", y, m)
        os.makedirs(out_d, exist_ok=True)
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 2: MERGE")

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        print(f"  Found {total} files. Batch merging...")

        BATCH = 6
        chunks = []
        batches = [files[i:i + BATCH] for i in range(0, total, BATCH)]

        for i, batch in enumerate(batches):
            print(f"  Batch {i + 1}/{len(batches)} ({len(batch)} files)...")
            with ProcessPoolExecutor(self.cpu_cores) as ex:
                dfs = list(ex.map(worker_read_csv, batch))
            if not dfs:
                continue
            bd = pd.concat(dfs, ignore_index=True, copy=False)
            bd["Timestamp"] = pd.to_datetime(bd["Timestamp"], format="%d/%m/%Y %H:%M:%S.%f")
            mini = bd.set_index("Timestamp").groupby(["NCU", "TCU", "TC", "Parametro"]).resample("1min")["Valore"].mean().reset_index()
            chunks.append(mini)
            del bd, dfs
            gc.collect()
            print(f"  > Batch {i + 1} reduced to {len(mini)} rows.")

        print("  Concatenating all batches...")
        full = pd.concat(chunks, ignore_index=True, copy=False)
        final = full.groupby(["NCU", "TCU", "TC", "Parametro", "Timestamp"])["Valore"].mean().reset_index()
        out_file = os.path.join(out_d, f"{date}_1min_merged.csv")
        final.to_csv(out_file, index=False)
        print(f"  Merged CSV saved: {out_file}")
        del final, chunks, full
        gc.collect()
        self.root.after(0, self.check_status)

    def run_step3(self):
        self.run_thread(self.exec_step3)

    def exec_step3(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 3: GENERATE OVERVIEW")
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        msg = worker_overview_analysis(csv_p, out_d, date, self.angle_threshold)
        print(f"  {msg}")
        self.root.after(0, self.check_status)

    def show_overview(self, suffix):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        path = os.path.normpath(os.path.join(base, "04_Tracker_plots_angles", y, m, date, f"NCU_TCU_{date}_{suffix}.png"))
        if not os.path.exists(path):
            print(f"Overview image not found: {path}\nRun Step 3 first.")
            return
        try:
            os.startfile(path)
        except Exception:
            import subprocess
            subprocess.run(["explorer", path], shell=True)

    def run_step4(self):
        self.run_thread(self.exec_step4)

    def exec_step4(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en} / {it}", flush=True)
            self.root.after(0, lambda: messagebox.showerror(
                "Validation Error / Errore Validazione", f"{en}\n{it}"))
            return
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 4: INDIVIDUAL PLOTS")
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        os.makedirs(out_d, exist_ok=True)
        df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        groups = [(n, t, g.to_dict("list"), os.path.join(out_d, f"TX_{n}_TCU_{int(t)}.png"))
                  for (n, t), g in df.groupby(["NCU", "TCU"])]
        total = len(groups)
        print(f"  Queuing {total} plots...")
        del df
        gc.collect()
        self.root.after(0, lambda: self._show_progress(total))
        done = [0]
        with ProcessPoolExecutor(4) as ex:
            for res in ex.map(worker_plot_file, groups):
                done[0] += 1
                d = done[0]
                if d % 20 == 0:
                    print(f"  Plots done: {d}/{total}")
                self.root.after(0, lambda v=d: self._update_progress(v))
        self.root.after(0, self._hide_progress)
        print(f"  Individual plots saved ({done[0]} files).")
        self.root.after(0, self.check_status)

    def run_step5(self):
        self.run_thread(self.exec_step5)

    def exec_step5(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en} / {it}", flush=True)
            self.root.after(0, lambda: messagebox.showerror(
                "Validation Error / Errore Validazione", f"{en}\n{it}"))
            return
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 5: HEALTH CHECK")
        issues = worker_health_check(csv_p, date, self.angle_threshold, self.dev_threshold)
        print(f"  Health check found {len(issues)} issues.")
        self.root.after(0, lambda: self.show_health_results(issues))

    def show_health_results(self, issues):
        self.tabs.select(self.tab_dash)
        for r in self.tree.get_children():
            self.tree.delete(r)

        type_priority = {
            "STUCK": 0, "HIGH WIND MODE": 1, "NO DATA": 2,
            "COMM ERROR": 3, "SUDDEN JUMP": 4, "LOW ANGLE": 5
        }
        issues.sort(key=lambda x: (type_priority.get(x["Type"], 9), x["NCU"], x["TCU"]))

        counts = Counter((i["NCU"], i["TCU"]) for i in issues)
        multi = {k for k, v in counts.items() if v > 1}

        self.health_issues = {}
        type_tag_map = {
            "STUCK": "stuck", "HIGH WIND MODE": "wind",
            "NO DATA": "nodata", "COMM ERROR": "comm",
            "SUDDEN JUMP": "jump", "LOW ANGLE": "low",
        }
        for issue in issues:
            key = (issue["NCU"], issue["TCU"])
            self.health_issues.setdefault(key, []).append(issue)
            is_multi = key in multi
            tag_base = type_tag_map.get(issue["Type"], "low")
            tag = f"{tag_base}_multi" if is_multi else tag_base
            msg = issue["Msg"] + ("  [+combined]" if is_multi else "")
            self.tree.insert("", "end",
                             values=(issue["NCU"], issue["TCU"], issue["Type"], issue["Sev"], msg),
                             tags=(tag,))

        stuck_count = sum(1 for i in issues if i["Type"] == "STUCK")
        wind_count = sum(1 for i in issues if i["Type"] == "HIGH WIND MODE")
        physical_count = sum(1 for i in issues if i["Type"] == "STUCK" and "PHYSICAL" in i.get("Msg", ""))
        summary = f"{len(issues)} issues"
        if stuck_count:
            summary += f"  |  {stuck_count} STUCK"
        if wind_count:
            summary += f"  |  {wind_count} HIGH WIND"
        if physical_count:
            summary += f"  |  {physical_count} PHYSICAL PROBLEMS"
        if multi:
            summary += f"  |  {len(multi)} trackers with multiple issues [+combined]"
        self.dash_label.config(text=summary)

    def on_dash_double_click(self, event):
        item = self.tree.selection()
        if not item:
            return
        vals = self.tree.item(item[0], "values")
        ncu, tcu = int(vals[0]), int(vals[1])
        issue_type = vals[2]
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]

        img_path = os.path.normpath(os.path.join(
            base, "04_Tracker_plots_angles", y, m, date,
            "each_tracker_plots", f"TX_{ncu}_TCU_{int(tcu)}.png"
        ))

        if issue_type in ("STUCK", "HIGH WIND MODE"):
            self.show_stuck_detail(ncu, tcu, img_path, date)
        elif os.path.exists(img_path):
            try:
                os.startfile(img_path)
            except Exception:
                self.show_live_plot(ncu, tcu, date)
        else:
            self.show_live_plot(ncu, tcu, date)

    def show_stuck_detail(self, ncu, tcu, img_path, date):
        key = (ncu, tcu)
        issues_for_tracker = self.health_issues.get(key, [])
        stuck_issues = [i for i in issues_for_tracker if i["Type"] in ("STUCK", "HIGH WIND MODE")]

        top = tk.Toplevel(self.root)
        top.title(f"Tracker Detail: NCU {ncu} - TCU {tcu}")
        top.geometry("950x580")

        plot_frame = ttk.Frame(top)
        plot_frame.pack(side="left", fill="both", expand=True)

        base = self.folder_path.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")

        try:
            df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
            df["Timestamp"] = pd.to_datetime(df["Timestamp"])
            sub = df[(df["NCU"] == ncu) & (df["TCU"] == tcu)]
            target = sub[sub["TC"] == 4].sort_values("Timestamp")
            actual = sub[sub["TC"] == 5].sort_values("Timestamp")

            fig = Figure(figsize=(7, 4.5), dpi=100)
            ax = fig.add_subplot(111)
            if not target.empty:
                ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue", lw=1)
            if not actual.empty:
                ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", lw=1.2)

            for si in stuck_issues:
                if "StuckStart" in si and "StuckEnd" in si:
                    ax.axvspan(si["StuckStart"], si["StuckEnd"], alpha=0.15, color="red")

            ax.set_title(f"Tracker {tcu} - NCU {ncu} - TCU {tcu}")
            ax.set_ylabel("Angle (deg)")
            ax.legend(fontsize=8)
            ax.grid(True)
            fig.tight_layout()

            canvas = FigureCanvasTkAgg(fig, master=plot_frame)
            canvas.draw()
            canvas.get_tk_widget().pack(fill="both", expand=True, padx=5, pady=5)
            del df, sub
        except Exception as e:
            ttk.Label(plot_frame, text=f"Could not load plot:\n{e}").pack(padx=20, pady=20)

        info_frame = tk.Frame(top, bg=self.CLR_CARD, width=240)
        info_frame.pack(side="right", fill="y", padx=5, pady=5)
        info_frame.pack_propagate(False)

        tk.Label(info_frame, text=f"NCU {ncu}  |  TCU {tcu}",
                 bg="#1a73e8", fg="white", font=("Segoe UI", 11, "bold"),
                 pady=8).pack(fill="x")

        for issue in issues_for_tracker:
            color = {"Communication Error": "#ffcdd2", "Critical": "#ffcdd2",
                     "High": "#ffe0b2", "Medium": "#fff9c4", "Low": "#f1f8e9"}.get(issue["Sev"], "white")
            block = tk.Frame(info_frame, bg=color, padx=8, pady=6)
            block.pack(fill="x", padx=5, pady=4)
            tk.Label(block, text=issue["Type"], bg=color, font=("Segoe UI", 9, "bold")).pack(anchor="w")
            tk.Label(block, text=f"Severity: {issue['Sev']}", bg=color, font=("Segoe UI", 8)).pack(anchor="w")
            tk.Label(block, text=issue["Msg"], bg=color, font=("Segoe UI", 8), wraplength=200, justify="left").pack(anchor="w")
            if "StuckAngle" in issue:
                tk.Label(block, text=f"Stuck at: {issue['StuckAngle']:.1f} deg", bg=color, font=("Segoe UI", 8)).pack(anchor="w")
            if "AvgDev" in issue:
                tk.Label(block, text=f"Avg deviation: {issue['AvgDev']:.1f} deg", bg=color, font=("Segoe UI", 8)).pack(anchor="w")
            if "StuckStart" in issue:
                t0 = issue["StuckStart"]
                t1 = issue["StuckEnd"]
                tk.Label(block, text=f"From: {t0.strftime('%H:%M')}", bg=color, font=("Segoe UI", 8)).pack(anchor="w")
                tk.Label(block, text=f"To:   {t1.strftime('%H:%M')}", bg=color, font=("Segoe UI", 8)).pack(anchor="w")

        ttk.Button(info_frame, text="Open saved PNG",
                   command=lambda: os.startfile(img_path) if os.path.exists(img_path) else None
                   ).pack(pady=10)

    def show_live_plot(self, ncu, tcu, date):
        base = self.folder_path.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(csv_p):
            messagebox.showerror("Error", f"Merged CSV not found:\n{csv_p}")
            return
        try:
            df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
            df["Timestamp"] = pd.to_datetime(df["Timestamp"])
            sub = df[(df["NCU"] == ncu) & (df["TCU"] == tcu)]
            target = sub[sub["TC"] == 4].sort_values("Timestamp")
            actual = sub[sub["TC"] == 5].sort_values("Timestamp")

            top = tk.Toplevel(self.root)
            top.title(f"Live Plot: NCU {ncu} - TCU {tcu}")
            top.geometry("900x480")
            fig = Figure(figsize=(8, 4), dpi=100)
            ax = fig.add_subplot(111)
            if not target.empty:
                ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue")
            if not actual.empty:
                ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", linestyle="--")
            ax.set_title(f"Tracker {tcu} - NCU {ncu} - TCU {tcu}")
            ax.set_ylabel("Angle (deg)")
            ax.legend()
            ax.grid(True)
            if not actual.empty:
                stats = f"Min: {actual['Valore'].min():.1f}\u00b0 | Max: {actual['Valore'].max():.1f}\u00b0"
                ax.text(0.02, 0.02, stats, transform=ax.transAxes, fontsize=9,
                        bbox=dict(boxstyle="round,pad=0.3", facecolor='white', alpha=0.8, edgecolor='#cccccc'))
            fig.tight_layout()
            FigureCanvasTkAgg(fig, master=top).get_tk_widget().pack(fill="both", expand=True)
            del df, sub, target, actual
        except Exception as e:
            messagebox.showerror("Plot Error", str(e))

    def run_pdf_full(self):
        self.run_thread(self.exec_pdf_full)

    def exec_pdf_full(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en} / {it}", flush=True)
            self.root.after(0, lambda: messagebox.showerror(
                "Validation Error / Errore Validazione", f"{en}\n{it}"))
            return
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 6: FULL PDF EXPORT")
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        plots_dir = os.path.join(overview_dir, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Report_{date}.pdf")
        os.makedirs(os.path.dirname(out_pdf), exist_ok=True)

        if not os.path.isdir(plots_dir) or not glob.glob(os.path.join(plots_dir, "*.png")):
            print("  No saved PNG images found. Run Step 4 (Generate Individual Plots) first.")
            print("  Falling back to data-based PDF generation...")
            from matplotlib.backends.backend_pdf import PdfPages
            import matplotlib.image as mpimg
            csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
            if not os.path.isfile(csv_p):
                self.root.after(0, lambda: messagebox.showerror("Error", "Merged CSV not found. Run steps 1-3 first."))
                return
            df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
            df["Timestamp"] = pd.to_datetime(df["Timestamp"])
            with PdfPages(out_pdf) as pdf:
                for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                    ip = os.path.join(overview_dir, f"NCU_TCU_{date}_{sfx}.png")
                    if os.path.exists(ip):
                        img = mpimg.imread(ip)
                        fig, ax = plt.subplots(figsize=(15.5, 11.2))
                        ax.imshow(img)
                        ax.axis('off')
                        pdf.savefig(fig, orientation='landscape', bbox_inches='tight', dpi=1800)
                        plt.close(fig); del img
                for (ncu, tcu), g in df.groupby(["NCU", "TCU"]):
                    t = g[g["TC"] == 4].sort_values("Timestamp")
                    a = g[g["TC"] == 5].sort_values("Timestamp")
                    fig, ax = plt.subplots(figsize=(10, 6))
                    if not t.empty: ax.plot(t["Timestamp"], t["Valore"], label="Target", color="blue", lw=1)
                    if not a.empty: ax.plot(a["Timestamp"], a["Valore"], label="Actual", color="red", lw=1)
                    ax.set_title(f"Tracker {int(tcu)} - NCU {int(ncu)} - TCU {int(tcu)}")
                    ax.grid(True); ax.legend()
                    pdf.savefig(fig, dpi=600); plt.close(fig)
            del df
            gc.collect()
            msg = f"PDF (data-based) saved to:\n{out_pdf}"
        else:
            msg = worker_generate_pdf_from_images(overview_dir, plots_dir, out_pdf, date)

        print(f"  {msg}")
        self.root.after(0, lambda: messagebox.showinfo("PDF Export", msg))
        self.root.after(500, self._apply_step_states)

    def run_pdf_random(self):
        self.run_thread(self.exec_pdf_random)

    def exec_pdf_random(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 7: SAMPLE PDF EXPORT")
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        img_folder = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Sample_{date}.pdf")
        os.makedirs(os.path.dirname(out_pdf), exist_ok=True)
        msg = worker_generate_random_pdf(csv_p, img_folder, out_pdf, date)
        print(f"  {msg}")
        self.root.after(0, lambda: messagebox.showinfo("Sample PDF", msg))
        self.root.after(500, self._apply_step_states)

    def run_official_report(self):
        self.run_thread(self.exec_official_report)

    def exec_official_report(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 8: OFFICIAL DOCX REPORT")

        template_path = os.path.join(base, TEMPLATE_FILENAME)
        if not os.path.isfile(template_path):
            msg = f"Template not found:\n{template_path}\n\nPlace the template file in the root folder."
            print(f"  ERROR: {msg}")
            self.root.after(0, lambda: messagebox.showerror("Template Missing", msg))
            return

        dt = datetime.strptime(date, "%Y-%m-%d")
        out_name = f"{dt.strftime('%Y.%m.%d')} - Report Tracker.docx"
        out_path = os.path.join(base, "05_Tracker_Report_PDF", y, m, out_name)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        msg = worker_generate_official_report(base, date, template_path, out_path, sample_n=0)
        print(f"  {msg}")
        self.root.after(0, lambda: messagebox.showinfo("Official Report", msg))
        self.root.after(500, self._apply_step_states)

    def run_official_report_sample(self):
        self.run_thread(self.exec_official_report_sample)

    def exec_official_report_sample(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] STEP 8b: SAMPLE DOCX REPORT (5 TCU per NCU)")

        template_path = os.path.join(base, TEMPLATE_FILENAME)
        if not os.path.isfile(template_path):
            msg = f"Template not found:\n{template_path}\n\nPlace the template file in the root folder."
            print(f"  ERROR: {msg}")
            self.root.after(0, lambda: messagebox.showerror("Template Missing", msg))
            return

        dt = datetime.strptime(date, "%Y-%m-%d")
        out_name = f"{dt.strftime('%Y.%m.%d')} - Report Tracker SAMPLE.docx"
        out_path = os.path.join(base, "05_Tracker_Report_PDF", y, m, out_name)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)

        msg = worker_generate_official_report(base, date, template_path, out_path, sample_n=5)
        print(f"  {msg}")
        self.root.after(0, lambda: messagebox.showinfo("Sample Report", msg))
        self.root.after(500, self._apply_step_states)

    def run_quick_all(self):
        def _run():
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] === QUICK RUN: Extract -> Merge -> Overview ===")
            self.exec_step1()
            self.exec_step2()
            self.exec_step3()
            print(f"[{datetime.now().strftime('%H:%M:%S')}] === QUICK RUN COMPLETE ===")
        self.run_thread(_run)

    def export_health_csv(self):
        if not self.health_issues:
            messagebox.showinfo("No Data", "Run Health Check first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        rows = []
        for issues in self.health_issues.values():
            for i in issues:
                rows.append({k: v for k, v in i.items() if k in ("NCU", "TCU", "Type", "Sev", "Msg")})
        pd.DataFrame(rows).to_csv(path, index=False)
        messagebox.showinfo("Exported", f"Health report saved to:\n{path}")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    root = tk.Tk()
    app = TrackerSuiteApp(root)
    root.mainloop()