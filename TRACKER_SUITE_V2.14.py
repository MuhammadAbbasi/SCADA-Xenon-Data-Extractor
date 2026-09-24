import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os, csv, glob, re, shutil, json
import pandas as pd
import threading, multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
import sys, time, gc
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
# CONSTANTS & CONFIGURATION
# ==============================================================================

ITALIAN_MONTHS = {
    1: "Gennaio", 2: "Febbraio", 3: "Marzo", 4: "Aprile",
    5: "Maggio", 6: "Giugno", 7: "Luglio", 8: "Agosto",
    9: "Settembre", 10: "Ottobre", 11: "Novembre", 12: "Dicembre"
}
DEFAULT_ROOT = r"//S01/get/2025.01 Mazara 01 A2A/03 - REPORT/Report/04 Tracker report"
TEMPLATE_FILENAME = "YYYY.MM.DD - Report Tracker.docx"

ANGLE_MIN = 31.0
ANGLE_MAX = 142.0
ANGLE_MIN_STUCK = 31.7
ANGLE_STOW = 88.0
ANGLE_STOW_MAX = 90.0

# ==============================================================================
# SOLAR POSITION CALCULATION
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
# MULTIPROCESSING WORKERS
# ==============================================================================

def worker_extract(args):
    infile, outfile = args
    filename = os.path.basename(infile)
    possible_encodings = ["utf-8-sig", "utf-16", "latin1"]
    lines = None
    try:
        for enc in possible_encodings:
            try:
                with open(infile, "r", encoding=enc) as f:
                    lines = f.readlines()
                break
            except UnicodeDecodeError:
                continue
        if not lines:
            return {"status": "error", "worker": "extract", "msg": f"FAILED:{filename}",
                    "traceback": "No parseable encoding"}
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
            return {"status": "ok", "worker": "extract", "msg": f"OK:{filename}:{count}",
                    "traceback": ""}
        except Exception as e:
            import traceback as _tb
            return {"status": "error", "worker": "extract", "msg": f"ERROR:{filename}",
                    "traceback": f"{e}\n{_tb.format_exc()}"}
    except Exception as e:
        import traceback as _tb
        return {"status": "error", "worker": "extract", "msg": f"ERROR:{filename}",
                "traceback": f"{e}\n{_tb.format_exc()}"}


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
        return {"status": "ok", "worker": "read_csv", "df": pd.DataFrame(rows), "msg": "", "traceback": ""}
    except Exception as e:
        import traceback as _tb
        return {"status": "error", "worker": "read_csv", "df": pd.DataFrame(),
                "msg": f"Error reading {filename}", "traceback": f"{e}\n{_tb.format_exc()}"}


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
            return {"status": "error", "worker": "plot", "msg": "Empty",
                    "traceback": "No data for plot"}
        fig, ax = plt.subplots(figsize=(10, 6))
        if not target.empty:
            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue", lw=1)
        if not actual.empty:
            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", lw=1)
        ax.set_title(f"Tracker {tcu} - NCU {ncu} - TCU {tcu}")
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
        del df, target, actual, fig, ax
        return {"status": "ok", "worker": "plot", "msg": "OK", "traceback": ""}
    except Exception as e:
        import traceback as _tb
        try: plt.close('all')
        except Exception: pass
        return {"status": "error", "worker": "plot", "msg": f"Error: {e}",
                "traceback": f"{e}\n{_tb.format_exc()}"}


def worker_overview_analysis(input_csv, output_dir, date_str, threshold=28.0):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')
    try:
        print(f"[OVERVIEW] Processing overview for {date_str}...", flush=True)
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
                    color_val = 0.45 + 0.53 * (i / N) if len(tcus) > 1 else 0.70
                    ax.plot(tmap[tcu]["Timestamp"], tmap[tcu]["actual"], color=cmap(color_val), lw=0.9)
            ax.axhline(threshold, color='red', linestyle='--', lw=0.8, label=f"Threshold {threshold}")
            ax.set_title(title)
            ax.grid(True, alpha=0.3)
            ax.legend(loc="upper right", fontsize=8)
            fig.tight_layout()
            fig.savefig(fname, dpi=1800)
            plt.close(fig)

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
        return {"status": "ok", "worker": "overview", "msg": "Overview Generation Complete", "traceback": ""}
    except Exception as e:
        import traceback as _tb
        return {"status": "error", "worker": "overview", "msg": f"Error: {e}",
                "traceback": f"{e}\n{_tb.format_exc()}"}


def worker_health_check(csv_path, date_str, angle_th=28.0, dev_th=5.0):
    issues = []
    try:
        df = pd.read_csv(csv_path, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        df = df[df["TC"].isin([4, 5])].dropna(subset=["Valore"])

        dt_obj = datetime.strptime(date_str, "%Y-%m-%d")
        sr, ss = get_sun_times(dt_obj)
        start_check = sr + timedelta(minutes=30)
        end_check = ss - timedelta(minutes=30)

        groups = list(df.groupby(["NCU", "TCU"]))

        for i, ((ncu, tcu), g) in enumerate(groups):
            actual_df = g[g["TC"] == 5].sort_values("Timestamp").reset_index(drop=True)
            target_df = g[g["TC"] == 4].sort_values("Timestamp").reset_index(drop=True)

            if actual_df.empty:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "NO DATA",
                               "Msg": "No actual angle data", "Sev": "High"})
                continue

            if (actual_df["Valore"] == 0).any() or (target_df["Valore"] == 0).any():
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "COMM ERROR",
                               "Msg": "Zero value detected (comms error)", "Sev": "Communication Error"})
                continue

            if (actual_df["Valore"] < ANGLE_MIN).any() or (actual_df["Valore"] > ANGLE_MAX).any():
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "COMM ERROR",
                               "Msg": f"Value outside {ANGLE_MIN}-{ANGLE_MAX} range", "Sev": "Communication Error"})
                continue

            diff_series = actual_df["Valore"].diff().abs()
            prev_vals = actual_df["Valore"].shift(1)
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

            valid_jumps = actual_df[(diff_series > 15) & (actual_df["Valore"] > 30) & (prev_vals > 30)]
            real_jumps = valid_jumps[~wind_jumps.loc[valid_jumps.index]]
            if not real_jumps.empty:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "SUDDEN JUMP",
                               "Msg": f"Max jump {diff_series.max():.1f} deg", "Sev": "Medium"})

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
                            stuck_val = float(problematic["Valore_act"].mean())
                            t_start = problematic["Timestamp"].min()
                            t_end = problematic["Timestamp"].max()
                            duration_min = float((t_end - t_start).total_seconds() / 60)

                            is_night_stuck = False
                            if len(daylight) > 0:
                                all_daylight = actual_df[(actual_df["Timestamp"] >= sr) & (actual_df["Timestamp"] <= ss)]
                                is_night_stuck = (len(all_daylight) == 0)
                            else:
                                is_night_stuck = True

                            is_stuck_317 = abs(stuck_val - ANGLE_MIN_STUCK) < 0.5
                            if is_stuck_317:
                                issues.append({
                                    "NCU": int(ncu), "TCU": int(tcu), "Type": "STUCK",
                                    "Msg": f"STUCK at {stuck_val:.1f}\u00b0 (PHYSICAL PROBLEM) | Dev>{dev_th} | {duration_min:.0f}m",
                                    "Sev": "Critical", "StuckAngle": stuck_val,
                                    "StuckStart": t_start.isoformat(), "StuckEnd": t_end.isoformat(),
                                    "AvgDev": float(problematic["deviation"].mean())
                                })
                            elif is_night_stuck:
                                pass
                            elif 85 <= stuck_val <= 98:
                                issues.append({
                                    "NCU": int(ncu), "TCU": int(tcu), "Type": "HIGH WIND MODE",
                                    "Msg": f"Stowed at {stuck_val:.1f}\u00b0 | Dev>{dev_th} | {duration_min:.0f}m",
                                    "Sev": "Low", "StuckAngle": stuck_val,
                                    "StuckStart": t_start.isoformat(), "StuckEnd": t_end.isoformat(),
                                    "AvgDev": float(problematic["deviation"].mean())
                                })
                            else:
                                issues.append({
                                    "NCU": int(ncu), "TCU": int(tcu), "Type": "STUCK",
                                    "Msg": f"Stuck at {stuck_val:.1f}\u00b0 | Dev>{dev_th} | {duration_min:.0f}m",
                                    "Sev": "Medium", "StuckAngle": stuck_val,
                                    "StuckStart": t_start.isoformat(), "StuckEnd": t_end.isoformat(),
                                    "AvgDev": float(problematic["deviation"].mean())
                                })

            min_val = actual_df["Valore"].min()
            if 0.1 < min_val < angle_th:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "LOW ANGLE",
                               "Msg": f"Min angle {min_val:.1f}\u00b0", "Sev": "Low"})

            if len(actual_df) < 10:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "DATA LOSS",
                               "Msg": f"{len(actual_df)} pts", "Sev": "High"})

        del df, groups
        gc.collect()
        return issues
    except Exception as e:
        return [{"NCU": 0, "TCU": 0, "Type": "ERROR", "Msg": str(e), "Sev": "Critical"}]


def worker_generate_pdf_from_images(overview_dir, plots_dir, output_pdf, date_str):
    import matplotlib.pyplot as plt
    import matplotlib.image as mpimg
    from matplotlib.backends.backend_pdf import PdfPages
    matplotlib.use('Agg')

    try:
        os.makedirs(os.path.dirname(output_pdf), exist_ok=True)
        with PdfPages(output_pdf) as pdf:
            for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                img_path = os.path.join(overview_dir, f"NCU_TCU_{date_str}_{sfx}.png")
                if os.path.exists(img_path):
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

            for count, img_path in enumerate(img_files, 1):
                try:
                    img = mpimg.imread(img_path)
                    fig, ax = plt.subplots(figsize=(10, 6))
                    ax.imshow(img)
                    ax.axis('off')
                    pdf.savefig(fig, bbox_inches='tight', dpi=600)
                    plt.close(fig)
                    del img
                except Exception:
                    pass

        return f"Full PDF saved to:\n{output_pdf}"
    except Exception as e:
        return f"Error generating PDF: {e}"


