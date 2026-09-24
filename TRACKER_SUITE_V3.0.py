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

TYPE_DISPLAY = {
    "STUCK": "BLOCCATO",
    "HIGH WIND MODE": "VENTO FORTE",
    "NO DATA": "ASSENZA DATI",
    "COMM ERROR": "ERR COMUNICAZIONE",
    "SUDDEN JUMP": "SALTO ANGOLARE",
    "LOW ANGLE": "ANGOLO BASSO",
    "DATA LOSS": "PERDITA DATI",
}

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



# ==============================================================================
# TOOLTIP HELPER
# ==============================================================================

class ToolTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self._id = None
        widget.bind("<Enter>", self._on_enter)
        widget.bind("<Leave>", self._on_leave)

    def _on_enter(self, event=None):
        self._id = self.widget.after(400, self._show)

    def _on_leave(self, event=None):
        if self._id:
            self.widget.after_cancel(self._id)
            self._id = None
        self._hide()

    def _show(self):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_pointerx() + 12
        y = self.widget.winfo_pointery() + 12
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(self.tip, text=self.text, bg="#1E293B", fg="#F8FAFC",
                       font=("Segoe UI", 8), padx=8, pady=4,
                       highlightbackground="#334155", highlightthickness=1,
                       relief="solid")
        lbl.pack()

    def _hide(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None

def worker_extract(args):
    infile, outfile = args
    filename = os.path.basename(infile)
    detected_enc = "latin1"
    try:
        with open(infile, "rb") as raw_f:
            head = raw_f.read(4)
        if head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff"):
            detected_enc = "utf-16"
        elif head.startswith(b"\xef\xbb\xbf"):
            detected_enc = "utf-8-sig"
        else:
            detected_enc = "utf-8"
    except Exception:
        detected_enc = "latin1"

    buf_size = 16 * 1024 * 1024
    rows = []
    try:
        with open(infile, "r", encoding=detected_enc, errors="ignore", buffering=buf_size) as in_f:
            for line in in_f:
                if "ngolo" in line or "NGOLO" in line:
                    parts = line.strip().split(";")
                    if len(parts) >= 6:
                        name = parts[1].lower()
                        if "angolo target" in name or "angolo attuale" in name:
                            rows.append((parts[0], parts[1], parts[2], parts[5]))

        if not rows:
            return {"status": "ok", "worker": "extract", "df": pd.DataFrame(), "msg": f"OK:{filename}:0", "traceback": ""}

        df = pd.DataFrame(rows, columns=["Tag", "Name", "Value", "Timestamp"])
        del rows

        unique_tags = pd.Series(df["Tag"].dropna().unique())
        extracted = unique_tags.str.extract(r"NCU_(\d+)_TCU_(\d+)\.TC0?(\d+)")
        ncu_map = dict(zip(unique_tags, pd.to_numeric(extracted[0], errors="coerce").fillna(0).astype(int)))
        tcu_map = dict(zip(unique_tags, pd.to_numeric(extracted[1], errors="coerce").fillna(0).astype(int)))
        tc_map = dict(zip(unique_tags, pd.to_numeric(extracted[2], errors="coerce").fillna(0).astype(int)))

        df["NCU"] = df["Tag"].map(ncu_map)
        df["TCU"] = df["Tag"].map(tcu_map)
        df["TC"] = df["Tag"].map(tc_map)

        ts_str = df["Timestamp"].astype(str)
        if len(ts_str) > 0 and ts_str.iloc[0].count("/") == 2:
            df["Timestamp"] = pd.to_datetime(ts_str.str[:16] + ":00", format="%d/%m/%Y %H:%M:%S", errors="coerce")
        else:
            df["Timestamp"] = pd.to_datetime(ts_str.str[:16] + ":00", errors="coerce")

        df["Valore"] = pd.to_numeric(df["Value"].str.replace(",", "."), errors="coerce")

        # Clean & Accurate Data: filter comm noise / packet dropouts (0.0 or outside [25, 155])
        valid_mask = (df["Valore"] >= 25.0) & (df["Valore"] <= 155.0)
        df_clean = df[valid_mask].dropna(subset=["Timestamp", "Valore", "NCU", "TCU", "TC"])

        mini = df_clean.groupby(["NCU", "TCU", "TC", "Name", "Timestamp"], as_index=False)["Valore"].mean()
        mini.rename(columns={"Name": "Parametro"}, inplace=True)

        # Write 1-min downsampled file to 02_DownSampled_Files (only ~2 MB instead of 250 MB)
        os.makedirs(os.path.dirname(outfile), exist_ok=True)
        mini.to_csv(outfile, index=False)

        return {"status": "ok", "worker": "extract", "df": mini, "msg": f"OK:{filename}:{len(mini)}", "traceback": ""}
    except Exception as e:
        import traceback as _tb
        return {"status": "error", "worker": "extract", "df": pd.DataFrame(), "msg": f"ERROR:{filename}",
                "traceback": f"{e}\n{_tb.format_exc()}"}


def worker_read_csv(filepath):
    filename = os.path.basename(filepath)
    try:
        # Check if already 1-min downsampled file
        first_line = ""
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            first_line = f.readline()
        if "Parametro" in first_line:
            df = pd.read_csv(filepath, parse_dates=["Timestamp"])
            return {"status": "ok", "worker": "read_csv", "df": df, "msg": "", "traceback": ""}

        df = pd.read_csv(filepath, usecols=["Tag", "Name", "Value", "Timestamp"])
        if df.empty:
            return {"status": "ok", "worker": "read_csv", "df": pd.DataFrame(), "msg": "", "traceback": ""}

        unique_tags = pd.Series(df["Tag"].dropna().unique())
        extracted = unique_tags.str.extract(r"NCU_(\d+)_TCU_(\d+)\.TC0?(\d+)")
        ncu_map = dict(zip(unique_tags, pd.to_numeric(extracted[0], errors="coerce").fillna(0).astype(int)))
        tcu_map = dict(zip(unique_tags, pd.to_numeric(extracted[1], errors="coerce").fillna(0).astype(int)))
        tc_map = dict(zip(unique_tags, pd.to_numeric(extracted[2], errors="coerce").fillna(0).astype(int)))

        df["NCU"] = df["Tag"].map(ncu_map)
        df["TCU"] = df["Tag"].map(tcu_map)
        df["TC"] = df["Tag"].map(tc_map)

        ts_str = df["Timestamp"].astype(str)
        if len(ts_str) > 0 and ts_str.iloc[0].count("/") == 2:
            df["Timestamp"] = pd.to_datetime(ts_str.str[:16] + ":00", format="%d/%m/%Y %H:%M:%S", errors="coerce")
        else:
            df["Timestamp"] = pd.to_datetime(ts_str.str[:16] + ":00", errors="coerce")

        if df["Value"].dtype == object:
            df["Valore"] = pd.to_numeric(df["Value"].astype(str).str.replace(",", "."), errors="coerce")
        else:
            df["Valore"] = pd.to_numeric(df["Value"], errors="coerce")

        df = df.dropna(subset=["Timestamp", "Valore", "NCU", "TCU", "TC"])

        valid_mask = (df["Valore"] >= 25.0) & (df["Valore"] <= 155.0)
        df_valid = df[valid_mask]

        if df_valid.empty:
            return {"status": "ok", "worker": "read_csv", "df": pd.DataFrame(), "msg": "", "traceback": ""}

        mini = df_valid.groupby(["NCU", "TCU", "TC", "Name", "Timestamp"], as_index=False)["Valore"].mean()
        mini.rename(columns={"Name": "Parametro"}, inplace=True)
        return {"status": "ok", "worker": "read_csv", "df": mini, "msg": "", "traceback": ""}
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
            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="#2563EB", lw=1.2)
        if not actual.empty:
            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="#DC2626", lw=1.2)
        ax.set_title(f"Tracker {int(tcu)} - NCU {int(ncu)} - TCU {int(tcu)}", fontsize=11, fontweight="bold")
        ax.set_ylabel("Angle (deg)", fontsize=10)
        ax.set_ylim(20, 160)
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", fontsize=9)
        if not actual.empty:
            stats = f"Min: {actual['Valore'].min():.1f}\u00b0 | Max: {actual['Valore'].max():.1f}\u00b0 | Avg: {actual['Valore'].mean():.1f}\u00b0"
            ax.text(0.02, 0.02, stats, transform=ax.transAxes, fontsize=9,
                    verticalalignment='bottom',
                    bbox=dict(boxstyle="round,pad=0.3", facecolor='white', alpha=0.85, edgecolor='#cccccc'))
        fig.tight_layout()
        fig.savefig(out_path, dpi=300)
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
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    try:
        print(f"[OVERVIEW] Processing overview for {date_str}...", flush=True)
        os.makedirs(output_dir, exist_ok=True)
        base_name = f"NCU_TCU_{date_str}"

        df = pd.read_csv(input_csv, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
        df = df.dropna(subset=["Timestamp", "Valore"])
        actual_df = df[df["TC"] == 5]
        all_ncus = sorted(actual_df["NCU"].unique())

        below_thresh = actual_df[actual_df["Valore"] < threshold]
        if not below_thresh.empty:
            below_export = below_thresh[["NCU", "TCU", "Timestamp", "Valore"]].rename(columns={"Valore": "Angle"})
            below_export.to_csv(
                os.path.join(output_dir, f"{base_name}_below_{int(threshold)}deg.csv"),
                index=False, sep=";"
            )

        def make_plot(ncus, fname, title):
            fig, ax = plt.subplots(figsize=(15, 5))
            colors = {1: plt.cm.Blues, 2: plt.cm.Greens, 3: plt.cm.Reds}
            for ncu in ncus:
                df_n = actual_df[actual_df["NCU"] == ncu]
                if df_n.empty:
                    continue
                cmap = colors.get(ncu, plt.cm.tab10)
                tcus = sorted(df_n["TCU"].unique())
                N = max(len(tcus) - 1, 1)
                for i, tcu in enumerate(tcus):
                    color_val = 0.45 + 0.53 * (i / N) if len(tcus) > 1 else 0.70
                    part = df_n[df_n["TCU"] == tcu].sort_values("Timestamp")
                    ax.plot(part["Timestamp"], part["Valore"], color=cmap(color_val), lw=0.9, alpha=0.85)

            ax.axhline(threshold, color="#DC2626", linestyle="--", lw=1.0, label=f"Threshold {threshold}\u00b0")
            ax.set_title(title, fontsize=12, fontweight="bold")
            ax.set_ylabel("Angle (deg)", fontsize=10)
            ax.grid(True, alpha=0.3)
            ax.legend(loc="upper right", fontsize=8)
            fig.tight_layout()
            fig.savefig(fname, dpi=600)
            plt.close(fig)

        make_plot(all_ncus, os.path.join(output_dir, f"{base_name}_ALL.png"), f"All Trackers - {date_str}")
        for ncu in all_ncus:
            make_plot([ncu], os.path.join(output_dir, f"{base_name}_NCU{ncu}.png"), f"NCU {ncu} Overview - {date_str}")

        del df, actual_df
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
                               "Msg": "No actual angle telemetry", "Sev": "High"})
                continue

            # Check communication telemetry gaps
            if len(actual_df) < 15:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "NO DATA",
                               "Msg": f"Only {len(actual_df)} data points in day", "Sev": "High"})
            else:
                time_diffs = actual_df["Timestamp"].diff().dt.total_seconds() / 60.0
                max_gap = time_diffs.max() if not time_diffs.empty else 0
                if max_gap >= 45: # 45 minutes or more continuous comm outage
                    issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "COMM ERROR",
                                   "Msg": f"Telemetry gap of {max_gap:.0f} min", "Sev": "Medium"})

            actual_valid = actual_df[(actual_df["Valore"] >= 25.0) & (actual_df["Valore"] <= 155.0)]
            if actual_valid.empty:
                continue

            diff_series = actual_valid["Valore"].diff().abs()
            prev_vals = actual_valid["Valore"].shift(1)
            wind_jumps = pd.Series(False, index=actual_valid.index)
            if not target_df.empty:
                aligned_pair = pd.merge_asof(
                    actual_valid[["Timestamp", "Valore"]].rename(columns={"Valore": "actual"}).sort_values("Timestamp"),
                    target_df[["Timestamp", "Valore"]].rename(columns={"Valore": "target"}).sort_values("Timestamp"),
                    on="Timestamp", direction="nearest", tolerance=pd.Timedelta("2min")
                )
                cur_act = aligned_pair["actual"]
                prev_act = aligned_pair["actual"].shift(1)
                cur_tgt = aligned_pair["target"]
                prev_tgt = aligned_pair["target"].shift(1)
                is_wind = (
                    ((cur_act - 90).abs() < 2) &
                    ((prev_act - 90).abs() < 2) &
                    ((cur_tgt - 90).abs() < 2) &
                    ((prev_tgt - 90).abs() < 2)
                ).fillna(False)
                wind_jumps = is_wind

            valid_jumps = actual_valid[(diff_series > 15) & (actual_valid["Valore"] > 30) & (prev_vals > 30)]
            real_jumps = valid_jumps[~wind_jumps.reindex(valid_jumps.index, fill_value=False)]
            if not real_jumps.empty:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "SUDDEN JUMP",
                               "Msg": f"Max mechanical jump {diff_series.max():.1f} deg", "Sev": "Medium"})

            daylight = actual_valid[
                (actual_valid["Timestamp"] >= start_check) & (actual_valid["Timestamp"] <= end_check)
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
                                all_daylight = actual_valid[(actual_valid["Timestamp"] >= sr) & (actual_valid["Timestamp"] <= ss)]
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

            min_val = actual_valid["Valore"].min()
            if 0.1 < min_val < angle_th:
                issues.append({"NCU": int(ncu), "TCU": int(tcu), "Type": "LOW ANGLE",
                               "Msg": f"Min angle {min_val:.1f}\u00b0", "Sev": "Low"})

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
            tk.Button(btn_frame, text="Annulla", bg="#334155", fg="#94A3B8", relief="flat",
                      font=("Segoe UI", 8), padx=10, pady=3, cursor="hand2", command=self.destroy).pack(side="right", padx=(4, 0))
            tk.Button(btn_frame, text="Seleziona", bg="#2563EB", fg="white", relief="flat",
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
        self.title("Analisi Multi-giorno Tracker")
        w, h = 560, 620
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.resizable(True, True)
        self.minsize(560, 600)
        self.transient(parent)
        self.configure(bg=self.CLR_BG)
        self.app = app

        hdr = tk.Frame(self, bg=self.CLR_CARD, bd=0,
                         highlightbackground=self.CLR_BORDER, highlightthickness=1)
        hdr.pack(fill="x", padx=16, pady=(14, 6))
        hdr_inner = tk.Frame(hdr, bg=self.CLR_CARD)
        hdr_inner.pack(fill="x", padx=16, pady=14)
        tk.Label(hdr_inner, text="\U0001F4CA  Analisi Multi-giorno Tracker",
                  bg=self.CLR_CARD, fg=self.CLR_TEXT,
                  font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(hdr_inner, text="Genera panoramiche trend su pi\u00f9 date",
                  bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC,
                  font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        card = tk.Frame(self, bg=self.CLR_CARD, bd=0,
                          highlightbackground=self.CLR_BORDER, highlightthickness=1)
        card.pack(fill="x", padx=16, pady=(6, 10))
        card_inner = tk.Frame(card, bg=self.CLR_CARD)
        card_inner.pack(fill="x", padx=16, pady=12)

        # Date Range Row - two columns
        date_row = tk.Frame(card_inner, bg=self.CLR_CARD)
        date_row.pack(fill="x", pady=(0, 8))

        # Start Date column
        start_col = tk.Frame(date_row, bg=self.CLR_CARD)
        start_col.pack(side="left", fill="x", expand=True, padx=(0, 4))
        tk.Label(start_col, text="Data Inizio", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        sd_row = tk.Frame(start_col, bg=self.CLR_CARD)
        sd_row.pack(fill="x", pady=(2, 0))
        self.md_start = tk.StringVar(value=app.date_val.get())
        self._mk_entry(sd_row, self.md_start, width=14)
        self._mk_btn(sd_row, "\U0001F4C5", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                       command=self._pick_start, padx=6, pady=3,
                       font_args=("Segoe UI", 9)).pack(side="left", padx=(4, 0))

        # End Date column
        end_col = tk.Frame(date_row, bg=self.CLR_CARD)
        end_col.pack(side="left", fill="x", expand=True, padx=(4, 0))
        tk.Label(end_col, text="Data Fine", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        ed_row = tk.Frame(end_col, bg=self.CLR_CARD)
        ed_row.pack(fill="x", pady=(2, 0))
        self.md_end = tk.StringVar(value=app.date_val.get())
        self._mk_entry(ed_row, self.md_end, width=14)
        self._mk_btn(ed_row, "\U0001F4C5", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                       command=self._pick_end, padx=6, pady=3,
                       font_args=("Segoe UI", 9)).pack(side="left", padx=(4, 0))

        # Scope Mode Selector - segmented pill
        tk.Label(card_inner, text="Modalit\u00e0 Ambito", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(4, 4))
        mode_row = tk.Frame(card_inner, bg=self.CLR_BG, bd=1,
                             highlightbackground=self.CLR_BORDER, highlightthickness=1)
        mode_row.pack(fill="x", pady=(0, 8))
        self._mode_var = tk.StringVar(value="ncu")
        self._mode_btn_ncu = self._mk_btn(mode_row, "Aggregato NCU", self.CLR_PRIMARY, "white",
                                           command=lambda: self._set_mode("ncu"), padx=10, pady=4,
                                           font_args=("Segoe UI", 8, "bold"))
        self._mode_btn_ncu.pack(side="left", padx=(0, 4))
        self._mode_btn_tcu = self._mk_btn(mode_row, "Singolo TCU", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
                                           command=lambda: self._set_mode("tcu"), padx=10, pady=4,
                                           font_args=("Segoe UI", 8, "bold"))
        self._mode_btn_tcu.pack(side="left")

        # Conditional Scope Area - dedicated sub-frame
        self.scope_area = tk.Frame(card_inner, bg=self.CLR_CARD, height=60)
        self.scope_area.pack(fill="x", pady=(0, 8))

        # NCU toggle (visible in NCU mode)
        self.ncu_scope_row = tk.Frame(self.scope_area, bg=self.CLR_BG, bd=1,
                                       highlightbackground=self.CLR_BORDER, highlightthickness=1)
        self.ncu_scope_row.pack(fill="x", pady=(4, 0))
        tk.Label(self.ncu_scope_row, text="Seleziona NCU", bg=self.CLR_BG,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=10, pady=(4, 2))
        self._ncu_vars = {"ALL": tk.BooleanVar(value=True),
                          "NCU1": tk.BooleanVar(value=False),
                          "NCU2": tk.BooleanVar(value=False),
                          "NCU3": tk.BooleanVar(value=False)}
        self._ncu_btns = {}
        for i, (lbl, key) in enumerate([("Tutte le NCU", "ALL"), ("NCU 1", "NCU1"), ("NCU 2", "NCU2"), ("NCU 3", "NCU3")]):
            f = tk.Frame(self.ncu_scope_row, bg=self.CLR_BG)
            f.pack(side="left", fill="x", expand=True)
            btn = tk.Button(f, text=lbl, bg=self.CLR_PRIMARY if key == "ALL" else self.CLR_BG,
                               fg="white" if key == "ALL" else self.CLR_TEXT_SEC, relief="flat", bd=0, padx=8, pady=4,
                               font=("Segoe UI", 8, "bold"), cursor="hand2",
                               activebackground=self.CLR_SLATE_700, activeforeground=self.CLR_TEXT,
                               highlightthickness=0, overrelief="flat")
            btn.pack(fill="x", padx=(1, 0) if i > 0 else (0, 0))
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=self.CLR_SLATE_700))
            btn.bind("<Leave>", lambda e, b=btn, k=key: self._ncu_leave(b, k))
            btn.bind("<Button-1>", lambda e, k=key: self._toggle_ncu(k))
            self._ncu_btns[key] = btn
        self._ncu_refresh()

        # TCU dropdown (visible in TCU mode, hidden initially)
        self.tcu_scope_row = tk.Frame(self.scope_area, bg=self.CLR_CARD)
        tk.Label(self.tcu_scope_row, text="Seleziona Tracker TCU", bg=self.CLR_CARD,
                  fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=10, pady=(4, 2))
        self.tcu_combo = ttk.Combobox(self.tcu_scope_row, state="readonly", font=("Segoe UI", 9))
        self.tcu_combo.pack(fill="x", padx=10, pady=(2, 6))
        self._style_tcu_combo()
        self._tcu_all = [f"TCU {i}" for i in range(1, 371)]
        self.tcu_combo.configure(values=self._tcu_all)
        self.tcu_combo.set("TCU 1")
        self.tcu_combo.bind("<<ComboboxSelected>>", self._on_tcu_select)
        self.tcu_scope_row.pack_forget()

        # Status Area
        self.status_lbl = tk.Label(card_inner, text="", bg=self.CLR_CARD,
                                     fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8))
        self.status_lbl.pack(anchor="w", pady=(4, 8))

        # Bottom Action Bar
        btn_bar = tk.Frame(card_inner, bg=self.CLR_CARD)
        btn_bar.pack(fill="x", pady=(8, 16))
        self._mk_btn(btn_bar, "Genera Grafici Multi-giorno", self.CLR_PRIMARY, "white",
                        command=self._run, padx=16, pady=6,
                        font_args=("Segoe UI", 9, "bold")).pack(side="left")
        self._mk_btn(btn_bar, "Annulla", self.CLR_SLATE_700, self.CLR_TEXT_SEC,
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


    def _style_tcu_combo(self):
        try:
            style = ttk.Style(self)
            style.configure("Dark.TCombobox",
                            fieldbackground="#0B0F17",
                            background="#0B0F17",
                            foreground="#F8FAFC",
                            arrowcolor="#F8FAFC",
                            bordercolor="#26354A",
                            lightcolor="#26354A",
                            darkcolor="#26354A")
            style.map("Dark.TCombobox",
                      fieldbackground=[("readonly", "#0B0F17")],
                      foreground=[("readonly", "#F8FAFC")],
                      background=[("readonly", "#0B0F17")],
                      arrowcolor=[("readonly", "#F8FAFC")])
            self.tcu_combo.configure(style="Dark.TCombobox")
        except Exception:
            pass
        try:
            self.tk.call("option", "add", "*TCombobox*Listbox.background", "#1E293B")
            self.tk.call("option", "add", "*TCombobox*Listbox.foreground", "#F8FAFC")
            self.tk.call("option", "add", "*TCombobox*Listbox.selectBackground", "#2563EB")
            self.tk.call("option", "add", "*TCombobox*Listbox.selectForeground", "#F8FAFC")
        except Exception:
            pass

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
        if mode == "ncu":
            self.ncu_scope_row.pack(fill="x", pady=(4, 0))
            self.tcu_scope_row.pack_forget()
            self._paint_mode_buttons("ncu")
        else:
            self.ncu_scope_row.pack_forget()
            self.tcu_scope_row.pack(fill="x", pady=(4, 0))
            self._style_tcu_combo()
            self.tcu_combo.configure(state="readonly", values=self._tcu_all)
            self.tcu_combo.set("TCU 1")
            self._paint_mode_buttons("tcu")
        self.status_lbl.configure(text="")

    def _paint_mode_buttons(self, active):
        ncu_bg, ncu_fg = (self.CLR_PRIMARY, "white") if active == "ncu" else (self.CLR_SLATE_700, self.CLR_TEXT_SEC)
        tcu_bg, tcu_fg = (self.CLR_PRIMARY, "white") if active == "tcu" else (self.CLR_SLATE_700, self.CLR_TEXT_SEC)
        self._mode_btn_ncu.configure(bg=ncu_bg, fg=ncu_fg)
        self._mode_btn_tcu.configure(bg=tcu_bg, fg=tcu_fg)
        for btn, base_bg, base_fg in ((self._mode_btn_ncu, ncu_bg, ncu_fg),
                                      (self._mode_btn_tcu, tcu_bg, tcu_fg)):
            btn.unbind("<Enter>")
            btn.unbind("<Leave>")
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=self._lighten(b._mode_base_bg)))
            btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=b._mode_base_bg, fg=b._mode_base_fg))
            btn._mode_base_bg = base_bg
            btn._mode_base_fg = base_fg

    def _on_tcu_select(self, event=None):
        val = self.tcu_combo.get()
        if val:
            try:
                tcu_num = int(val.replace("TCU ", ""))
                self.status_lbl.configure(text=f"Selezionato: TCU {tcu_num} (NCU {(tcu_num - 1) // 123 + 1})",
                                              fg=self.CLR_PRIMARY)
            except ValueError:
                pass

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
        cal.place(relx=0.5, rely=0.5, anchor="center")
        cal.lift()
        cal.focus_set()

    def _run(self):
        mode = self._mode_var.get()
        start = self.md_start.get().strip()
        end = self.md_end.get().strip()
        if not start or not end:
            self.status_lbl.configure(text="Seleziona data inizio e fine.", fg="#EF4444")
            return
        try:
            sd = datetime.strptime(start, "%Y-%m-%d")
            ed = datetime.strptime(end, "%Y-%m-%d")
        except ValueError:
            self.status_lbl.configure(text="Formato data non valido. Usa AAAA-MM-GG.", fg="#EF4444")
            return
        if sd > ed:
            self.status_lbl.configure(text="Intervallo non valido: l'inizio deve precedere la fine.", fg="#EF4444")
            messagebox.showwarning("Intervallo Non Valido", "La data di inizio deve precedere la data di fine.", parent=self)
            return
        base = self.app.folder_path.get()
        out_dir = os.path.join(base, "04_Tracker_plots_angles", "multiday", f"{start}_to_{end}")
        if mode == "ncu":
            selected = [k for k, btn in self._ncu_btns.items()
                        if btn.cget("bg") == self.CLR_PRIMARY]
            if not selected:
                self.status_lbl.configure(text="Seleziona almeno una NCU.", fg="#EF4444")
                return
            if "ALL" in selected:
                ncus = [1, 2, 3]
            else:
                _map = {"NCU1": 1, "NCU2": 2, "NCU3": 3}
                ncus = sorted(_map[k] for k in selected if k in _map)
                if not ncus:
                    self.status_lbl.configure(text="Seleziona almeno una NCU.", fg="#EF4444")
                    return
            self.status_lbl.configure(text="Estrazione e concatenazione dei dati giornalieri...", fg=self.CLR_PRIMARY)
            self.update_idletasks()
            threading.Thread(
                target=self._exec, args=(base, start, end, ncus, out_dir, None),
                daemon=True
            ).start()
        else:
            tcu_val = self.tcu_combo.get().strip()
            if not tcu_val:
                self.status_lbl.configure(text="Seleziona un tracker TCU.", fg="#EF4444")
                return
            try:
                tcu_num = int(tcu_val.replace("TCU ", ""))
            except ValueError:
                self.status_lbl.configure(text="Selezione TCU non valida.", fg="#EF4444")
                return
            self.status_lbl.configure(text=f"Generazione analisi multi-giorno TCU {tcu_num}...", fg=self.CLR_PRIMARY)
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
        self.after(0, lambda: messagebox.showinfo("Grafici Multi-giorno", msg, parent=self))