def worker_generate_random_pdf(csv_path, img_folder, output_pdf, date_str):
    import matplotlib.pyplot as plt
    import matplotlib.image as mpimg
    from matplotlib.backends.backend_pdf import PdfPages
    import random
    matplotlib.use('Agg')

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

                for tcu in selected:
                    img_name = f"TX_{int(ncu)}_TCU_{int(tcu)}.png"
                    img_path = os.path.join(img_folder, img_name)
                    fig, ax = plt.subplots(figsize=(10, 6))
                    if os.path.exists(img_path):
                        img = mpimg.imread(img_path)
                        ax.imshow(img)
                        ax.axis('off')
                        del img
                    else:
                        group = ncu_data[ncu_data["TCU"] == tcu]
                        target = group[group["TC"] == 4].sort_values("Timestamp")
                        actual = group[group["TC"] == 5].sort_values("Timestamp")
                        if not target.empty:
                            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="blue", lw=1)
                        if not actual.empty:
                            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="red", lw=1)
                        ax.set_title(f"Tracker {int(tcu)} - NCU {int(ncu)} - TCU {int(tcu)}")
                        ax.grid(True)
                        ax.legend(loc="upper right")
                    pdf.savefig(fig, dpi=600, bbox_inches='tight')
                    plt.close(fig)

        del df
        gc.collect()
        return f"Random PDF saved to:\n{output_pdf}"
    except Exception as e:
        return f"Error: {e}"


def worker_generate_multiday_plots(base, start_date, end_date, selected_ncus, output_dir, target_tcu=None):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')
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
            except Exception:
                pass

    if not all_dfs:
        return "No CSV data found for the selected date range."

    combined = pd.concat(all_dfs, ignore_index=True)
    date_range_str = f"{start_date}_to_{end_date}"
    saved = []

    if target_tcu is not None:
        tcu_data = combined[(combined["TCU"] == target_tcu) & (combined["TC"].isin([4, 5]))]
        if tcu_data.empty:
            return f"No data for TCU {target_tcu} in the selected range."
        ncu = int(tcu_data["NCU"].iloc[0])
        fig, ax = plt.subplots(figsize=(15, 5))
        for tc_val, lbl, color in [(4, "Target", "blue"), (5, "Actual", "red")]:
            subset = tcu_data[tcu_data["TC"] == tc_val].sort_values("Timestamp")
            if not subset.empty:
                ax.plot(subset["Timestamp"], subset["Valore"], lw=1, alpha=0.9, label=lbl, color=color)
        t_min = tcu_data["Valore"].min()
        t_max = tcu_data["Valore"].max()
        t_avg = tcu_data["Valore"].mean()
        dev = tcu_data["Valore"].std()
        ax.set_title(f"NCU {ncu} - TCU {target_tcu} - Multi-day ({start_date} to {end_date})")
        ax.set_ylabel("Angle (deg)")
        ax.legend(loc="upper right", fontsize=9)
        ax.grid(True, alpha=0.3)
        stats_text = f"Min: {t_min:.1f}\u00b0 | Max: {t_max:.1f}\u00b0 | Avg: {t_avg:.1f}\u00b0 | StdDev: {dev:.1f}\u00b0"
        ax.text(0.5, 0.02, stats_text, transform=ax.transAxes, fontsize=8,
                verticalalignment="bottom", horizontalalignment="center",
                bbox=dict(boxstyle="round,pad=0.3", facecolor="#1E293B", edgecolor="#334155", alpha=0.9))
        fig.tight_layout()
        fname = os.path.join(output_dir, f"Multiday_{date_range_str}_NCU{ncu}_TCU{target_tcu}.png")
        fig.savefig(fname, dpi=600, bbox_inches="tight")
        plt.close(fig)
        saved.append(fname)
    else:
        combined = combined[combined["TC"] == 5]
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

    del combined, all_dfs
    gc.collect()
    if saved:
        try:
            os.startfile(os.path.normpath(output_dir))
        except Exception:
            pass
        return f"Multi-day plots saved ({len(saved)} file(s)):\n{output_dir}"
    return "No plots generated."


def worker_generate_official_report(base, date_str, template_path, output_path, sample_n=0):
    try:
        from docx import Document
        from docx.shared import Cm
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        import random as rnd
    except ImportError:
        return "Error: python-docx not installed."

    def _tw(cm_val): return int(round(cm_val * 1440 / 2.54))

    def _set_para_section(para, w_cm, h_cm, mt=1.5, mb=1.5, ml=1.5, mr=1.5):
        pPr = para._element.get_or_add_pPr()
        for old in pPr.findall(qn('w:sectPr')): pPr.remove(old)
        s = OxmlElement('w:sectPr')
        pgSz = OxmlElement('w:pgSz')
        pgSz.set(qn('w:w'), str(_tw(w_cm)))
        pgSz.set(qn('w:h'), str(_tw(h_cm)))
        if w_cm > h_cm: pgSz.set(qn('w:orient'), 'landscape')
        s.append(pgSz)
        pgMar = OxmlElement('w:pgMar')
        pgMar.set(qn('w:top'), str(_tw(mt)))
        pgMar.set(qn('w:right'), str(_tw(mr)))
        pgMar.set(qn('w:bottom'), str(_tw(mb)))
        pgMar.set(qn('w:left'), str(_tw(ml)))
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
        if w_cm > h_cm: pgSz.set(qn('w:orient'), 'landscape')
        pgMar = s.find(qn('w:pgMar'))
        if pgMar is None:
            pgMar = OxmlElement('w:pgMar')
            s.append(pgMar)
        pgMar.set(qn('w:top'), str(_tw(mt)))
        pgMar.set(qn('w:right'), str(_tw(mr)))
        pgMar.set(qn('w:bottom'), str(_tw(mb)))
        pgMar.set(qn('w:left'), str(_tw(ml)))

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

    NCU_W, NCU_H = 42.0, 15.0
    NCU_IMG_W = 38.5
    TRK_W, TRK_H = 29.7, 21.0
    TRK_IMG_W = 26.0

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
            if not para.runs: return
            full = "".join(r.text for r in para.runs)
            new = full
            for old, nv in replacements.items(): new = new.replace(old, nv)
            if new != full:
                para.runs[0].text = new
                for r in para.runs[1:]: r.text = ""

        for para in doc.paragraphs: repl_para(para)
        for tbl in doc.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    for para in cell.paragraphs: repl_para(para)

        allegato_a_anchor = next((p for p in doc.paragraphs if p.text.strip() == "Riepilogo complessivo"), None)
        allegato_b_anchor = next((p for p in doc.paragraphs if p.text.strip() == "Riepilogo di ogni tracker"), None)

        y, m = date_str[:4], date_str[5:7]
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str)
        plots_dir = os.path.join(overview_dir, "each_tracker_plots")

        if allegato_a_anchor:
            _set_para_section(allegato_a_anchor, 21.0, 29.7, mt=2.0, mb=2.0, ml=2.5, mr=2.0)
            last = allegato_a_anchor
            ncu_added = 0
            for sfx in ["ALL", "NCU1", "NCU2", "NCU3"]:
                img = os.path.join(overview_dir, f"NCU_TCU_{date_str}_{sfx}.png")
                if os.path.exists(img):
                    last = _insert_image(last, img, NCU_IMG_W)
                    ncu_added += 1
            if ncu_added:
                _set_para_section(last, NCU_W, NCU_H, mt=1.0, mb=1.75, ml=1.0, mr=1.75)

        if allegato_b_anchor:
            def _sort_key(path):
                n = re.search(r"TX_(\d+)_TCU_(\d+)", os.path.basename(path))
                return (int(n.group(1)), int(n.group(2))) if n else (999, 999)

            all_files = sorted(glob.glob(os.path.join(plots_dir, "TX_*.png")), key=_sort_key)
            if sample_n > 0:
                by_ncu = {}
                for f in all_files:
                    n = re.search(r"TX_(\d+)_TCU_", os.path.basename(f))
                    if n: by_ncu.setdefault(int(n.group(1)), []).append(f)
                img_files = []
                for ncu_id in sorted(by_ncu):
                    pool = by_ncu[ncu_id]
                    img_files.extend(sorted(rnd.sample(pool, min(sample_n, len(pool))), key=_sort_key))
            else:
                img_files = all_files

            last = allegato_b_anchor
            for img_path in img_files:
                last = _insert_image(last, img_path, TRK_IMG_W)

        _set_body_section(TRK_W, TRK_H, mt=1.5, mb=1.5, ml=1.5, mr=1.5)
        doc.save(output_path)
        label = "Sample" if sample_n else "Full"
        return f"{label} official report saved to:\n{output_path}"
    except Exception as e:
        return f"Error generating report: {e}"


def check_missing_hours(base, date_str):
    y, m = date_str[:4], date_str[5:7]
    warnings = []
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
            missing = sorted(set(range(24)) - hours_found)
            if missing:
                warnings.append(f"SOURCE FILES: Missing hours {missing}")
        else:
            warnings.append("SOURCE FILES: No CSV/TXT found.")
    else:
        warnings.append(f"SOURCE FILES: Folder not found: {src_dir}")
    return warnings


# ==============================================================================
# CALENDAR POPUP & HELPERS
# ==============================================================================

class CalendarPopup(tk.Frame):
    def __init__(self, parent, initial_year, initial_month, initial_day, callback):
        super().__init__(parent, bg="#1E293B", bd=1, relief="solid", highlightthickness=1, highlightbackground="#334155")
        self.callback = callback

        if HAS_TKCALENDAR:
            cal = TkCalendar(
                self, selectmode="day",
                year=initial_year, month=initial_month, day=initial_day,
                background="#2563EB", foreground="#ffffff",
                selectbackground="#10B981", selectforeground="#ffffff",
                headersbackground="#0F172A", headersforeground="#94A3B8",
                normalbackground="#1E293B", normalforeground="#F8FAFC",
                weekendbackground="#182234", weekendforeground="#38BDF8",
                othermonthbackground="#0B0F17", othermonthforeground="#475569",
                disabledforeground="#475569", bordercolor="#334155",
                font=("Segoe UI", 9), showweeknumbers=False, cursor="hand2"
            )
            cal.pack(padx=8, pady=8)
            btn_frame = tk.Frame(self, bg="#1E293B")
            btn_frame.pack(fill="x", padx=8, pady=(0, 8))
            tk.Button(btn_frame, text="Cancel", bg="#334155", fg="#94A3B8", relief="flat",
                      font=("Segoe UI", 8), padx=10, pady=3, cursor="hand2", command=self.destroy).pack(side="right", padx=(4, 0))
            tk.Button(btn_frame, text="Select", bg="#2563EB", fg="white", relief="flat",
                      font=("Segoe UI", 8, "bold"), padx=10, pady=3, cursor="hand2", command=lambda: self._select(cal)).pack(side="right")
        else:
            tk.Label(self, text="tkcalendar not installed.\npip install tkcalendar", bg="#1E293B", fg="#F8FAFC", font=("Segoe UI", 8)).pack(padx=14, pady=14)
            tk.Button(self, text="Close", command=self.destroy, bg="#334155", fg="white", relief="flat").pack(pady=4)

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
        self.destroy()


class MultiDayPlotDialog(tk.Toplevel):
    CLR_BG      = "#0B0F17"
    CLR_CARD    = "#161F30"
    CLR_BORDER  = "#26354A"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_DK = "#1D4ED8"
    CLR_TEXT    = "#F8FAFC"
    CLR_TEXT_SEC = "#CBD5E1"
    CLR_SLATE_700 = "#334155"

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Multi-day Tracker Analysis")
        w, h = 520, 420
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg=self.CLR_BG)
        self.app = app

        hdr = tk.Frame(self, bg=self.CLR_CARD, bd=0,
                         highlightbackground=self.CLR_BORDER, highlightthickness=1)
        hdr.pack(fill="x", padx=16, pady=(14, 6))
        hdr_inner = tk.Frame(hdr, bg=self.CLR_CARD)
        hdr_inner.pack(fill="x", padx=16, pady=14)
        tk.Label(hdr_inner, text="\U0001F4CA  Multi-Day Tracker Analysis",
                  bg=self.CLR_CARD, fg=self.CLR_TEXT,
                  font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(hdr_inner, text="Generate trend overviews across multiple dates",
                  bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC,
                  font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        card = tk.Frame(self, bg=self.CLR_CARD, bd=0,
                          highlightbackground=self.CLR_BORDER, highlightthickness=1)
        card.pack(fill="x", padx=16, pady=(6, 10))
        card_inner = tk.Frame(card, bg=self.CLR_CARD)
        card_inner.pack(fill="x", padx=16, pady=16)

        # Start Date
        tk.Label(card_inner, text="Start Date", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).grid(row=0, column=0, sticky="w")
        sd_row = tk.Frame(card_inner, bg=self.CLR_CARD)
        sd_row.grid(row=1, column=0, sticky="ew", pady=(2, 8))
        self.md_start = tk.StringVar(value=app.date_val.get())
        self._mk_entry(sd_row, self.md_start, width=16)
        self._mk_btn(sd_row, "\U0001F4C5", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                       command=self._pick_start, padx=7, pady=3,
                       font_args=("Segoe UI", 9)).pack(side="left", padx=(6, 0))

        # End Date
        tk.Label(card_inner, text="End Date", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).grid(row=2, column=0, sticky="w")
        ed_row = tk.Frame(card_inner, bg=self.CLR_CARD)
        ed_row.grid(row=3, column=0, sticky="ew", pady=(2, 8))
        self.md_end = tk.StringVar(value=app.date_val.get())
        self._mk_entry(ed_row, self.md_end, width=16)
        self._mk_btn(ed_row, "\U0001F4C5", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                       command=self._pick_end, padx=7, pady=3,
                       font_args=("Segoe UI", 9)).pack(side="left", padx=(6, 0))

        # Scope Mode Selector
        tk.Label(card_inner, text="Scope Mode", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).grid(row=4, column=0, sticky="w", pady=(4, 4))
        mode_row = tk.Frame(card_inner, bg=self.CLR_CARD)
        mode_row.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        self._mode_var = tk.StringVar(value="ncu")
        self._mk_btn(mode_row, "NCU Aggregate", self.CLR_PRIMARY, "white",
                        command=lambda: self._set_mode("ncu"), padx=10, pady=4,
                        font_args=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 4))
        self._mk_btn(mode_row, "Single TCU", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                        command=lambda: self._set_mode("tcu"), padx=10, pady=4,
                        font_args=("Segoe UI", 8, "bold")).pack(side="left")

        # TCU Dropdown (hidden in NCU mode)
        self.tcu_row = tk.Frame(card_inner, bg=self.CLR_CARD)
        self.tcu_row.grid(row=6, column=0, sticky="ew", pady=(0, 12))
        tk.Label(self.tcu_row, text="TCU Tracker", bg=self.CLR_CARD,
                   fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.tcu_combo = ttk.Combobox(self.tcu_row, state="readonly", font=("Segoe UI", 9))
        self.tcu_combo.pack(fill="x", pady=(2, 0))
        self.tcu_combo.bind("<<ComboboxSelected>>", self._on_tcu_select)
        self.tcu_combo.bind("<KeyRelease>", self._on_tcu_filter)
        self.tcu_combo.bind("<FocusIn>", self._on_tcu_focus)
        self._tcu_all = [f"TCU {i}" for i in range(1, 371)]
        self._tcu_filtered = list(self._tcu_all)
        self.tcu_combo.configure(values=self._tcu_filtered)
        self.tcu_combo.set("")
        self.tcu_combo.configure(state="disabled")

        # NCU Scope Selector
        tk.Label(card_inner, text="NCU Scope", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).grid(row=7, column=0, sticky="w", pady=(4, 4))
        ncu_row = tk.Frame(card_inner, bg=self.CLR_BG, bd=1,
                              highlightbackground=self.CLR_BORDER, highlightthickness=1)
        ncu_row.grid(row=8, column=0, sticky="ew", pady=(0, 12))
        self._ncu_vars = {1: tk.BooleanVar(value=True),
                          2: tk.BooleanVar(value=False),
                          3: tk.BooleanVar(value=False)}
        self._ncu_btns = {}
        for i, (lbl, key) in enumerate([("NCU 1", 1), ("NCU 2", 2), ("NCU 3", 3)]):
            f = tk.Frame(ncu_row, bg=self.CLR_BG)
            f.pack(side="left", fill="x", expand=True)
            btn = tk.Button(f, text=lbl, bg=self.CLR_BG, fg=self.CLR_TEXT_SEC,
                               relief="flat", bd=0, padx=10, pady=5,
                               font=("Segoe UI", 9, "bold"), cursor="hand2",
                               activebackground=self.CLR_SLATE_700,
                               activeforeground=self.CLR_TEXT,
                               highlightthickness=0, overrelief="flat")
            btn.pack(fill="x", padx=(1, 0) if i > 0 else (0, 0))
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=self.CLR_SLATE_700))
            btn.bind("<Leave>", lambda e, b=btn, k=key: self._ncu_leave(b, k))
            btn.bind("<Button-1>", lambda e, k=key: self._toggle_ncu(k))
            self._ncu_btns[key] = btn
        self._ncu_refresh()

        # Status
        self.status_lbl = tk.Label(card_inner, text="", bg=self.CLR_CARD,
                                     fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8))
        self.status_lbl.grid(row=9, column=0, sticky="w", pady=(0, 10))

        # Action buttons
        btn_bar = tk.Frame(card_inner, bg=self.CLR_CARD)
        btn_bar.grid(row=10, column=0, sticky="ew")
        self._mk_btn(btn_bar, "Generate Multi-day Plots", self.CLR_PRIMARY, "white",
                        command=self._run, padx=16, pady=6,
                        font_args=("Segoe UI", 9, "bold")).pack(side="left")
        self._mk_btn(btn_bar, "Cancel", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                        command=self.destroy, padx=16, pady=6,
                        font_args=("Segoe UI", 9, "bold")).pack(side="right")

        self.grab_set()
        self.focus_set()

    def _mk_entry(self, parent, textvar, width=16):
        e = tk.Entry(parent, textvariable=textvar, width=width,
                       bg="#0B0F17", fg=self.CLR_TEXT, insertbackground="white",
                       relief="flat", highlightbackground=self.CLR_BORDER,
                       highlightthickness=1, font=("Segoe UI", 9))
        e.pack(side="left", ipady=4)
        return e

    def _mk_btn(self, parent, text, bg, fg, command=None, padx=12, pady=5, font_args=None):
        b = tk.Button(parent, text=text, bg=bg, fg=fg, relief="flat", bd=0,
                        padx=padx, pady=pady, cursor="hand2",
                        highlightthickness=0, overrelief="flat",
                        font=font_args or ("Segoe UI", 9, "bold"), command=command)
        bg_o, fg_o = bg, fg
        def on_enter(e): b.configure(bg=self._lighten(bg_o))
        def on_leave(e): b.configure(bg=bg_o, fg=fg_o)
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

    def _ncu_leave(self, btn, key):
        var = self._ncu_vars.get(key)
        if var and var.get():
            btn.configure(bg=self.CLR_PRIMARY, fg="white")
        else:
            btn.configure(bg=self.CLR_BG, fg=self.CLR_TEXT_SEC)

    def _ncu_refresh(self):
        for k, btn in self._ncu_btns.items():
            var = self._ncu_vars.get(k)
            if var and var.get():
                btn.configure(bg=self.CLR_PRIMARY, fg="white")
            else:
                btn.configure(bg=self.CLR_BG, fg=self.CLR_TEXT_SEC)

    def _toggle_ncu(self, key):
        for k in self._ncu_vars:
            self._ncu_vars[k].set(k == key)
        self._ncu_refresh()

    def _set_mode(self, mode):
        self._mode_var.set(mode)
        if mode == "tcu":
            self.tcu_row.grid()
            self.tcu_combo.configure(state="readonly")
            self.tcu_combo.focus_set()
        else:
            self.tcu_row.grid_remove()
            self.tcu_combo.configure(state="disabled")
            self.status_lbl.configure(text="")

    def _on_tcu_select(self, event=None):
        val = self.tcu_combo.get()
        if val:
            try:
                tcu_num = int(val.replace("TCU ", ""))
                self.status_lbl.configure(text=f"Selected: TCU {tcu_num} (NCU {(tcu_num - 1) // 123 + 1})",
                                              fg=self.CLR_PRIMARY)
            except ValueError:
                pass

    def _on_tcu_filter(self, event=None):
        txt = self.tcu_combo.get().strip().lower()
        if not txt:
            self._tcu_filtered = list(self._tcu_all)
        else:
            self._tcu_filtered = [t for t in self._tcu_all if txt in t.lower()]
        self.tcu_combo.configure(values=self._tcu_filtered)
        self.tcu_combo.event_generate("<Down>")

    def _on_tcu_focus(self, event=None):
        txt = self.tcu_combo.get().strip().lower()
        if txt:
            self._on_tcu_filter()
        else:
            self._tcu_filtered = list(self._tcu_all)
            self.tcu_combo.configure(values=self._tcu_filtered)

    def _pick_start(self):
        self._pick_date(self.md_start)

    def _pick_end(self):
        self._pick_date(self.md_end)

    def _pick_date(self, var):
        try:
            y, m, d = int(self.app.var_year.get()), int(self.app.var_month.get()), int(self.app.var_day.get())
        except Exception:
            y, m, d = datetime.now().year, datetime.now().month, datetime.now().day
        cal = CalendarPopup(self, y, m, d, lambda dt: var.set(f"{dt.year}-{dt.month:02d}-{dt.day:02d}"))
        cal.lift()
        cal.focus_set()

    def _run(self):
        mode = self._mode_var.get()
        start = self.md_start.get().strip()
        end = self.md_end.get().strip()
        if not start or not end:
            self.status_lbl.configure(text="Select start and end dates.", fg="#EF4444")
            return
        try:
            sd = datetime.strptime(start, "%Y-%m-%d")
            ed = datetime.strptime(end, "%Y-%m-%d")
        except ValueError:
            self.status_lbl.configure(text="Invalid date format. Use YYYY-MM-DD.", fg="#EF4444")
            return
        if sd > ed:
            self.status_lbl.configure(text="Invalid Date Range: Start must precede End.", fg="#EF4444")
            self._ui_warning("Invalid Date Range", "Start date must precede End date.")
            return
        base = self.app.folder_path.get()
        out_dir = os.path.join(base, "04_Tracker_plots_angles", "multiday", f"{start}_to_{end}")
        if mode == "ncu":
            ncus = [k for k, btn in self._ncu_btns.items()
                    if btn.cget("bg") == self.CLR_PRIMARY]
            if not ncus:
                self.status_lbl.configure(text="Select at least one NCU.", fg="#EF4444")
                return
            self.status_lbl.configure(text="Extracting and concatenating daily records...", fg=self.CLR_PRIMARY)
            self.update_idletasks()
            threading.Thread(
                target=self._exec, args=(base, start, end, ncus, out_dir, None),
                daemon=True
            ).start()
        else:
            tcu_val = self.tcu_combo.get().strip()
            if not tcu_val:
                self.status_lbl.configure(text="Select a TCU tracker.", fg="#EF4444")
                return
            try:
                tcu_num = int(tcu_val.replace("TCU ", ""))
            except ValueError:
                self.status_lbl.configure(text="Invalid TCU selection.", fg="#EF4444")
                return
            self.status_lbl.configure(text=f"Generating TCU {tcu_num} multi-day analysis...", fg=self.CLR_PRIMARY)
            self.update_idletasks()
            threading.Thread(
                target=self._exec, args=(base, start, end, [], out_dir, tcu_num),
                daemon=True
            ).start()

    def _exec(self, base, start, end, ncus, out_dir, target_tcu):
        try:
            msg = worker_generate_multiday_plots(base, start, end, ncus, out_dir, target_tcu=target_tcu)
            self.after(0, lambda: self._done(msg))
        except Exception as e:
            self.after(0, lambda: self._done(f"Error: {e}"))

    def _done(self, msg):
        self.status_lbl.configure(text=msg, fg="#10B981")
        self.after(0, lambda: messagebox.showinfo("Multi-day Plots", msg, parent=self))