class AdvancedSettingsDialog(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Impostazioni Avanzate")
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
        self.minsize(500, 380)
        self.transient(parent)
        self.configure(bg="#0B0F17")
        self.app = app

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=12, pady=12)

        tab_hc = ttk.Frame(nb)
        nb.add(tab_hc, text="Diagnostica")
        ttk.Label(tab_hc, text="Soglia angolo min (deg):").grid(row=0, column=0, sticky="w", padx=12, pady=8)
        self.angle_th = tk.StringVar(value=str(app.angle_threshold))
        ttk.Entry(tab_hc, textvariable=self.angle_th, width=8).grid(row=0, column=1, padx=6)
        ttk.Label(tab_hc, text="Soglia deviazione (deg):").grid(row=1, column=0, sticky="w", padx=12, pady=8)
        self.dev_th = tk.StringVar(value=str(app.dev_threshold))
        ttk.Entry(tab_hc, textvariable=self.dev_th, width=8).grid(row=1, column=1, padx=6)

        tab_hr = ttk.Frame(nb)
        nb.add(tab_hr, text="Verifica Oraria")
        tk.Button(tab_hr, text="Esegui Verifica Ore Mancanti", bg="#334155", fg="white", relief="flat",
                  command=self._run_hour_check, padx=12, pady=5).pack(pady=10)
        self.hr_result = tk.Text(tab_hr, height=7, bg="#1E293B", fg="#F8FAFC", state="disabled", wrap="word", relief="flat")
        self.hr_result.pack(fill="both", expand=True, padx=10, pady=5)

        btn_bar = tk.Frame(self, bg="#0B0F17")
        btn_bar.pack(fill="x", padx=12, pady=(0, 10))
        tk.Button(btn_bar, text="Salva e Chiudi", bg="#2563EB", fg="white", relief="flat", padx=12, pady=5, command=self._apply).pack(side="right", padx=4)
        tk.Button(btn_bar, text="Annulla", bg="#334155", fg="#94A3B8", relief="flat", padx=12, pady=5, command=self.destroy).pack(side="right")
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
    CLR_PRIMARY_DK = "#1D4ED8"
    CLR_ACCENT     = "#0284C7"

    def __init__(self, root):
        self.root = root
        self.root.title("GET - SCADA Tracker Suite v3.0")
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
        print("=== GET - SCADA Tracker Suite v3.0 ===")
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
        tk.Label(h_left, text="GET - SCADA Tracker Suite v3.0", bg="#0E1626", fg=self.CLR_TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(h_left, text="GET Engineering  \u2022  Pipeline di Analisi Solar Tracker", bg="#0E1626", fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8)).pack(anchor="w")

        v_frame = tk.Frame(header, bg=self.CLR_CARD, padx=8, pady=3, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        v_frame.pack(side="right", padx=14)
        tk.Label(v_frame, text="v3.0", bg=self.CLR_CARD, fg=self.CLR_ACCENT, font=("Segoe UI", 9, "bold")).pack()

        # Configuration Panel
        cfg_card = tk.Frame(self.root, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        cfg_card.pack(fill="x", padx=12, pady=4)

        tk.Label(cfg_card, text="Configurazione", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 10, "bold"), padx=14, pady=8).pack(anchor="w")
        row1 = tk.Frame(cfg_card, bg=self.CLR_CARD)
        row1.pack(fill="x", padx=14, pady=(4, 4))
        tk.Label(row1, text="Cartella Principale:", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), width=11, anchor="w").pack(side="left")
        e_root = tk.Entry(row1, textvariable=self.folder_path, bg="#0B0F17", fg=self.CLR_TEXT, insertbackground="white",
                          relief="flat", highlightbackground=self.CLR_BORDER, highlightthickness=1, font=("Segoe UI", 9))
        e_root.pack(side="left", fill="x", expand=True, padx=(4, 8), ipady=4)
        b_browse = self._mk_btn(row1, "\U0001F4C1 Sfoglia", self.CLR_PRIMARY, "white", command=self.browse, padx=12, pady=4)
        b_browse.pack(side="left")
        ToolTip(b_browse, "Seleziona la cartella radice di rete del progetto Mazara.")

        row2 = tk.Frame(cfg_card, bg=self.CLR_CARD)
        row2.pack(fill="x", padx=14, pady=(4, 10))
        tk.Label(row2, text="Data Analisi:", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), width=11, anchor="w").pack(side="left")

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

        self._mk_btn(row2, "\U0001F4C5 Calendario", "#334155", self.CLR_TEXT, command=self.open_calendar, padx=10, pady=4).pack(side="left", padx=(0, 8))
        b_refresh = self._mk_btn(row2, "\u21BB Aggiorna", "#1E293B", self.CLR_TEXT_SEC, command=self.check_status, padx=10, pady=4)
        b_refresh.pack(side="left")
        ToolTip(b_refresh, "Ricarica lo stato dei file su disco per la data corrente.")
        self._mk_btn(row2, "\U0001F4CA Grafici Multi-giorno", self.CLR_PRIMARY_DK, "white", command=self.open_multiday, padx=10, pady=4).pack(side="right", padx=(0, 4))
        self._mk_btn(row2, "\u2699 Impostazioni Avanzate", "#1E293B", self.CLR_TEXT_SEC, command=self.open_advanced, padx=10, pady=4).pack(side="right")

        # Tabs
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=(6, 10))

        self.tab_pipe = tk.Frame(self.tabs, bg=self.CLR_BG)
        self.tab_dash = tk.Frame(self.tabs, bg=self.CLR_BG)
        self.tabs.add(self.tab_pipe, text="Vista Pipeline")
        self.tabs.add(self.tab_dash, text="Pannello Diagnostica")

        self._build_pipeline_tab()
        self._build_dashboard_tab()

    def _build_pipeline_tab(self):
        cta_card = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_PRIMARY, highlightthickness=1)
        cta_card.pack(fill="x", pady=(8, 4))

        cta_in = tk.Frame(cta_card, bg=self.CLR_CARD)
        cta_in.pack(fill="x", padx=16, pady=12)

        left_txt = tk.Frame(cta_in, bg=self.CLR_CARD)
        left_txt.pack(side="left")
        tk.Label(left_txt, text="\u26A1  ESECUZIONE RAPIDA TOTALE", font=("Segoe UI", 12, "bold"), fg=self.CLR_TEXT, bg=self.CLR_CARD).pack(anchor="w")
        tk.Label(left_txt, text="Esegue la catena: Estrazione \u2192 Unione (Merge) \u2192 Panoramica \u2192 Grafici Individuali",
                 font=("Segoe UI", 8), fg=self.CLR_TEXT_SEC, bg=self.CLR_CARD).pack(anchor="w")

        self.btn_quick = self._mk_btn(cta_in, "Avvia Pipeline Completa \u2192", self.CLR_PRIMARY, "white",
                                      command=self.run_quick_all, font_args=("Segoe UI", 10, "bold"), padx=18, pady=8)
        self.btn_quick.pack(side="right")
        ToolTip(self.btn_quick, "Avvia l'elaborazione sequenziale completa per la data selezionata (Step 1 -> 4).")

        self.progress_bar = ttk.Progressbar(self.tab_pipe, mode="determinate", style="Horizontal.TProgressbar")

        # Collapsible Advanced Controls
        self._adv_expanded = False
        self.adv_frame = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        self.adv_frame.pack(fill="x", pady=4)

        header_btn = tk.Frame(self.adv_frame, bg=self.CLR_CARD, cursor="hand2")
        header_btn.pack(fill="x", padx=14, pady=8)
        self.adv_arrow = tk.Label(header_btn, text="\u25B6", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8))
        self.adv_arrow.pack(side="left", padx=(0, 6))
        tk.Label(header_btn, text="Controlli Manuali e Avanzati di Pipeline", bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold")).pack(side="left")
        header_btn.bind("<Button-1>", lambda e: self._toggle_advanced())
        self.adv_arrow.bind("<Button-1>", lambda e: self._toggle_advanced())

        self.adv_content = tk.Frame(self.adv_frame, bg=self.CLR_CARD)

        # Pipeline steps
        tk.Label(self.adv_content, text="Fasi Manuali Pipeline", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(4, 2))
        step_row = tk.Frame(self.adv_content, bg=self.CLR_CARD)
        step_row.pack(fill="x", padx=14, pady=2)
        self.btn1 = self._mk_btn(step_row, "1. Estrai", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step1)
        ToolTip(self.btn1, "Estrae i dati angolari dai file CSV/TXT grezzi originali.")
        self.btn2 = self._mk_btn(step_row, "2. Unisci (Merge)", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step2)
        ToolTip(self.btn2, "Campiona a 1 minuto e aggrega i dati di tutti i TCU in un unico CSV.")
        self.btn3 = self._mk_btn(step_row, "3. Panoramica", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step3)
        ToolTip(self.btn3, "Genera i grafici d'insieme aggregati per tutte le NCU e individua anomalie sotto soglia.")
        self.btn4 = self._mk_btn(step_row, "4. Grafici Singoli", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step4)
        ToolTip(self.btn4, "Genera e salva l'immagine PNG ad alta risoluzione per ciascuno dei 370 tracker.")
        self.btn5 = self._mk_btn(step_row, "5. Diagnostica", "#1E293B", self.CLR_TEXT_SEC, command=self.run_step5)
        ToolTip(self.btn5, "Analizza anomalie di tracking, stalli solari, modalit\u00e0 vento ed errori di comunicazione.")
        for i, b in enumerate([self.btn1, self.btn2, self.btn3, self.btn4, self.btn5]):
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 4, 0))

        # NCU Scope
        tk.Label(self.adv_content, text="Filtro Visualizzazione NCU", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        ncu_row = tk.Frame(self.adv_content, bg="#0E1626", bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        ncu_row.pack(fill="x", padx=14, pady=2)
        self._ncu_btns = {}
        for (txt, key) in [("Tutte le NCU", "ALL"), ("NCU 1", "NCU1"), ("NCU 2", "NCU2"), ("NCU 3", "NCU3")]:
            btn = tk.Button(ncu_row, text=txt, bg=self.CLR_PRIMARY if key == "ALL" else "#0E1626",
                            fg="white" if key == "ALL" else self.CLR_TEXT_SEC, relief="flat", bd=0, padx=12, pady=4,
                            font=("Segoe UI", 8, "bold"), cursor="hand2", command=lambda k=key: self._set_ncu_scope(k))
            ToolTip(btn, "Filtra la visualizzazione per tutte le NCU o un'unit\u00e0 specifica (NCU 1, 2, 3).")
            btn.pack(side="left", fill="x", expand=True)
            self._ncu_btns[key] = btn

        # Reports & Exports
        tk.Label(self.adv_content, text="Generazione ed Esportazione Report", bg=self.CLR_CARD, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=14, pady=(8, 2))
        exp_row = tk.Frame(self.adv_content, bg=self.CLR_CARD)
        exp_row.pack(fill="x", padx=14, pady=(2, 12))
        self.btn6 = self._mk_btn(exp_row, "PDF Completo", "#1E293B", self.CLR_TEXT_SEC, command=self.run_pdf_full)
        ToolTip(self.btn6, "Compila tutti i grafici della giornata in un unico documento PDF multipagina.")
        self.btn7 = self._mk_btn(exp_row, "PDF Campione", "#1E293B", self.CLR_TEXT_SEC, command=self.run_pdf_random)
        ToolTip(self.btn7, "Genera un PDF con le panoramiche e un campione casuale di 5 TCU per NCU.")
        self.btn8 = self._mk_btn(exp_row, "Report Ufficiale (.docx)", "#1E293B", self.CLR_TEXT_SEC, command=self.run_official_report)
        ToolTip(self.btn8, "Compila il template Word ufficiale con le immagini generate e le intestazioni mensili.")
        self.btn8b = self._mk_btn(exp_row, "Report Campione (.docx)", "#1E293B", self.CLR_TEXT_SEC, command=self.run_official_report_sample)
        for i, b in enumerate([self.btn6, self.btn7, self.btn8, self.btn8b]):
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 4, 0))

        # Terminal
        log_card = tk.Frame(self.tab_pipe, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        log_card.pack(fill="both", expand=True, pady=(4, 0))

        log_head = tk.Frame(log_card, bg="#0E1626")
        log_head.pack(fill="x")
        tk.Label(log_head, text="\u25B8 Registro Terminale", bg="#0E1626", fg=self.CLR_TEXT_SEC, font=("Segoe UI", 8, "bold")).pack(side="left", padx=12, pady=4)
        b_clear = tk.Button(log_head, text="Cancella", bg="#0E1626", fg=self.CLR_TEXT_SEC, relief="flat", bd=0, cursor="hand2",
                  font=("Segoe UI", 8), command=lambda: (self.log_text.config(state="normal"), self.log_text.delete("1.0", "end"), self.log_text.config(state="disabled")))
        b_clear.pack(side="right", padx=10)
        ToolTip(b_clear, "Svuota la cronologia dei messaggi del terminale a schermo.")

        self.log_text = tk.Text(log_card, bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Consolas", 9),
                                state="disabled", wrap="word", bd=0, padx=10, pady=8)
        self.log_text.pack(fill="both", expand=True)

    def _build_dashboard_tab(self):
        banner = tk.Frame(self.tab_dash, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        banner.pack(fill="x", pady=(8, 4))
        self.dash_label = tk.Label(banner, text="Inspecting tracker diagnostics...",
                                   bg=self.CLR_CARD, fg=self.CLR_TEXT, font=("Segoe UI", 9, "bold"), padx=14, pady=8)
        self.dash_label.pack(side="left")
        self._mk_btn(banner, "\U0001F4BE Esporta CSV", self.CLR_PRIMARY, "white", command=self.export_health_csv, padx=10, pady=4).pack(side="right", padx=10, pady=4)

        # Contrast-Compliant Legend Badges
        leg_bar = tk.Frame(self.tab_dash, bg=self.CLR_BG)
        leg_bar.pack(fill="x", pady=4)
        badges = [
            ("BLOCCATO", "#450A0A", "#FCA5A5"),
            ("VENTO FORTE", "#451A03", "#FDBA74"),
            ("ASSENZA DATI", "#2E1065", "#D8B4FE"),
            ("ERR COMUNICAZIONE", "#422006", "#FDE047"),
            ("SALTO ANGOLARE", "#083344", "#67E8F9"),
            ("ANGOLO BASSO", "#064E3B", "#6EE7B7")
        ]
        for name, bg, fg in badges:
            f = tk.Frame(leg_bar, bg=bg, padx=8, pady=2, bd=1, highlightbackground=fg, highlightthickness=1)
            f.pack(side="left", padx=3)
            tk.Label(f, text=f"\u25CF {name}", bg=bg, fg=fg, font=("Segoe UI", 7, "bold")).pack()
        tk.Label(leg_bar, text="Doppio clic sulla riga per aprire il grafico del tracker", bg=self.CLR_BG, fg=self.CLR_TEXT_SEC, font=("Segoe UI", 7)).pack(side="right")

        # Treeview
        f_tree = tk.Frame(self.tab_dash, bg=self.CLR_CARD, bd=1, highlightbackground=self.CLR_BORDER, highlightthickness=1)
        f_tree.pack(fill="both", expand=True, pady=4)

        cols = ("NCU", "TCU", "Tipo Anomalia", "Gravità", "Dettagli")
        self.tree = ttk.Treeview(f_tree, columns=cols, show="headings", style="Dashboard.Treeview")
        for col, w, anc in [("NCU", 55, "center"), ("TCU", 65, "center"), ("Tipo Anomalia", 150, "w"), ("Gravità", 140, "w"), ("Dettagli", 0, "w")]:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w, anchor=anc, stretch=(col == "Dettagli"))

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
            "btn1": "1. Estrai", "btn2": "2. Unisci (Merge)", "btn3": "3. Panoramica",
            "btn4": "4. Grafici Singoli", "btn5": "5. Diagnostica", "btn6": "PDF Completo",
            "btn7": "PDF Campione", "btn8": "Report Ufficiale (.docx)", "btn8b": "Report Campione (.docx)"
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
        self._cached_step1_dfs = []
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
                        df_mini = result.get("df")
                        if df_mini is not None and not df_mini.empty:
                            self._cached_step1_dfs.append(df_mini)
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
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: ABORTED - {msg}")
            return
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 2: MERGE - STARTED")
        print(f"  Input:  {in_d}")
        print(f"  Output: {out_d}")
        print(f"{'='*60}")

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        if total == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: No files found. ABORTED.")
            return

        print(f"  Found {total} file(s) to process.")
        self.root.after(0, lambda: self._show_progress(total))

        dfs = []
        cached = getattr(self, "_cached_step1_dfs", None)
        if cached and len(cached) == total:
            print(f"  [{datetime.now().strftime('%H:%M:%S')}] Pipelined: Using {len(cached)} in-memory datasets from Step 1 (zero network disk re-read)...")
            dfs = cached
            self._cached_step1_dfs = []
        else:
            with ProcessPoolExecutor(self.cpu_cores) as ex:
                for done_count, r in enumerate(ex.map(worker_read_csv, files), 1):
                    self.root.after(0, lambda v=done_count: self._update_progress(v))
                    if isinstance(r, dict) and r.get("status") == "ok" and not r["df"].empty:
                        dfs.append(r["df"])
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] OK ({done_count}/{total})")
                    elif isinstance(r, dict) and r.get("msg"):
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] WARN {r['msg']}")

        self.root.after(0, self._hide_progress)

        if not dfs:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: No valid data parsed.")
            return

        print(f"  [{datetime.now().strftime('%H:%M:%S')}] Consolidating 1-min resampled datasets...")
        full = pd.concat(dfs, ignore_index=True)
        final = full.groupby(["NCU", "TCU", "TC", "Parametro", "Timestamp"], as_index=False)["Valore"].mean()
        final = final.sort_values(["NCU", "TCU", "TC", "Timestamp"]).reset_index(drop=True)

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
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: MERGE - COMPLETE ({out_file}) [{elapsed:.1f}s]")
        del final, dfs, full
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
        with ProcessPoolExecutor(self.cpu_cores) as ex:
            for result in ex.map(worker_plot_file, groups):
                done[0] += 1
                d = done[0]
                self.root.after(0, lambda v=d: self._update_progress(v))
                is_ok = (isinstance(result, dict) and result.get("status") == "ok") or result == "OK"
                status = "OK" if is_ok else f"WARN ({result.get('msg') if isinstance(result, dict) else result})"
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
                disp_type = TYPE_DISPLAY.get(issue["Type"], issue["Type"])
                self.tree.insert("", "end", values=(issue["NCU"], issue["TCU"], disp_type, issue["Sev"], issue["Msg"]),
                                 tags=(tag,))

        for (ncu, tcu), errs in sorted(comm_errors.items()):
            types = sorted(set(e["Type"] for e in errs))
            msg = f"COMM: {', '.join(types)} ({len(errs)} event(s))"
            sev = max((e["Sev"] for e in errs), key=lambda s: {"Critical":0,"High":1,"Medium":2,"Low":3}.get(s,4))
            self.tree.insert("", "end", values=(ncu, tcu, TYPE_DISPLAY.get("COMM ERROR", "COMM ERROR"), sev, msg), tags=("comm",))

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
        return messagebox.askretrycancel(title, msg, parent=self.root)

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