class AdvancedSettingsDialog(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Advanced Settings")
        w, h = 500, 380
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.resizable(False, False)
        self.transient(parent)
        self.configure(bg="#0B0F17")
        self.app = app

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=12, pady=12)

        tab_hc = ttk.Frame(nb)
        nb.add(tab_hc, text="Health Check")
        ttk.Label(tab_hc, text="Min angle threshold (deg):").grid(row=0, column=0, sticky="w", padx=12, pady=8)
        self.angle_th = tk.StringVar(value=str(app.angle_threshold))
        ttk.Entry(tab_hc, textvariable=self.angle_th, width=8).grid(row=0, column=1, padx=6)
        ttk.Label(tab_hc, text="Deviation threshold (deg):").grid(row=1, column=0, sticky="w", padx=12, pady=8)
        self.dev_th = tk.StringVar(value=str(app.dev_threshold))
        ttk.Entry(tab_hc, textvariable=self.dev_th, width=8).grid(row=1, column=1, padx=6)

        tab_hr = ttk.Frame(nb)
        nb.add(tab_hr, text="Hour Check")
        tk.Button(tab_hr, text="Run Missing Hour Check", bg="#334155", fg="white", relief="flat",
                  command=self._run_hour_check, padx=12, pady=5).pack(pady=10)
        self.hr_result = tk.Text(tab_hr, height=7, bg="#1E293B", fg="#F8FAFC", state="disabled", wrap="word", relief="flat")
        self.hr_result.pack(fill="both", expand=True, padx=10, pady=5)

        btn_bar = tk.Frame(self, bg="#0B0F17")
        btn_bar.pack(fill="x", padx=12, pady=(0, 10))
        tk.Button(btn_bar, text="Save & Close", bg="#2563EB", fg="white", relief="flat", padx=12, pady=5, command=self._apply).pack(side="right", padx=4)
        tk.Button(btn_bar, text="Cancel", bg="#334155", fg="#94A3B8", relief="flat", padx=12, pady=5, command=self.destroy).pack(side="right")
        self.grab_set()

    def _apply(self):
        try:
            self.app.angle_threshold = float(self.angle_th.get())
            self.app.dev_threshold = float(self.dev_th.get())
        except ValueError:
            messagebox.showerror("Invalid Input", "Thresholds must be numeric.", parent=self)
            return
        self.destroy()

    def _run_hour_check(self):
        warns = check_missing_hours(self.app.folder_path.get(), self.app.date_val.get())
        self.hr_result.config(state="normal")
        self.hr_result.delete("1.0", "end")
        self.hr_result.insert("end", "\n".join(warns) if warns else "No issues found - all hours present.")
        self.hr_result.config(state="disabled")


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


def validate_merged_file(csv_path, expected_date):
    if not os.path.isfile(csv_path):
        return False, "MERGE FILE NOT FOUND", "File unita merged non trovato"
    fname = os.path.basename(csv_path)
    m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
    file_date = m.group(1) if m else ""
    try:
        with open(csv_path, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline().strip()
            second = f.readline().strip()
        sep = ";" if ";" in first else ","
        parts = [p.strip() for p in first.split(sep)]
        if len(parts) < 6:
            return False, f"INVALID FORMAT: {fname}", "Formato non valido"
        
        ts_idx = -1
        for idx, col in enumerate(parts):
            if col.lower() == "timestamp":
                ts_idx = idx
                break
        
        if ts_idx != -1 and second:
            data_parts = [p.strip() for p in second.split(sep)]
            if len(data_parts) > ts_idx:
                timestamp = data_parts[ts_idx]
            else:
                timestamp = ""
        else:
            timestamp = parts[-1]
            
        data_date = ""
        if timestamp:
            m_date = re.search(r"(\d{4}-\d{2}-\d{2})", timestamp)
            if m_date:
                data_date = m_date.group(1)
            else:
                m_it = re.search(r"(\d{2})/(\d{2})/(\d{4})", timestamp)
                if m_it:
                    data_date = f"{m_it.group(3)}-{m_it.group(2)}-{m_it.group(1)}"

        target_date = expected_date or file_date
        if target_date and data_date and target_date != data_date:
            return False, f"DATE MISMATCH: {target_date} vs {data_date}", "Data non corrispondente"
        return True, "VALID", "VALIDO"
    except Exception as e:
        return False, f"READ ERROR: {e}", "Errore lettura"

# ==============================================================================
# MAIN APPLICATION CLASS
# ==============================================================================

class TrackerSuiteApp:
    CLR_BG         = "#0B0F17"
    CLR_CARD       = "#161F30"
    CLR_CARD_DONE  = "#334155"
    CLR_TEXT       = "#F8FAFC"
    CLR_TEXT_SEC   = "#94A3B8"
    CLR_BORDER     = "#26354A"
    CLR_PRIMARY    = "#2563EB"
    CLR_PRIMARY_HV = "#3B82F6"
    CLR_ACCENT     = "#0284C7"

    def __init__(self, root):
        self.root = root
        self.root.title("GET - SCADA Tracker Suite v2.13")
        win_w, win_h = 980, 890
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - win_w) // 2)
        y = max(0, (sh - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{x}+{y}")
        self.root.minsize(860, 720)
        self.root.configure(bg=self.CLR_BG)

        self.logo_path = os.path.join(getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__))), "logo.png")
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

        self._configure_styles()
        self._build_ui()
        sys.stdout = TextRedirector(self.log_text)
        print("=== GET - SCADA Tracker Suite v2.13 ===")
        print(f"Cores: {self.cpu_cores} | Active Date: {self.date_val.get()}")

        self.var_year.trace_add("write", self.update_date_str)
        self.var_month.trace_add("write", self.update_date_str)
        self.var_day.trace_add("write", self.update_date_str)
        self.folder_path.trace_add("write", lambda *a: self.root.after(300, self._on_date_or_root_changed))
        self.date_val.trace_add("write", lambda *a: self.root.after(200, self._on_date_or_root_changed))

        self.tabs.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.root.after(400, self.check_status)

    def _configure_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", font=("Segoe UI", 9), background=self.CLR_BG)
        style.configure("TFrame", background=self.CLR_BG)
        style.configure("TLabel", background=self.CLR_BG, foreground=self.CLR_TEXT_SEC)

        style.configure("TNotebook", background=self.CLR_BG, borderwidth=0, tabmargins=[0, 0, 0, 0])
        style.configure("TNotebook.Tab",
                        background=self.CLR_CARD,
                        foreground=self.CLR_TEXT_SEC,
                        font=("Segoe UI", 9, "bold"),
                        padding=[24, 8],
                        borderwidth=0)
        style.map("TNotebook.Tab",
                  background=[("selected", self.CLR_PRIMARY), ("active", "#1E2D45")],
                  foreground=[("selected", "white"), ("active", "white")])

        style.configure("Horizontal.TProgressbar", troughcolor="#0B0F17", background=self.CLR_PRIMARY, thickness=4, borderwidth=0)

        style.configure("Dashboard.Treeview",
                        rowheight=26, font=("Segoe UI", 9),
                        background=self.CLR_CARD, fieldbackground=self.CLR_CARD,
                        foreground=self.CLR_TEXT, borderwidth=0)
        style.configure("Dashboard.Treeview.Heading",
                        font=("Segoe UI", 9, "bold"),
                        background="#0F172A", foreground="#CBD5E1",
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

    def _mk_btn(self, parent, text, bg, fg, command=None, font_args=None, padx=12, pady=6, state="normal"):
        b = tk.Button(parent, text=text, bg=bg, fg=fg, relief="flat", bd=0,
                      padx=padx, pady=pady, cursor="hand2" if state != "disabled" else "arrow",
                      font=font_args or ("Segoe UI", 9), command=command, state=state,
                      activebackground=self.CLR_PRIMARY_HV, activeforeground="white")
        return b

    def _build_ui(self):
        # Header
        header = tk.Frame(self.root, bg="#0E1626", height=60, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        header.pack(fill="x", padx=12, pady=(10, 6))
        header.pack_propagate(False)

        h_left = tk.Frame(header, bg="#0E1626")
        h_left.pack(side="left", padx=14, pady=8)
        tk.Label(h_left, text="SCADA Tracker Suite", bg="#0E1626", fg=self.CLR_TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(h_left, text="GET Engineering  \u2022  Solar Tracker Analysis Pipeline", bg="#0E1626", fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8)).pack(anchor="w")

        v_frame = tk.Frame(header, bg=self.CLR_CARD, padx=8, pady=3, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        v_frame.pack(side="right", padx=14)
        tk.Label(v_frame, text="v2.13", bg=self.CLR_CARD, fg=self.CLR_ACCENT, font=("Segoe UI", 9, "bold")).pack()

        # Configuration Panel
        cfg_card = tk.Frame(self.root, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        cfg_card.pack(fill="x", padx=12, pady=4)

        row1 = tk.Frame(cfg_card, bg=self.CLR_CARD)
        row1.pack(fill="x", padx=14, pady=(10, 4))
        tk.Label(row1, text="Root Folder:", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), width=11, anchor="w").pack(side="left")
        e_root = tk.Entry(row1, textvariable=self.folder_path, bg="#0B0F17", fg=self.CLR_TEXT, insertbackground="white",
                          relief="flat", highlightbackground=self.CLR_BORDER, highlightthickness=1, font=("Segoe UI", 9))
        e_root.pack(side="left", fill="x", expand=True, padx=(4, 8), ipady=4)
        self._mk_btn(row1, "\U0001F4C1 Browse", self.CLR_PRIMARY, "white", command=self.browse, padx=12, pady=4).pack(side="left")

        row2 = tk.Frame(cfg_card, bg=self.CLR_CARD)
        row2.pack(fill="x", padx=14, pady=(4, 10))
        tk.Label(row2, text="Analysis Date:", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), width=11, anchor="w").pack(side="left")

        d_frame = tk.Frame(row2, bg=self.CLR_CARD)
        d_frame.pack(side="left", padx=(4, 8))
        tk.Entry(d_frame, textvariable=self.var_year, width=5, bg="#0B0F17", fg=self.CLR_TEXT, relief="flat",
                 highlightbackground=self.CLR_BORDER, highlightthickness=1, font=("Segoe UI", 9), justify="center").pack(side="left", ipady=3)
        tk.Label(d_frame, text="-", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC).pack(side="left", padx=2)
        tk.Entry(d_frame, textvariable=self.var_month, width=3, bg="#0B0F17", fg=self.CLR_TEXT, relief="flat",
                 highlightbackground=self.CLR_BORDER, highlightthickness=1, font=("Segoe UI", 9), justify="center").pack(side="left", ipady=3)
        tk.Label(d_frame, text="-", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC).pack(side="left", padx=2)
        tk.Entry(d_frame, textvariable=self.var_day, width=3, bg="#0B0F17", fg=self.CLR_TEXT, relief="flat",
                 highlightbackground=self.CLR_BORDER, highlightthickness=1, font=("Segoe UI", 9), justify="center").pack(side="left", ipady=3)

        self._mk_btn(row2, "\U0001F4C5 Calendar", "#334155", self.CLR_TEXT, command=self.open_calendar, padx=10, pady=4).pack(side="left", padx=(0, 8))
        self._mk_btn(row2, "\u21BB Refresh", "#1E293B", self.CLR_TEXT_SEC, command=self.check_status, padx=10, pady=4).pack(side="left")
        self._mk_btn(row2, "\U0001F4CA Multi-day Plots", self.CLR_PRIMARY_DK, "white", command=self.open_multiday, padx=10, pady=4).pack(side="right", padx=(0, 4))
        self._mk_btn(row2, "\u2699 Advanced Settings", "#1E293B", self.CLR_TEXT_SEC, command=self.open_advanced, padx=10, pady=4).pack(side="right")

        # Tabs
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(6, 10))

        self.tab_pipe = tk.Frame(self.tabs, bg=self.CLR_BG)
        self.tab_dash = tk.Frame(self.tabs, bg=self.CLR_BG)
        self.tabs.add(self.tab_pipe, text="Pipeline View")
        self.tabs.add(self.tab_dash, text="Health Dashboard")

        self._build_pipeline_tab()
        self._build_dashboard_tab()

    def _build_pipeline_tab(self):
        cta_card = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_PRIMARY, highlightthickness=1)
        cta_card.pack(fill="x", pady=(8, 4))

        cta_in = tk.Frame(cta_card, bg=self.CLR_CARD)
        cta_in.pack(fill="x", padx=16, pady=12)

        left_txt = tk.Frame(cta_in, bg=self.CLR_CARD)
        left_txt.pack(side="left")
        tk.Label(left_txt, text="\u26A1  QUICK RUN ALL", font=("Segoe UI", 12, "bold"), fg=self.CLR_TEXT, bg=self.CLR_CARD).pack(anchor="w")
        tk.Label(left_txt, text="Executes full chain: Extract \u2192 Merge \u2192 Overview \u2192 Individual Plots",
                 font=("Segoe UI", 8), fg=self.CLR_TEXT_SEC, bg=self.CLR_CARD).pack(anchor="w")

        self.btn_quick = self._mk_btn(cta_in, "Run Complete Pipeline \u2192", self.CLR_PRIMARY, "white",
                                      command=self.run_quick_all, font_args=("Segoe UI", 10, "bold"), padx=18, pady=8)
        self.btn_quick.pack(side="right")

        self.progress_bar = ttk.Progressbar(self.tab_pipe, mode="determinate", style="Horizontal.TProgressbar")

        # Collapsible Advanced Controls
        self._adv_expanded = False
        self.adv_frame = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        self.adv_frame.pack(fill="x", pady=4)

        header_btn = tk.Frame(self.adv_frame, bg=self.CLR_CARD, cursor="hand2")
        header_btn.pack(fill="x", padx=14, pady=8)
        self.adv_arrow = tk.Label(header_btn, text="\u25B6", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8))
        self.adv_arrow.pack(side="left", padx=(0, 6))
        tk.Label(header_btn, text="Advanced Pipeline & Manual Step Controls", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold")).pack(side="left")
        header_btn.bind("<Button-1>", lambda e: self._toggle_advanced())
        self.adv_arrow.bind("<Button-1>", lambda e: self._toggle_advanced())

        self.adv_content = tk.Frame(self.adv_frame, bg=self.CLR_CARD)

        # Pipeline steps
        tk.Label(self.adv_content, text="Manual Pipeline Steps", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(4, 2))
        step_row = tk.Frame(self.adv_content, bg=self.CLR_CARD)
        step_row.pack(fill="x", padx=14, pady=2)
        self.btn1 = self._mk_btn(step_row, "1. Extract", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step1)
        self.btn2 = self._mk_btn(step_row, "2. Merge", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step2)
        self.btn3 = self._mk_btn(step_row, "3. Overview", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step3)
        self.btn4 = self._mk_btn(step_row, "4. Plots", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step4)
        self.btn5 = self._mk_btn(step_row, "5. Health", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step5)
        for i, b in enumerate([self.btn1, self.btn2, self.btn3, self.btn4, self.btn5]):
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 4, 0))

        # NCU Scope
        tk.Label(self.adv_content, text="NCU View Filter", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        ncu_row = tk.Frame(self.adv_content, bg="#0E1626", bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        ncu_row.pack(fill="x", padx=14, pady=2)
        self._ncu_btns = {}
        for (txt, key) in [("All NCUs", "ALL"), ("NCU 1", "NCU1"), ("NCU 2", "NCU2"), ("NCU 3", "NCU3")]:
            btn = tk.Button(ncu_row, text=txt, bg=self.CLR_PRIMARY if key == "ALL" else "#0E1626",
                            fg="white" if key == "ALL" else self.CLR_TEXT_SEC, relief="flat", bd=0, padx=12, pady=4,
                            font=("Segoe UI", 8, "bold"), cursor="hand2", command=lambda k=key: self._set_ncu_scope(k))
            btn.pack(side="left", fill="x", expand=True)
            self._ncu_btns[key] = btn

        # Reports & Exports
        tk.Label(self.adv_content, text="Report Generation & Exports", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        exp_row = tk.Frame(self.adv_content, bg=self.CLR_CARD)
        exp_row.pack(fill="x", padx=14, pady=(2, 12))
        self.btn6 = self._mk_btn(exp_row, "Full PDF", "#1E293B", self.CLR_TEXT_SEC, command=self.run_pdf_full)
        self.btn7 = self._mk_btn(exp_row, "Sample PDF", "#1E293B", self.CLR_TEXT_SEC, command=self.run_pdf_random)
        self.btn8 = self._mk_btn(exp_row, "Full DOCX", "#1E293B", self.CLR_TEXT_SEC, command=self.run_official_report)
        self.btn8b = self._mk_btn(exp_row, "Sample DOCX", "#1E293B", self.CLR_TEXT_SEC, command=self.run_official_report_sample)
        for i, b in enumerate([self.btn6, self.btn7, self.btn8, self.btn8b]):
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 4, 0))

        # Terminal
        log_card = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        log_card.pack(fill="both", expand=True, pady=(4, 0))

        log_head = tk.Frame(log_card, bg="#0E1626")
        log_head.pack(fill="x")
        tk.Label(log_head, text="\u25B8 Terminal Log", bg="#0E1626", fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(side="left", padx=12, pady=4)
        tk.Button(log_head, text="Clear", bg="#0E1626", fg=self.CLR_TEXT_SEC, relief="flat", bd=0, cursor="hand2",
                  font=("Segoe UI", 8), command=lambda: (self.log_text.config(state="normal"), self.log_text.delete("1.0", "end"), self.log_text.config(state="disabled"))).pack(side="right", padx=10)

        self.log_text = tk.Text(log_card, bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Consolas", 9),
                                state="disabled", wrap="word", bd=0, padx=10, pady=8)
        self.log_text.pack(fill="both", expand=True)

    def _build_dashboard_tab(self):
        banner = tk.Frame(self.tab_dash, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        banner.pack(fill="x", pady=(8, 4))
        self.dash_label = tk.Label(banner, text="Inspecting tracker diagnostics...",
                                   bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), padx=14, pady=8)
        self.dash_label.pack(side="left")
        self._mk_btn(banner, "\U0001F4BE Export CSV", self.CLR_PRIMARY, "white", command=self.export_health_csv, padx=10, pady=4).pack(side="right", padx=10, pady=4)

        # Contrast-Compliant Legend Badges
        leg_bar = tk.Frame(self.tab_dash, bg=self.CLR_BG)
        leg_bar.pack(fill="x", pady=4)
        badges = [
            ("STUCK", "#450A0A", "#FCA5A5"),
            ("HIGH WIND", "#451A03", "#FDBA74"),
            ("NO DATA", "#2E1065", "#D8B4FE"),
            ("COMM ERR", "#422006", "#FDE047"),
            ("JUMP", "#083344", "#67E8F9"),
            ("LOW ANGLE", "#064E3B", "#6EE7B7")
        ]
        for name, bg, fg in badges:
            f = tk.Frame(leg_bar, bg=bg, padx=8, pady=2, bd=1, highlightbackground=fg, highlightthickness=1)
            f.pack(side="left", padx=3)
            tk.Label(f, text=f"\u25CF {name}", bg=bg, fg=fg, font=("Segoe UI", 7, "bold")).pack()

        # Treeview
        f_tree = tk.Frame(self.tab_dash, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        f_tree.pack(fill="both", expand=True, pady=4)

        cols = ("NCU", "TCU", "Type", "Severity", "Details")
        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", style="Dashboard.Treeview")
        for col, w, anc in [("NCU", 55, "center"), ("TCU", 65, "center"), ("Type", 150, "w"), ("Severity", 140, "w"), ("Details", 0, "w")]:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w, anchor=anc, stretch=(col == "Details"))

        vsb = ttk.Scrollbar(f_tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscroll=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self.on_dash_double_click)

        for tag, bg, fg in [
            ("stuck", "#450A0A", "#FCA5A5"), ("wind", "#451A03", "#FDBA74"),
            ("nodata", "#2E1065", "#D8B4FE"), ("comm", "#422006", "#FDE047"),
            ("jump", "#083344", "#67E8F9"), ("low", "#064E3B", "#6EE7B7"),
        ]:
            self.tree.tag_configure(tag, background=bg, foreground=fg)
            self.tree.tag_configure(f"{tag}_multi", background=bg, foreground=fg)

    def _toggle_advanced(self):
        self._adv_expanded = not self._adv_expanded
        if self._adv_expanded:
            self.adv_content.pack(fill="x")
            self.adv_arrow.config(text="\u25BC")
        else:
            self.adv_content.pack_forget()
            self.adv_arrow.config(text="\u25B6")

    def _set_ncu_scope(self, scope_key):
        for k, btn in self._ncu_btns.items():
            if k == scope_key:
                btn.configure(bg=self.CLR_PRIMARY, fg="white")
            else:
                btn.configure(bg="#0E1626", fg=self.CLR_TEXT_SEC)

    def _on_tab_changed(self, event=None):
        if self.tabs.index("current") == 1:
            self.auto_load_health_for_selected_date()

    def _on_date_or_root_changed(self):
        self.check_status()
        if self.tabs.index("current") == 1:
            self.auto_load_health_for_selected_date()

    # --- INSTANT HEALTH DIAGNOSTICS ON SELECTION ---
    def auto_load_health_for_selected_date(self):
        base = self.folder_path.get()
        date = self.date_val.get()
        if not base or not date or len(date) < 10:
            return

        y, m = date[:4], date[5:7]
        merged_csv = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        cache_json = os.path.join(base, "04_Tracker_plots_angles", y, m, date, f"{date}_health_cache.json")

        if os.path.isfile(cache_json):
            try:
                with open(cache_json, "r") as f:
                    issues = json.load(f)
                self.show_health_results(issues)
                return
            except Exception:
                pass

        if os.path.isfile(merged_csv):
            self.dash_label.config(text=f"Analyzing health diagnostics for {date}...")
            for r in self.tree.get_children():
                self.tree.delete(r)

            def _bg_check():
                issues = worker_health_check(merged_csv, date, self.angle_threshold, self.dev_threshold)
                try:
                    os.makedirs(os.path.dirname(cache_json), exist_ok=True)
                    with open(cache_json, "w") as f:
                        json.dump(issues, f)
                except Exception:
                    pass
                self.root.after(0, lambda: self.show_health_results(issues))

            self.run_thread(_bg_check)
        else:
            for r in self.tree.get_children():
                self.tree.delete(r)
            self.dash_label.config(text=f"No merged data for {date}. Run pipeline to generate data.")

    # --- DYNAMIC COMPLETION HIGHLIGHTING ---
    def check_status(self):
        base, date = self.folder_path.get(), self.date_val.get()
        if not base or not date or len(date) < 10:
            return
        y, m = date[:4], date[5:7]

        raw_dir = os.path.join(base, "01_Original_files", y, m, date)
        down_dir = os.path.join(base, "02_DownSampled_Files", y, m, date)
        merged_file = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        plots_dir = os.path.join(overview_dir, "each_tracker_plots")
        pdf_full = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Report_{date}.pdf")
        pdf_sample = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Sample_{date}.pdf")
        doc_full = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker.docx")
        doc_sample = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker SAMPLE.docx")

        completion = {
            "btn1": os.path.isdir(down_dir) and bool(glob.glob(os.path.join(down_dir, "*.csv"))),
            "btn2": os.path.isfile(merged_file),
            "btn3": os.path.isdir(overview_dir) and bool(glob.glob(os.path.join(overview_dir, "*.png"))),
            "btn4": os.path.isdir(plots_dir) and bool(glob.glob(os.path.join(plots_dir, "*.png"))),
            "btn5": bool(self.health_issues),
            "btn6": os.path.isfile(pdf_full),
            "btn7": os.path.isfile(pdf_sample),
            "btn8": os.path.isfile(doc_full),
            "btn8b": os.path.isfile(doc_sample),
        }

        labels = {
            "btn1": "1. Extract", "btn2": "2. Merge", "btn3": "3. Overview",
            "btn4": "4. Plots", "btn5": "5. Health", "btn6": "Full PDF",
            "btn7": "Sample PDF", "btn8": "Full DOCX", "btn8b": "Sample DOCX"
        }

        for attr, is_done in completion.items():
            btn = getattr(self, attr, None)
            if not btn:
                continue
            base_txt = labels[attr]
            if is_done:
                btn.configure(bg=self.CLR_CARD_DONE, fg=self.CLR_TEXT, text=f"\u2713 {base_txt}")
            else:
                btn.configure(bg="#1E293B", fg=self.CLR_TEXT_SEC, text=base_txt)

        self.btn_quick.configure(state="normal" if os.path.isdir(raw_dir) else "disabled")

    def _show_progress(self, maximum):
        self.progress_bar.config(maximum=maximum, value=0)
        self.progress_bar.pack(fill="x", pady=4)

    def _update_progress(self, value):
        self.progress_bar.config(value=value)

    def _hide_progress(self):
        self.progress_bar.pack_forget()

    # --- PIPELINE METHODS ---
    def run_step1(self): self.run_thread(self.exec_step1)
    def exec_step1(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        ok, msg = self._check_network()
        if not ok:
            self._ui_warning("Network Storage Unreachable", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: ABORTED — {msg}")
            return
        in_d = os.path.join(base, "01_Original_files", y, m, date)
        out_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        ok, msg = self._check_write_perm(out_d)
        if not ok:
            self._ui_error("Write Permission Denied", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: ABORTED — {msg}")
            return
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 1: EXTRACT — STARTED")
        print(f"  Input:  {in_d}")
        print(f"  Output: {out_d}")
        print(f"{'='*60}")

        for txt in glob.glob(os.path.join(in_d, "*.txt")):
            new = os.path.splitext(txt)[0] + ".csv"
            try: os.rename(txt, new)
            except Exception: pass

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        if total == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: No files found. ABORTED.")
            return

        print(f"  Found {total} file(s) to process.")
        self.root.after(0, lambda: self._show_progress(total))
        args_list = [(f, os.path.join(out_d, os.path.basename(f))) for f in files]
        completed = 0
        failed = 0
        errors = []
        with ProcessPoolExecutor(self.cpu_cores) as ex:
            futures = {ex.submit(worker_extract, a): a[0] for a in args_list}
            for fut in as_completed(futures):
                src = futures[fut]
                try:
                    result = fut.result()
                    fname = os.path.basename(src)
                    if result.get("status") == "ok":
                        completed += 1
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] OK  {fname}")
                    else:
                        failed += 1
                        errors.append(result.get("msg", fname))
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] FAIL {fname} — {result.get('msg', 'unknown error')}")
                except Exception as e:
                    failed += 1
                    errors.append(str(e))
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] ERROR {os.path.basename(src)} — {e}")
                c = completed
                self.root.after(0, lambda v=c: self._update_progress(v))

        self.root.after(0, self._hide_progress)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"{'='*60}")
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: EXTRACT — COMPLETE ({completed}/{total} OK, {failed} FAIL) [{elapsed:.1f}s]")
        print(f"{'='*60}")
        if errors:
            self._log_err("STEP 1 Extract Errors", f"{failed} file(s) failed", "\n".join(errors[:5]))
        self.root.after(0, self.check_status)

    def run_step2(self): self.run_thread(self.exec_step2)
    def exec_step2(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        in_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        out_d = os.path.join(base, "03_Merged_files", y, m)
        ok, msg = self._check_write_perm(out_d)
        if not ok:
            self._ui_error("Write Permission Denied", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: ABORTED — {msg}")
            return
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 2: MERGE — STARTED")
        print(f"  Input:  {in_d}")
        print(f"  Output: {out_d}")
        print(f"{'='*60}")

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        if total == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: No files found. ABORTED.")
            return

        BATCH = 6
        batches = [files[i:i + BATCH] for i in range(0, total, BATCH)]
        print(f"  Found {total} file(s) in {len(batches)} batch(es).")

        chunks = []
        for i, batch in enumerate(batches):
            print(f"  [{datetime.now().strftime('%H:%M:%S')}] Processing batch {i+1}/{len(batches)} ({len(batch)} files)...")
            with ProcessPoolExecutor(self.cpu_cores) as ex:
                results = list(ex.map(worker_read_csv, batch))
            dfs = []
            for r in results:
                if isinstance(r, dict) and r.get("status") == "ok":
                    dfs.append(r["df"])
                elif isinstance(r, dict) and r.get("msg"):
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] WARN {r['msg']}")
                else:
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] WARN unexpected result")
            if not dfs:
                print(f"  [{datetime.now().strftime('%H:%M:%S')}] Batch {i+1}: no data parsed.")
                continue
            bd = pd.concat(dfs, ignore_index=True, copy=False)
            bd["Timestamp"] = pd.to_datetime(bd["Timestamp"], format="%d/%m/%Y %H:%M:%S.%f")
            mini = bd.set_index("Timestamp").groupby(["NCU", "TCU", "TC", "Parametro"]).resample("1min")["Valore"].mean().reset_index()
            chunks.append(mini)
            del bd, dfs
            gc.collect()
            print(f"  [{datetime.now().strftime('%H:%M:%S')}] Batch {i+1}/{len(batches)} done.")

        full = pd.concat(chunks, ignore_index=True, copy=False)
        final = full.groupby(["NCU", "TCU", "TC", "Parametro", "Timestamp"])["Valore"].mean().reset_index()
        out_file = os.path.join(out_d, f"{date}_1min_merged.csv")
        retries = 0
        while retries < 3:
            try:
                final.to_csv(out_file, index=False)
                break
            except PermissionError:
                if not self._ui_retry_cancel("File In Use",
                       f"File In Use: {out_file}\n\nCurrently open in another program. Please close it and click Retry."):
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: CANCELLED by user.")
                    return
                retries += 1
            except Exception as e:
                self._log_err("STEP 2 Merge Write", f"Cannot write {out_file}", str(e))
                self._ui_error("Write Error", f"Cannot write merged CSV:\n{e}")
                return
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: MERGE — COMPLETE ({out_file}) [{elapsed:.1f}s]")
        del final, chunks, full
        gc.collect()
        self.root.after(0, self.check_status)

    def run_step3(self): self.run_thread(self.exec_step3)
    def exec_step3(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(merged):
            self._ui_error("Prerequisite Missing",
                           "Step 3 requires the merged CSV from Step 2. Please run Step 2 first.")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 3: ABORTED — merged CSV not found.")
            return
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 3: OVERVIEW — STARTED")
        print(f"  Date: {date}")
        print(f"{'='*60}")
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        result = worker_overview_analysis(csv_p, out_d, date, self.angle_threshold)
        if isinstance(result, dict):
            msg = result.get("msg", "Unknown error")
            if result.get("status") == "error":
                self._log_err("STEP 3 Overview", msg, result.get("traceback"))
        else:
            msg = result
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 3: OVERVIEW — {msg} [{elapsed:.1f}s]")
        self.root.after(0, self.check_status)

    def run_step4(self): self.run_thread(self.exec_step4)
    def exec_step4(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(merged):
            self._ui_error("Prerequisite Missing",
                           "Step 4 requires the merged CSV from Step 2. Please run Step 2 first.")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: ABORTED — merged CSV not found.")
            return
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en}")
            return
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 4: INDIVIDUAL PLOTS — STARTED")
        print(f"  Input:  {csv_p}")
        print(f"  Output: {os.path.join(base, '04_Tracker_plots_angles', y, m, date, 'each_tracker_plots')}")
        print(f"{'='*60}")
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        ok, msg = self._check_write_perm(out_d)
        if not ok:
            self._ui_error("Write Permission Denied", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: ABORTED — {msg}")
            return
        os.makedirs(out_d, exist_ok=True)
        df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        groups = [(n, t, g.to_dict("list"), os.path.join(out_d, f"TX_{n}_TCU_{int(t)}.png"))
                  for (n, t), g in df.groupby(["NCU", "TCU"])]
        total = len(groups)
        if total == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: No tracker groups found.")
            return
        print(f"  Generating {total} plot(s)...")
        self.root.after(0, lambda: self._show_progress(total))
        done = [0]
        with ProcessPoolExecutor(4) as ex:
            for result in ex.map(worker_plot_file, groups):
                done[0] += 1
                d = done[0]
                self.root.after(0, lambda v=d: self._update_progress(v))
                status = "OK" if result == "OK" else f"WARN ({result})"
                print(f"  [{datetime.now().strftime('%H:%M:%S')}] {d}/{total} {status}")
        self.root.after(0, self._hide_progress)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"{'='*60}")
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: INDIVIDUAL PLOTS — COMPLETE ({done[0]}/{total}) [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)

    def run_step5(self): self.run_thread(self.exec_step5)
    def exec_step5(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(merged):
            self._ui_error("Prerequisite Missing",
                           "Step 5 requires the merged CSV from Step 2. Please run Step 2 first.")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 5: ABORTED — merged CSV not found.")
            return
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en}")
            return
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 5: HEALTH CHECK — STARTED")
        print(f"  Input: {csv_p}")
        print(f"{'='*60}")
        issues = worker_health_check(csv_p, date, self.angle_threshold, self.dev_threshold)
        self.root.after(0, lambda: self.show_health_results(issues))
        elapsed = (datetime.now() - t0).total_seconds()
        issue_counts = Counter(i["Type"] for i in issues)
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(issue_counts.items()))
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 5: HEALTH CHECK — {len(issues)} issue(s) found [{summary}] [{elapsed:.1f}s]")
        print(f"{'='*60}")

    # --- QUICK RUN ALL: INCLUDES INDIVIDUAL PLOTS ---
    def run_quick_all(self):
        def _run():
            t0 = datetime.now()
            print(f"\n{'#'*60}")
            print(f"[{t0.strftime('%H:%M:%S')}] === PIPELINE STARTED ===")
            steps = [
                ("STEP 1: EXTRACT", self.exec_step1),
                ("STEP 2: MERGE", self.exec_step2),
                ("STEP 3: OVERVIEW", self.exec_step3),
                ("STEP 4: INDIVIDUAL PLOTS", self.exec_step4),
            ]
            for name, fn in steps:
                t1 = datetime.now()
                try:
                    fn()
                    elapsed = (datetime.now() - t1).total_seconds()
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] {name} — DONE [{elapsed:.1f}s]")
                except Exception as e:
                    elapsed = (datetime.now() - t1).total_seconds()
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] {name} — FAILED: {e} [{elapsed:.1f}s]")
                    break
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] === PIPELINE FINISHED === [{(datetime.now()-t0).total_seconds():.1f}s]")
                print(f"{'#'*60}")
            self.root.after(0, self.check_status)
        self.run_thread(_run)

    def show_health_results(self, issues):
        for r in self.tree.get_children(): self.tree.delete(r)

        type_prio = {"STUCK": 0, "HIGH WIND MODE": 1, "NO DATA": 2, "LOW ANGLE": 3, "COMM ERROR": 4, "SUDDEN JUMP": 5}
        issues.sort(key=lambda x: (type_prio.get(x["Type"], 9), x["NCU"], x["TCU"]))

        counts = Counter((i["NCU"], i["TCU"]) for i in issues)
        multi = {k for k, v in counts.items() if v > 1}
        self.health_issues = {}

        type_tags = {
            "STUCK": "stuck", "HIGH WIND MODE": "wind", "NO DATA": "nodata",
            "COMM ERROR": "comm", "SUDDEN JUMP": "jump", "LOW ANGLE": "low"
        }

        comm_errors = {}
        for issue in issues:
            key = (issue["NCU"], issue["TCU"])
            self.health_issues.setdefault(key, []).append(issue)
            if issue["Type"] in ("COMM ERROR", "SUDDEN JUMP"):
                comm_errors.setdefault(key, []).append(issue)
            else:
                tag = type_tags.get(issue["Type"], "low")
                self.tree.insert("", "end", values=(issue["NCU"], issue["TCU"], issue["Type"], issue["Sev"], issue["Msg"]),
                                 tags=(tag,))

        for (ncu, tcu), errs in sorted(comm_errors.items()):
            types = sorted(set(e["Type"] for e in errs))
            msg = f"COMM: {', '.join(types)} ({len(errs)} event(s))"
            sev = max((e["Sev"] for e in errs), key=lambda s: {"Critical":0,"High":1,"Medium":2,"Low":3}.get(s,4))
            self.tree.insert("", "end", values=(ncu, tcu, "COMM ERROR", sev, msg), tags=("comm",))

        self.dash_label.config(text=f"Health Check: {len(issues)} issues found ({len(multi)} trackers with multiple).")
        self.check_status()

    def on_dash_double_click(self, event):
        item = self.tree.selection()
        if not item: return
        vals = self.tree.item(item[0], "values")
        ncu, tcu = int(vals[0]), int(vals[1])
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        img_p = os.path.normpath(os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots", f"TX_{ncu}_TCU_{tcu}.png"))
        if os.path.exists(img_p):
            try: os.startfile(img_p)
            except Exception: pass

    def run_pdf_full(self): self.run_thread(self.exec_pdf_full)
    def exec_pdf_full(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        plots_dir = os.path.join(overview_dir, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Report_{date}.pdf")
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] PDF FULL EXPORT — STARTED")
        print(f"  Output: {out_pdf}")
        print(f"{'='*60}")
        msg = worker_generate_pdf_from_images(overview_dir, plots_dir, out_pdf, date)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] PDF FULL EXPORT — {msg} [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)

    def run_pdf_random(self): self.run_thread(self.exec_pdf_random)
    def exec_pdf_random(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        img_f = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Sample_{date}.pdf")
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] PDF SAMPLE EXPORT — STARTED")
        print(f"  Output: {out_pdf}")
        print(f"{'='*60}")
        msg = worker_generate_random_pdf(csv_p, img_f, out_pdf, date)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] PDF SAMPLE EXPORT — {msg} [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)

    def run_official_report(self): self.run_thread(self.exec_official_report)
    def exec_official_report(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        template = os.path.join(base, TEMPLATE_FILENAME)
        ok, msg = self._check_template()
        if not ok:
            self._ui_error("Template Missing", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] OFFICIAL REPORT: ABORTED — {msg}")
            return
        out_docx = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker.docx")
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] OFFICIAL DOCX REPORT — STARTED")
        print(f"  Output: {out_docx}")
        print(f"{'='*60}")
        msg = worker_generate_official_report(base, date, template, out_docx, sample_n=0)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] OFFICIAL DOCX REPORT — {msg} [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)

    def run_official_report_sample(self): self.run_thread(self.exec_official_report_sample)
    def exec_official_report_sample(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        template = os.path.join(base, TEMPLATE_FILENAME)
        ok, msg = self._check_template()
        if not ok:
            self._ui_error("Template Missing", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] SAMPLE REPORT: ABORTED — {msg}")
            return
        out_docx = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker SAMPLE.docx")
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] SAMPLE DOCX REPORT — STARTED")
        print(f"  Output: {out_docx}")
        print(f"{'='*60}")
        msg = worker_generate_official_report(base, date, template, out_docx, sample_n=5)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] SAMPLE DOCX REPORT — {msg} [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)

    def export_health_csv(self):
        if not self.health_issues:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path: return
        rows = [it for sub in self.health_issues.values() for it in sub]
        pd.DataFrame(rows).to_csv(path, index=False)
        print(f"Exported to {path}")

    def open_calendar(self):
        try:
            y, m, d = int(self.var_year.get()), int(self.var_month.get()), int(self.var_day.get())
        except ValueError:
            now = datetime.now()
            y, m, d = now.year, now.month, now.day

        def on_pick(dt):
            self.var_year.set(str(dt.year))
            self.var_month.set(str(dt.month).zfill(2))
            self.var_day.set(str(dt.day).zfill(2))

        cal = CalendarPopup(self.root, y, m, d, on_pick)
        cal.place(relx=0.2, rely=0.18)

    def open_advanced(self):
        AdvancedSettingsDialog(self.root, self)

    def open_multiday(self):
        MultiDayPlotDialog(self.root, self)

    def browse(self):
        d = filedialog.askdirectory()
        if d: self.folder_path.set(d)

    def run_thread(self, target):
        threading.Thread(target=target, daemon=True).start()

    # --- CENTRALIZED ERROR HANDLING ---
    def _log_err(self, title, msg, exc=None):
        ts = datetime.now().strftime('%H:%M:%S')
        trace = f"\nTraceback: {exc}" if exc else ""
        print(f"[{ts}] [ERROR] {title}: {msg}{trace}")

    def _ui_error(self, title, msg):
        self.root.after(0, lambda: messagebox.showerror(title, msg))

    def _ui_warning(self, title, msg):
        self.root.after(0, lambda: messagebox.showwarning(title, msg))

    def _ui_info(self, title, msg):
        self.root.after(0, lambda: messagebox.showinfo(title, msg))

    def _ui_retry_cancel(self, title, msg):
        """Show retry/cancel dialog; returns True for Retry, False for Cancel."""
        result = [False]
        def _dialog():
            resp = messagebox.askretrycancel(title, msg, parent=self.root)
            result[0] = bool(resp)
        self.root.after(0, _dialog)
        self.root.wait_window()
        return result[0]

    def _check_network(self):
        base = self.folder_path.get()
        if not base:
            return False, "Root folder not set."
        if not os.path.isdir(base):
            return False, "Network Storage Unreachable — Check VPN or network drive connection."
        return True, ""

    def _check_template(self):
        base = self.folder_path.get()
        if not base:
            return False, "Root folder not set."
        y, m = self.date_val.get()[:4], self.date_val.get()[5:7]
        template_path = os.path.join(base, TEMPLATE_FILENAME)
        if not os.path.isfile(template_path):
            return False, f"Template Missing:\n{template_path}\n\nPlace the template file in the root folder."
        return True, ""

    def _check_write_perm(self, path):
        try:
            os.makedirs(path, exist_ok=True)
            test_file = os.path.join(path, f"._write_test_{datetime.now().strftime('%H%M%S')}.tmp")
            with open(test_file, "w") as f:
                f.write("test")
            os.remove(test_file)
            return True, ""
        except PermissionError:
            return False, f"Write Permission Denied:\n{path}\n\nFolder is read-only or locked by another process."
        except Exception as e:
            return False, f"Cannot write to:\n{path}\n\nReason: {e}"


if __name__ == "__main__":
    multiprocessing.freeze_support()
    root = tk.Tk()
    app = TrackerSuiteApp(root)
    root.mainloop()