# -*- coding: utf-8 -*-
import tkinter as tk
import webbrowser
from tkinter import ttk, filedialog, messagebox
import os, csv, glob, re, shutil, json
import pandas as pd
import threading, multiprocessing
from concurrent.futures import ProcessPoolExecutor, as_completed
import sys, time, gc

# PyInstaller / Windowed mode stream protection (prevents NoneType write crashes)
if sys.stdout is None:
    class DummyStream:
        def write(self, s): pass
        def flush(self): pass
    sys.stdout = DummyStream()
if sys.stderr is None:
    class DummyStream:
        def write(self, s): pass
        def flush(self): pass
    sys.stderr = DummyStream()
from datetime import datetime, timedelta
import calendar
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

import matplotlib
matplotlib.use("Agg")   # all plotting is off-screen, often from background threads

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
# Tolerances used to tell a legitimate wind-stow move apart from a real "SUDDEN JUMP"
# mechanical/data fault (see worker_health_check). WIND_STOW_TOL widens the
# [ANGLE_STOW, ANGLE_STOW_MAX] stow band to allow for a commanded target that isn't
# exactly 90 deg; WIND_TRACK_TOL is how far actual is allowed to lag its commanded
# target and still count as "following the command" rather than glitching.
WIND_STOW_TOL = 5.0
WIND_TRACK_TOL = 8.0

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

def get_resource_path(relative_path):
    """
    Trova il percorso assoluto della risorsa, compatibile con script Python
    e con bundle eseguibile PyInstaller (onefile / MEIPASS o cartella locale/rete).
    """
    candidates = []
    if hasattr(sys, '_MEIPASS'):
        candidates.append(os.path.join(sys._MEIPASS, relative_path))
    if getattr(sys, 'frozen', False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), relative_path))
    if '__file__' in globals():
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path))
    candidates.append(os.path.join(r'//S01/get/2025.01 Mazara 01 A2A/03 - REPORT/Report/09 Testing/07 - Tracker Suite', relative_path))
    candidates.append(os.path.abspath(relative_path))
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[0] if candidates else relative_path


class ToolTip:
    """
    Standard CustomTkinter & Tkinter tooltip annotation helper.
    Attaches to both parent container and child canvas/label for smooth hover effects.
    """
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self._id = None

        targets = [widget]
        if hasattr(widget, "_canvas") and widget._canvas:
            targets.append(widget._canvas)
        if hasattr(widget, "_text_label") and widget._text_label:
            targets.append(widget._text_label)

        for t in targets:
            t.bind("<Enter>", self._on_enter, add="+")
            t.bind("<Leave>", self._on_leave, add="+")
            t.bind("<Button-1>", self._on_leave, add="+")

    def _on_enter(self, event=None):
        if self._id:
            self.widget.after_cancel(self._id)
        self._id = self.widget.after(300, self._show)

    def _on_leave(self, event=None):
        if self._id:
            self.widget.after_cancel(self._id)
            self._id = None
        self._hide()

    def _show(self):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_pointerx() + 10
        y = self.widget.winfo_pointery() + 18
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        try:
            self.tip.attributes("-topmost", True)
        except Exception:
            pass

        lbl = tk.Label(self.tip, text=self.text, bg="#0F172A", fg="#F8FAFC",
                       font=("Segoe UI", 9), padx=10, pady=5,
                       highlightbackground="#38BDF8", highlightthickness=1,
                       relief="flat", justify="left")
        lbl.pack()

    def _hide(self):
        if self.tip:
            try:
                self.tip.destroy()
            except Exception:
                pass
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

    try:
        tag_cache = {}
        tag_re = re.compile(r"NCU_(\d+)_TCU_(\d+)\.TC0?(\d+)")
        acc = {}  # (ncu, tcu, tc, param, ts_iso) -> [sum, count]

        with open(infile, "r", encoding=detected_enc, errors="ignore") as in_f:
            for line in in_f:
                if "ngolo" in line or "NGOLO" in line:
                    parts = line.strip().split(";")
                    if len(parts) >= 6:
                        name_low = parts[1].lower()
                        if "angolo target" in name_low or "angolo attuale" in name_low:
                            param = parts[1]
                        else:
                            continue

                        try:
                            val = float(parts[2].replace(",", "."))
                        except (ValueError, TypeError):
                            continue
                        if val < 25.0 or val > 155.0:
                            continue

                        tag = parts[0]
                        meta = tag_cache.get(tag)
                        if meta is None:
                            m = tag_re.search(tag)
                            if m:
                                meta = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
                                tag_cache[tag] = meta
                            else:
                                continue

                        ts = parts[5].strip()
                        if len(ts) >= 16:
                            if "/" in ts[:10]:
                                d_part, m_part, y_part = ts[:10].split("/")
                                ts_iso = f"{y_part}-{m_part}-{d_part} {ts[11:16]}:00"
                            else:
                                ts_iso = f"{ts[:16]}:00"
                        else:
                            continue

                        key = (meta[0], meta[1], meta[2], param, ts_iso)
                        slot = acc.get(key)
                        if slot is None:
                            acc[key] = [val, 1]
                        else:
                            slot[0] += val
                            slot[1] += 1

        if not acc:
            return {"status": "ok", "worker": "extract", "df": pd.DataFrame(), "msg": f"OK:{filename}:0", "traceback": ""}

        records = []
        for (ncu, tcu, tc, param, ts_iso), (v_sum, v_count) in acc.items():
            records.append({
                "NCU": ncu,
                "TCU": tcu,
                "TC": tc,
                "Parametro": param,
                "Timestamp": ts_iso,
                "Valore": round(v_sum / v_count, 6)
            })

        mini = pd.DataFrame(records)
        del acc, records
        mini.sort_values(["NCU", "TCU", "TC", "Parametro", "Timestamp"], inplace=True)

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
        ncu_map = dict(zip(unique_tags, pd.to_numeric(extracted[0], errors="coerce")))
        tcu_map = dict(zip(unique_tags, pd.to_numeric(extracted[1], errors="coerce")))
        tc_map = dict(zip(unique_tags, pd.to_numeric(extracted[2], errors="coerce")))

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

        df = df.dropna(subset=["Timestamp", "Valore", "NCU", "TCU", "TC"]).copy()
        df["NCU"] = df["NCU"].astype(int)
        df["TCU"] = df["TCU"].astype(int)
        df["TC"] = df["TC"].astype(int)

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


# Complete verified mapping: (NCU, TCU) -> Tracker Number (1..370)
# Source: TRACKER CON NUMERI DI STRINGHE.xlsx / plant electrical layout
NCU_TCU_TO_TRACKER = {
    # --- NCU 1 ---
    (1, 1): 70, (1, 2): 72, (1, 3): 74, (1, 4): 76, (1, 5): 78, (1, 6): 80, (1, 7): 82,
    (1, 8): 84, (1, 9): 86, (1, 10): 88, (1, 11): 90, (1, 12): 92, (1, 13): 94, (1, 14): 96,
    (1, 15): 98, (1, 16): 100, (1, 17): 71, (1, 18): 73, (1, 19): 75, (1, 20): 77,
    (1, 21): 79, (1, 22): 81, (1, 23): 83, (1, 24): 85, (1, 25): 87, (1, 26): 89, (1, 27): 91,
    (1, 28): 93, (1, 29): 95, (1, 30): 97, (1, 31): 99, (1, 32): 101, (1, 33): 102,
    (1, 34): 103, (1, 35): 104, (1, 36): 105, (1, 37): 106, (1, 38): 107, (1, 39): 108,
    (1, 40): 109, (1, 41): 110, (1, 42): 111, (1, 43): 112, (1, 44): 113, (1, 45): 114,
    (1, 46): 115, (1, 47): 116, (1, 48): 117, (1, 49): 118, (1, 50): 119, (1, 51): 120,
    (1, 52): 121, (1, 53): 1, (1, 54): 2, (1, 55): 3, (1, 56): 4, (1, 57): 5, (1, 58): 6,
    (1, 59): 7, (1, 60): 8, (1, 61): 9, (1, 62): 10, (1, 63): 11, (1, 64): 12, (1, 65): 13,
    (1, 66): 14, (1, 67): 15, (1, 68): 17, (1, 69): 19, (1, 70): 21, (1, 71): 23, (1, 72): 25,
    (1, 73): 27, (1, 74): 29, (1, 75): 31, (1, 76): 33, (1, 77): 35, (1, 78): 37, (1, 79): 39,
    (1, 80): 41, (1, 81): 43, (1, 82): 44, (1, 83): 45, (1, 84): 46, (1, 85): 47, (1, 86): 48,
    (1, 87): 49, (1, 88): 50, (1, 89): 51, (1, 90): 52, (1, 91): 53, (1, 92): 54, (1, 93): 55,
    (1, 94): 56, (1, 95): 57, (1, 96): 58, (1, 97): 59, (1, 98): 60, (1, 99): 61,
    (1, 100): 62, (1, 101): 63, (1, 102): 64, (1, 103): 65, (1, 104): 66, (1, 105): 67,
    (1, 106): 68, (1, 107): 69, (1, 108): 16, (1, 109): 18, (1, 110): 20, (1, 111): 22,
    (1, 112): 24, (1, 113): 26, (1, 114): 28, (1, 115): 30, (1, 116): 32, (1, 117): 34,
    (1, 118): 36, (1, 119): 38, (1, 120): 40, (1, 121): 42,
    # --- NCU 2 ---
    (2, 1): 161, (2, 2): 162, (2, 3): 163, (2, 4): 164, (2, 5): 166, (2, 6): 168, (2, 7): 170,
    (2, 8): 172, (2, 9): 174, (2, 10): 176, (2, 11): 178, (2, 12): 180, (2, 13): 183,
    (2, 14): 186, (2, 15): 189, (2, 16): 192, (2, 17): 165, (2, 18): 167, (2, 19): 169,
    (2, 20): 171, (2, 21): 173, (2, 22): 175, (2, 23): 177, (2, 24): 179, (2, 25): 182,
    (2, 26): 185, (2, 27): 188, (2, 28): 191, (2, 29): 194, (2, 30): 197, (2, 31): 200,
    (2, 32): 203, (2, 33): 206, (2, 34): 209, (2, 35): 212, (2, 36): 215, (2, 37): 218,
    (2, 38): 221, (2, 39): 224, (2, 40): 227, (2, 41): 229, (2, 42): 231, (2, 43): 233,
    (2, 44): 235, (2, 45): 237, (2, 46): 239, (2, 47): 181, (2, 48): 184, (2, 49): 187,
    (2, 50): 190, (2, 51): 193, (2, 52): 196, (2, 53): 199, (2, 54): 202, (2, 55): 205,
    (2, 56): 208, (2, 57): 211, (2, 58): 214, (2, 59): 217, (2, 60): 220, (2, 61): 223,
    (2, 62): 226, (2, 63): 195, (2, 64): 198, (2, 65): 201, (2, 66): 204, (2, 67): 207,
    (2, 68): 210, (2, 69): 213, (2, 70): 216, (2, 71): 219, (2, 72): 222, (2, 73): 225,
    (2, 74): 228, (2, 75): 230, (2, 76): 232, (2, 77): 234, (2, 78): 236, (2, 79): 238,
    (2, 80): 240, (2, 81): 241, (2, 82): 242, (2, 83): 243, (2, 84): 122, (2, 85): 123,
    (2, 86): 124, (2, 87): 125, (2, 88): 127, (2, 89): 129, (2, 90): 131, (2, 91): 133,
    (2, 92): 135, (2, 93): 137, (2, 94): 139, (2, 95): 141, (2, 96): 143, (2, 97): 145,
    (2, 98): 147, (2, 99): 149, (2, 100): 151, (2, 101): 153, (2, 102): 155, (2, 103): 157,
    (2, 104): 159, (2, 105): 126, (2, 106): 128, (2, 107): 130, (2, 108): 132, (2, 109): 134,
    (2, 110): 136, (2, 111): 138, (2, 112): 140, (2, 113): 142, (2, 114): 144, (2, 115): 146,
    (2, 116): 148, (2, 117): 150, (2, 118): 152, (2, 119): 154, (2, 120): 156, (2, 121): 158,
    (2, 122): 160,
    # --- NCU 3 ---
    (3, 1): 244, (3, 2): 245, (3, 3): 246, (3, 4): 247, (3, 5): 248, (3, 6): 249, (3, 7): 250,
    (3, 8): 251, (3, 9): 252, (3, 10): 253, (3, 11): 254, (3, 12): 255, (3, 13): 256,
    (3, 14): 257, (3, 15): 258, (3, 16): 259, (3, 17): 260, (3, 18): 261, (3, 19): 262,
    (3, 20): 263, (3, 21): 264, (3, 22): 265, (3, 23): 267, (3, 24): 269, (3, 25): 271,
    (3, 26): 273, (3, 27): 275, (3, 28): 277, (3, 29): 279, (3, 30): 281, (3, 31): 283,
    (3, 32): 285, (3, 33): 287, (3, 34): 289, (3, 35): 291, (3, 36): 293, (3, 37): 295,
    (3, 38): 297, (3, 39): 299, (3, 40): 301, (3, 41): 266, (3, 42): 268, (3, 43): 270,
    (3, 44): 272, (3, 45): 274, (3, 46): 276, (3, 47): 278, (3, 48): 280, (3, 49): 282,
    (3, 50): 284, (3, 51): 286, (3, 52): 288, (3, 53): 290, (3, 54): 292, (3, 55): 294,
    (3, 56): 296, (3, 57): 298, (3, 58): 300, (3, 59): 302, (3, 60): 304, (3, 61): 306,
    (3, 62): 308, (3, 63): 310, (3, 64): 311, (3, 65): 303, (3, 66): 305, (3, 67): 307,
    (3, 68): 309, (3, 69): 312, (3, 70): 315, (3, 71): 318, (3, 72): 321, (3, 73): 324,
    (3, 74): 327, (3, 75): 330, (3, 76): 333, (3, 77): 335, (3, 78): 337, (3, 79): 339,
    (3, 80): 341, (3, 81): 343, (3, 82): 344, (3, 83): 345, (3, 84): 346, (3, 85): 347,
    (3, 86): 348, (3, 87): 349, (3, 88): 313, (3, 89): 316, (3, 90): 319, (3, 91): 322,
    (3, 92): 325, (3, 93): 328, (3, 94): 331, (3, 95): 334, (3, 96): 336, (3, 97): 338,
    (3, 98): 340, (3, 99): 342, (3, 100): 314, (3, 101): 317, (3, 102): 320, (3, 103): 323,
    (3, 104): 326, (3, 105): 329, (3, 106): 332, (3, 107): 350, (3, 108): 351, (3, 109): 352,
    (3, 110): 353, (3, 111): 354, (3, 112): 355, (3, 113): 356, (3, 114): 357, (3, 115): 358,
    (3, 116): 359, (3, 117): 360, (3, 118): 361, (3, 119): 362, (3, 120): 363, (3, 121): 364,
    (3, 122): 365, (3, 123): 366, (3, 124): 367, (3, 125): 368, (3, 126): 369, (3, 127): 370,
}

TRACKER_TO_NCU_TCU = {trk: pair for pair, trk in NCU_TCU_TO_TRACKER.items()}

def get_tracker_number(ncu: int, tcu: int) -> int:
    """Return the official plant Tracker number (1..370) from NCU and TCU.
    Source: Plant electrical layout (TRACKER CON NUMERI DI STRINGHE.xlsx).
    """
    try:
        n = int(ncu)
        t = int(tcu)
        return NCU_TCU_TO_TRACKER.get((n, t), t)
    except (ValueError, TypeError):
        return tcu


def worker_plot_file(args):
    import matplotlib.pyplot as plt
    matplotlib.use('Agg')
    if len(args) == 5:
        ncu, tcu, data_dict, out_path, force_overwrite = args
    else:
        ncu, tcu, data_dict, out_path = args
        force_overwrite = False
    try:
        # Reuse existing image if already processed and present on disk unless force_overwrite
        if not force_overwrite and os.path.isfile(out_path) and os.path.getsize(out_path) > 1024:
            return {"status": "ok", "worker": "plot", "msg": "Exists", "traceback": ""}

        df = pd.DataFrame(data_dict)
        df["Timestamp"] = pd.to_datetime(df["Timestamp"])
        target = df[df["TC"] == 4].sort_values("Timestamp")
        actual = df[df["TC"] == 5].sort_values("Timestamp")
        if target.empty and actual.empty:
            return {"status": "error", "worker": "plot", "msg": "Empty",
                    "traceback": "No data for plot"}
        fig, ax = plt.subplots(figsize=(10, 6))
        if not target.empty:
            ax.plot(target["Timestamp"], target["Valore"], label="Target", color="#4F86F7", lw=1.1)
        if not actual.empty:
            ax.plot(actual["Timestamp"], actual["Valore"], label="Actual", color="#FA6256", lw=1.1)
        tracker_no = get_tracker_number(ncu, tcu)
        ax.set_title(f"Tracker {tracker_no} - NCU {int(ncu)} - TCU {int(tcu)}", fontsize=11)
        ax.set_ylabel("Angle (deg)", fontsize=10)
        ax.set_ylim(20, 160)
        ax.grid(True, alpha=0.3)
        ax.legend(loc="upper right", fontsize=9)
        
        if not actual.empty:
            valid = actual[(actual["Valore"] >= 20.0) & (actual["Valore"] <= 160.0)].sort_values("Timestamp")
            if not valid.empty:
                min_row = valid.loc[valid["Valore"].idxmin()]
                max_row = valid.loc[valid["Valore"].idxmax()]
                min_val, min_time = min_row["Valore"], min_row["Timestamp"].strftime("%H:%M")
                max_val, max_time = max_row["Valore"], max_row["Timestamp"].strftime("%H:%M")
                avg_val = valid["Valore"].mean()

                # Morning baseline stow angle (median of 01:00-05:00)
                night_morning = valid[(valid["Timestamp"].dt.hour >= 1) & (valid["Timestamp"].dt.hour <= 5)]
                base_morning = night_morning["Valore"].median() if not night_morning.empty else valid["Valore"].iloc[0]

                # Evening baseline stow angle (median of 21:00-23:00)
                night_evening = valid[(valid["Timestamp"].dt.hour >= 21) & (valid["Timestamp"].dt.hour <= 23)]
                base_evening = night_evening["Valore"].median() if not night_evening.empty else valid["Valore"].iloc[-1]

                daytime = valid[(valid["Timestamp"].dt.hour >= 5) & (valid["Timestamp"].dt.hour <= 21)]
                morning_mov = daytime[(daytime["Timestamp"].dt.hour <= 12) & ((daytime["Valore"] - base_morning).abs() >= 1.0)]
                start_time = morning_mov["Timestamp"].iloc[0].strftime("%H:%M") if not morning_mov.empty else "--:--"

                evening_mov = daytime[(daytime["Timestamp"].dt.hour >= 16) & ((daytime["Valore"] - base_evening).abs() >= 1.0)]
                end_time = evening_mov["Timestamp"].iloc[-1].strftime("%H:%M") if not evening_mov.empty else "--:--"

                stats_text = (
                    f"Start: {start_time} | End: {end_time}\n"
                    f"Min: {min_val:.1f}\u00b0 ({min_time}) | Max: {max_val:.1f}\u00b0 ({max_time}) | Avg: {avg_val:.1f}\u00b0"
                )
            else:
                stats_text = f"Min: {actual['Valore'].min():.1f}\u00b0 | Max: {actual['Valore'].max():.1f}\u00b0 | Avg: {actual['Valore'].mean():.1f}\u00b0"

            ax.text(0.02, 0.03, stats_text, transform=ax.transAxes, fontsize=9,
                    verticalalignment='bottom',
                    bbox=dict(boxstyle="round,pad=0.4", facecolor='white', alpha=0.90, edgecolor='#cbd5e1'))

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
    from matplotlib.lines import Line2D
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
            fig, ax = plt.subplots(figsize=(16, 5))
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

            # Explicit legend explaining NCU colors (no threshold line on image)
            if len(ncus) > 1:
                legend_elements = [
                    Line2D([0], [0], color=plt.cm.Blues(0.75), lw=2.5, label="NCU 1"),
                    Line2D([0], [0], color=plt.cm.Greens(0.75), lw=2.5, label="NCU 2"),
                    Line2D([0], [0], color=plt.cm.Reds(0.75), lw=2.5, label="NCU 3")
                ]
                ax.legend(handles=legend_elements, loc="upper right", fontsize=9, framealpha=0.9, facecolor="#ffffff", edgecolor="#cbd5e1")
            else:
                ncu_num = ncus[0]
                cmap = colors.get(ncu_num, plt.cm.Blues)
                legend_elements = [
                    Line2D([0], [0], color=cmap(0.75), lw=2.5, label=f"NCU {ncu_num}")
                ]
                ax.legend(handles=legend_elements, loc="upper right", fontsize=9, framealpha=0.9, facecolor="#ffffff", edgecolor="#cbd5e1")

            ax.set_title(title, fontsize=11)
            ax.set_ylabel("Angle (deg)", fontsize=10)
            ax.grid(True, alpha=0.3)
            fig.tight_layout()
            fig.savefig(fname, dpi=500)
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
            actual_valid = actual_valid.reset_index(drop=True)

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
                cur_tgt = aligned_pair["target"]
                prev_tgt = aligned_pair["target"].shift(1)

                # A big actual-angle jump is a legitimate wind-stow move (not a fault) when the
                # SCADA target commands a stow at either end of the jump AND the actual reading is
                # actually tracking that commanded target closely - i.e. the tracker did what it was
                # told, it didn't glitch. (Requiring "both actual and target already sit within
                # 2 deg of 90 on both sides of the jump" - the old logic - can never coexist with
                # diff_series > 15: two values both within 2 deg of 90 differ by at most ~4 deg, so
                # that check could never actually suppress anything. This checks actual-vs-target
                # deviation instead, which is what actually distinguishes a commanded stow move
                # from a real fault.)
                near_stow_cur = (cur_tgt >= ANGLE_STOW - WIND_STOW_TOL) & (cur_tgt <= ANGLE_STOW_MAX + WIND_STOW_TOL)
                near_stow_prev = (prev_tgt >= ANGLE_STOW - WIND_STOW_TOL) & (prev_tgt <= ANGLE_STOW_MAX + WIND_STOW_TOL)
                tracking_cmd = (cur_act - cur_tgt).abs() < WIND_TRACK_TOL
                wind_jumps = (tracking_cmd & (near_stow_cur | near_stow_prev)).fillna(False)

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

                            # Note: daylight is guaranteed non-empty (len > 15), so is_night_stuck
                            # suppression currently never triggers by construction.
                            all_daylight = actual_valid[(actual_valid["Timestamp"] >= sr) & (actual_valid["Timestamp"] <= ss)]
                            is_night_stuck = (len(all_daylight) == 0)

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

            def _pdf_sort_key(p):
                m = re.search(r"TX_(\d+)_TCU_(\d+)", os.path.basename(p))
                if m:
                    _n, _t = int(m.group(1)), int(m.group(2))
                    return (get_tracker_number(_n, _t), _n, _t)
                return (9999, 999, 999)

            img_files = sorted(glob.glob(os.path.join(plots_dir, "TX_*.png")), key=_pdf_sort_key)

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
                        tracker_no = get_tracker_number(ncu, tcu)
                        ax.set_title(f"Tracker {tracker_no} - NCU {int(ncu)} - TCU {int(tcu)}")
                        ax.grid(True)
                        ax.legend(loc="upper right")
                    pdf.savefig(fig, dpi=600, bbox_inches='tight')
                    plt.close(fig)

        del df
        gc.collect()
        return f"Random PDF saved to:\n{output_pdf}"
    except Exception as e:
        return f"Error: {e}"


def worker_generate_multiday_plots(base, start_date, end_date, selected_ncus, output_dir, target_ncu=None, target_tcu=None):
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
        if target_ncu is not None:
            tcu_data = combined[(combined["NCU"] == target_ncu) & (combined["TCU"] == target_tcu) & (combined["TC"].isin([4, 5]))]
            ncu = target_ncu
        else:
            tcu_data = combined[(combined["TCU"] == target_tcu) & (combined["TC"].isin([4, 5]))]
            ncu = int(tcu_data["NCU"].iloc[0]) if not tcu_data.empty else 1

        if tcu_data.empty:
            loc_str = f"NCU {target_ncu} - TCU {target_tcu}" if target_ncu is not None else f"TCU {target_tcu}"
            return f"No data for {loc_str} in the selected range."

        fig, ax = plt.subplots(figsize=(15, 5))
        for tc_val, lbl, color in [(4, "Target", "#4F86F7"), (5, "Actual", "#FA6256")]:
            subset = tcu_data[tcu_data["TC"] == tc_val].sort_values("Timestamp")
            if not subset.empty:
                ax.plot(subset["Timestamp"], subset["Valore"], lw=1.2, alpha=0.9, label=lbl, color=color)

        act = tcu_data[tcu_data["TC"] == 5]["Valore"]
        if act.empty:
            act = tcu_data["Valore"]   # fallback so the box never errors
        t_min, t_max, t_avg, dev = act.min(), act.max(), act.mean(), act.std()

        tracker_no = get_tracker_number(ncu, target_tcu)
        ax.set_title(f"Tracker {tracker_no} - NCU {ncu} - TCU {target_tcu} - Multi-day ({start_date} to {end_date})", fontsize=11, fontweight="normal")
        ax.set_ylabel("Angle (deg)", fontsize=10)
        ax.set_ylim(20, 160)
        ax.legend(loc="upper right", fontsize=9, framealpha=0.9)
        ax.grid(True, alpha=0.3, linestyle="--")

        stats_text = f"Min: {t_min:.1f}\u00b0 | Max: {t_max:.1f}\u00b0 | Avg: {t_avg:.1f}\u00b0 | StdDev: {dev:.1f}\u00b0"
        ax.text(0.02, 0.04, stats_text, transform=ax.transAxes, fontsize=8.5,
                verticalalignment="bottom", horizontalalignment="left",
                bbox=dict(boxstyle="round,pad=0.4", facecolor="white", edgecolor="#cbd5e1", alpha=0.92))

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
            ax.set_title(f"NCU {ncu} - Multi-day Overview ({start_date} to {end_date})", fontsize=11, fontweight="normal")
            ax.set_ylabel("Angle (deg)", fontsize=10)
            ax.set_ylim(20, 160)
            ax.grid(True, alpha=0.3, linestyle="--")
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
                if n:
                    _n, _t = int(n.group(1)), int(n.group(2))
                    return (get_tracker_number(_n, _t), _n, _t)
                return (9999, 999, 999)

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


def verify_day_original_files(base, date_str):
    """
    Verifica che per date_str (formato YYYY-MM-DD):
    1. La cartella esista in 01_Original_files/{YYYY}/{MM}/{date_str}
    2. Esistano esattamente 24 file orari per le ore 00..23 (formato DD_MM_YYYY_H1_H2.csv/.txt)
    3. Ciascun file esista, sia accessibile e abbia dimensione > 0 byte
    4. Verifica lo stato di avanzamento delle 4 fasi della pipeline.
    """
    y, m, d = date_str[:4], date_str[5:7], date_str[8:10]
    day_dir = os.path.join(base, "01_Original_files", y, m, date_str)

    res = {
        "date": date_str,
        "folder_exists": os.path.isdir(day_dir),
        "files_count": 0,
        "valid_hours": [],
        "missing_hours": list(range(24)),
        "total_mb": 0.0,
        "invalid_files": [],
        "is_24h_valid": False,
        "status_orig": "ASSENTE",
        "pipeline_status": "DA ELABORARE",
        "details": ""
    }

    if not res["folder_exists"]:
        res["status_orig"] = "ASSENTE"
        res["details"] = "Cartella non presente in 01_Original_files"
        return res

    files = glob.glob(os.path.join(day_dir, "*.csv")) + glob.glob(os.path.join(day_dir, "*.txt"))
    res["files_count"] = len(files)

    hour_map = {}
    tot_bytes = 0
    for fp in files:
        fn = os.path.basename(fp)
        try:
            sz = os.path.getsize(fp)
        except Exception:
            sz = 0
        tot_bytes += sz
        m_hour = re.search(r"(\d{2})_(\d{2})_(\d{4})_(\d{2})_(\d{2})", fn)
        if m_hour and sz > 0:
            h1 = int(m_hour.group(4))
            hour_map[h1] = fn
        elif sz == 0:
            res["invalid_files"].append(f"{fn} (0 byte)")
        else:
            # Fallback scan line for timestamp if naming differs
            for enc in ["utf-8-sig", "utf-16", "latin1"]:
                try:
                    with open(fp, "r", encoding=enc, errors="ignore") as fh:
                        line = fh.readline()
                        hit = re.search(r"\d{2}/\d{2}/\d{4}\s+(\d{2}):", line)
                        if hit:
                            h1 = int(hit.group(1))
                            hour_map[h1] = fn
                            break
                    break
                except Exception:
                    continue

    res["total_mb"] = round(tot_bytes / (1024 * 1024), 2)
    found_hours = sorted(hour_map.keys())
    missing_hours = sorted(set(range(24)) - set(found_hours))
    res["valid_hours"] = found_hours
    res["missing_hours"] = missing_hours

    if len(found_hours) == 24 and not res["invalid_files"]:
        res["is_24h_valid"] = True
        res["status_orig"] = "VALIDO 24H"
        res["details"] = "24/24 ore presenti e integre"
    else:
        res["is_24h_valid"] = False
        res["status_orig"] = f"INCOMPLETO ({len(found_hours)}/24h)"
        if missing_hours:
            res["details"] = f"Ore mancanti: {missing_hours}"
        else:
            res["details"] = f"File non validi: {res['invalid_files']}"

    # Pipeline output check
    merged_fp = os.path.join(base, "03_Merged_files", y, m, f"{date_str}_1min_merged.csv")
    plots_dp = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, "each_tracker_plots")
    ov_img = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, f"NCU_TCU_{date_str}_ALL.png")

    n_plots = len(glob.glob(os.path.join(plots_dp, "TX_*.png"))) if os.path.isdir(plots_dp) else 0
    has_merged = os.path.isfile(merged_fp)
    has_overview = os.path.isfile(ov_img)

    if has_merged and has_overview and n_plots >= 360:
        res["pipeline_status"] = "COMPLETATO"
    elif has_merged or n_plots > 0:
        res["pipeline_status"] = f"PARZIALE ({n_plots}/370)"
    else:
        res["pipeline_status"] = "DA ELABORARE"

    return res


def verify_month_original_files(base, year_str, month_str):
    """
    Scansiona tutti i giorni del mese per year_str e month_str.
    Restituisce (records, summary).
    """
    y_int = int(year_str)
    m_int = int(month_str)
    _, num_days = calendar.monthrange(y_int, m_int)

    month_dir = os.path.join(base, "01_Original_files", year_str, month_str)
    existing_dirs = set(os.listdir(month_dir)) if os.path.isdir(month_dir) else set()

    records = []
    summary = {
        "total_calendar_days": num_days,
        "days_found": len(existing_dirs),
        "valid_24h_days": 0,
        "incomplete_days": 0,
        "absent_days": 0,
        "already_completed": 0,
        "missing_to_process": 0
    }

    for d in range(1, num_days + 1):
        date_str = f"{year_str}-{month_str}-{d:02d}"
        if date_str in existing_dirs:
            rec = verify_day_original_files(base, date_str)
            records.append(rec)
            if rec["is_24h_valid"]:
                summary["valid_24h_days"] += 1
                if rec["pipeline_status"] == "COMPLETATO":
                    summary["already_completed"] += 1
                else:
                    summary["missing_to_process"] += 1
            else:
                summary["incomplete_days"] += 1
        else:
            rec = {
                "date": date_str,
                "folder_exists": False,
                "files_count": 0,
                "valid_hours": [],
                "missing_hours": list(range(24)),
                "total_mb": 0.0,
                "invalid_files": [],
                "is_24h_valid": False,
                "status_orig": "ASSENTE",
                "pipeline_status": "NON PRESENTE",
                "details": "Nessuna cartella in 01_Original_files"
            }
            records.append(rec)
            summary["absent_days"] += 1

    return records, summary


def save_month_verification_record(base, year_str, month_str, records, summary):
    """
    Salva il registro di audit della verifica mensile sia in formato CSV che JSON.
    Viene archiviato in 01_Original_files/{year_str}/{month_str}/
    """
    out_dir = os.path.join(base, "01_Original_files", year_str, month_str)
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        out_dir = os.getcwd()

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    csv_path = os.path.join(out_dir, f"registro_verifica_{year_str}_{month_str}.csv")
    json_path = os.path.join(out_dir, f"registro_verifica_{year_str}_{month_str}.json")

    # CSV export
    try:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow([
                "Data", "Ore_Presenti", "Stato_24H", "Ore_Mancanti",
                "File_Trovati", "Dimensione_MB", "Stato_Pipeline",
                "Dettagli", "Timestamp_Verifica"
            ])
            for r in records:
                hours_str = f"{len(r.get('valid_hours', []))}/24"
                missing_str = str(r.get("missing_hours", [])) if r.get("missing_hours") else "Nessuna"
                writer.writerow([
                    r.get("date", ""),
                    hours_str,
                    r.get("status_orig", ""),
                    missing_str,
                    r.get("files_count", 0),
                    r.get("total_mb", 0.0),
                    r.get("pipeline_status", ""),
                    r.get("details", ""),
                    timestamp
                ])
        print(f"[AUDIT] Registro CSV salvato: {csv_path}")
    except Exception as e:
        print(f"[AUDIT] Errore salvataggio CSV: {e}")

    # JSON export
    try:
        data = {
            "timestamp": timestamp,
            "base_path": base,
            "year": year_str,
            "month": month_str,
            "summary": summary,
            "records": records
        }
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"[AUDIT] Registro JSON salvato: {json_path}")
    except Exception as e:
        print(f"[AUDIT] Errore salvataggio JSON: {e}")

    return csv_path, json_path



# ==============================================================================
# CALENDAR POPUP & HELPERS
# ==============================================================================


def validate_merged_file(csv_path, expected_date):
    """
    Verifica che il file CSV unito esista, abbia le colonne necessarie e contenga
    la data attesa. Supporta sia YYYY-MM-DD che DD/MM/YYYY.
    """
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
# MODERN CUSTOMTKINTER GUI REDESIGN
# ==============================================================================
try:
    import customtkinter as ctk
except ImportError:
    print("ERROR: customtkinter is required. Install it with: pip install customtkinter")
    sys.exit(1)

class ModernCalendarPopup(ctk.CTkToplevel):
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_HV = "#1D4ED8"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"

    MONTH_NAMES = [
        "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno",
        "Luglio", "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"
    ]
    DAY_NAMES = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]

    def __init__(self, parent, initial_year, initial_month, initial_day, callback):
        super().__init__(parent)
        self.title("Seleziona Data")
        self.callback = callback
        
        try:
            self.year = int(initial_year)
            self.month = int(initial_month)
            self.selected_day = int(initial_day)
        except Exception:
            today = datetime.now()
            self.year, self.month, self.selected_day = today.year, today.month, today.day
        
        w, h = 330, 390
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
        self.configure(fg_color=self.CLR_BG)

        # Header with Month / Year Navigation
        hdr = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=10)
        hdr.pack(fill="x", padx=12, pady=(12, 6))

        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        b_py = ctk.CTkButton(hdr, text="<<", width=28, height=28, fg_color="#334155", hover_color="#475569",
                             command=self._prev_year)
        b_py.pack(side="left", padx=(8, 2), pady=6)
        ToolTip(b_py, "Anno precedente")

        b_pm = ctk.CTkButton(hdr, text="<", width=28, height=28, fg_color="#334155", hover_color="#475569",
                             command=self._prev_month)
        b_pm.pack(side="left", padx=(0, 6), pady=6)
        ToolTip(b_pm, "Mese precedente")

        self.lbl_month_year = ctk.CTkLabel(hdr, text="", font=ctk.CTkFont(size=14, weight="bold"),
                                           text_color=self.CLR_TEXT)
        self.lbl_month_year.pack(side="left", expand=True, pady=6)

        b_ny = ctk.CTkButton(hdr, text=">>", width=28, height=28, fg_color="#334155", hover_color="#475569",
                             command=self._next_year)
        b_ny.pack(side="right", padx=(6, 0), pady=6)
        ToolTip(b_ny, "Anno successivo")

        b_nm = ctk.CTkButton(hdr, text=">", width=28, height=28, fg_color="#334155", hover_color="#475569",
                             command=self._next_month)
        b_nm.pack(side="right", padx=(2, 8), pady=6)
        ToolTip(b_nm, "Mese successivo")

        # Calendar Body
        self.body_frame = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=10)
        self.body_frame.pack(fill="both", expand=True, padx=12, pady=6)

        # Days of week header
        dow_frame = ctk.CTkFrame(self.body_frame, fg_color="transparent")
        dow_frame.pack(fill="x", padx=6, pady=(8, 4))
        for d in self.DAY_NAMES:
            color = "#38BDF8" if d in ["Sab", "Dom"] else self.CLR_TEXT_MUTED
            ctk.CTkLabel(dow_frame, text=d, font=ctk.CTkFont(size=11, weight="bold"),
                         text_color=color, width=40).pack(side="left", expand=True)

        # Days grid container
        self.grid_container = ctk.CTkFrame(self.body_frame, fg_color="transparent")
        self.grid_container.pack(fill="both", expand=True, padx=6, pady=(0, 8))

        # Bottom Action Bar
        action_bar = ctk.CTkFrame(self, fg_color="transparent")
        action_bar.pack(fill="x", padx=12, pady=(4, 12))

        b_today = ctk.CTkButton(action_bar, text="Oggi", width=65, height=30, fg_color="#1E293B",
                                border_width=1, border_color="#334155", hover_color="#334155",
                                command=self._set_today)
        b_today.pack(side="left")
        ToolTip(b_today, "Seleziona la data odierna")

        b_cancel = ctk.CTkButton(action_bar, text="Annulla", width=75, height=30, fg_color="#334155",
                                 hover_color="#475569", command=self.destroy)
        b_cancel.pack(side="right", padx=(6, 0))
        ToolTip(b_cancel, "Chiudi senza salvare")

        b_conf = ctk.CTkButton(action_bar, text="Conferma", width=85, height=30, fg_color=self.CLR_PRIMARY,
                               hover_color=self.CLR_PRIMARY_HV, font=ctk.CTkFont(weight="bold"),
                               command=self._confirm)
        b_conf.pack(side="right")
        ToolTip(b_conf, "Conferma la data selezionata")

        self._render_calendar()
        self.grab_set()

    def _render_calendar(self):
        for widget in self.grid_container.winfo_children():
            widget.destroy()

        month_name = self.MONTH_NAMES[self.month - 1]
        self.lbl_month_year.configure(text=f"{month_name} {self.year}")

        today = datetime.now()
        cal = calendar.monthcalendar(self.year, self.month)

        for r_idx, week in enumerate(cal):
            row_frame = ctk.CTkFrame(self.grid_container, fg_color="transparent")
            row_frame.pack(fill="x", pady=1)
            for c_idx, day in enumerate(week):
                if day == 0:
                    ctk.CTkLabel(row_frame, text="", width=38, height=30).pack(side="left", expand=True, padx=1)
                else:
                    is_selected = (day == self.selected_day)
                    is_today = (self.year == today.year and self.month == today.month and day == today.day)
                    
                    if is_selected:
                        btn_fg = self.CLR_PRIMARY
                        txt_color = "#FFFFFF"
                        font = ctk.CTkFont(size=11, weight="bold")
                    elif is_today:
                        btn_fg = "#0F172A"
                        txt_color = "#38BDF8"
                        font = ctk.CTkFont(size=11, weight="bold")
                    else:
                        btn_fg = "transparent"
                        txt_color = self.CLR_TEXT
                        font = ctk.CTkFont(size=11)

                    btn = ctk.CTkButton(
                        row_frame, text=str(day), width=38, height=30, corner_radius=6,
                        fg_color=btn_fg, hover_color="#334155" if not is_selected else self.CLR_PRIMARY_HV,
                        text_color=txt_color, font=font,
                        command=lambda d=day: self._on_day_click(d)
                    )
                    btn.pack(side="left", expand=True, padx=1)

    def _on_day_click(self, day):
        self.selected_day = day
        self._render_calendar()

    def _prev_month(self):
        if self.month == 1:
            self.month = 12
            self.year -= 1
        else:
            self.month -= 1
        self._clamp_day()
        self._render_calendar()

    def _next_month(self):
        if self.month == 12:
            self.month = 1
            self.year += 1
        else:
            self.month += 1
        self._clamp_day()
        self._render_calendar()

    def _prev_year(self):
        self.year -= 1
        self._clamp_day()
        self._render_calendar()

    def _next_year(self):
        self.year += 1
        self._clamp_day()
        self._render_calendar()

    def _clamp_day(self):
        max_d = calendar.monthrange(self.year, self.month)[1]
        if self.selected_day > max_d:
            self.selected_day = max_d

    def _set_today(self):
        now = datetime.now()
        self.year = now.year
        self.month = now.month
        self.selected_day = now.day
        self._render_calendar()

    def _confirm(self):
        date_str = f"{self.year:04d}-{self.month:02d}-{self.selected_day:02d}"
        if self.callback:
            self.callback(date_str)
        self.destroy()



# ==============================================================================
# SELECTIVE PIPELINE & .BACKUP HELPERS (v3.3)
# ==============================================================================

def check_phase_existing_files(base: str, date_str: str, phase_num: int) -> bool:
    """Verifica se per la data specificata esistono già file di output per phase_num."""
    if not base or not date_str:
        return False
    y, m = date_str[:4], date_str[5:7]
    try:
        if phase_num == 1:
            out_d = os.path.join(base, "02_DownSampled_Files", y, m, date_str)
            return os.path.isdir(out_d) and len(glob.glob(os.path.join(out_d, "*.csv"))) > 0
        elif phase_num == 2:
            out_file = os.path.join(base, "03_Merged_files", y, m, f"{date_str}_1min_merged.csv")
            return os.path.isfile(out_file) and os.path.getsize(out_file) > 100
        elif phase_num == 3:
            out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str)
            return os.path.isdir(out_d) and len(glob.glob(os.path.join(out_d, f"NCU_TCU_{date_str}_*.png"))) > 0
        elif phase_num == 4:
            plots_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, "each_tracker_plots")
            return os.path.isdir(plots_d) and len(glob.glob(os.path.join(plots_d, "TX_*.png"))) > 0
        elif phase_num == 5:
            audit_file = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, f"health_check_{date_str}.csv")
            return os.path.isfile(audit_file)
    except Exception:
        pass
    return False


def backup_phase_existing_files(base: str, date_str: str, phase_num: int) -> str:
    """
    Sposta i contenuti esistenti della fase specificata in una cartella '.backup',
    mantenendo la stessa convenzione di nomi per consentire all'utente di ritrovarli.
    Ritorna il percorso di destinazione del backup o stringa vuota.
    """
    if not base or not date_str:
        return ""
    y, m = date_str[:4], date_str[5:7]
    try:
        if phase_num == 1:
            out_d = os.path.join(base, "02_DownSampled_Files", y, m, date_str)
            if os.path.isdir(out_d) and len(glob.glob(os.path.join(out_d, "*.csv"))) > 0:
                backup_root = os.path.join(base, "02_DownSampled_Files", y, m, ".backup")
                backup_target = os.path.join(backup_root, date_str)
                os.makedirs(backup_root, exist_ok=True)
                if os.path.exists(backup_target):
                    shutil.rmtree(backup_target, ignore_errors=True)
                shutil.move(out_d, backup_target)
                os.makedirs(out_d, exist_ok=True)
                return backup_target

        elif phase_num == 2:
            out_file = os.path.join(base, "03_Merged_files", y, m, f"{date_str}_1min_merged.csv")
            if os.path.isfile(out_file):
                backup_root = os.path.join(base, "03_Merged_files", y, m, ".backup")
                backup_target = os.path.join(backup_root, f"{date_str}_1min_merged.csv")
                os.makedirs(backup_root, exist_ok=True)
                if os.path.exists(backup_target):
                    try: os.remove(backup_target)
                    except Exception: pass
                shutil.move(out_file, backup_target)
                return backup_target

        elif phase_num == 3:
            out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str)
            if os.path.isdir(out_d):
                overview_files = glob.glob(os.path.join(out_d, f"NCU_TCU_{date_str}_*"))
                if overview_files:
                    backup_target = os.path.join(base, "04_Tracker_plots_angles", y, m, ".backup", date_str)
                    os.makedirs(backup_target, exist_ok=True)
                    for f in overview_files:
                        dst = os.path.join(backup_target, os.path.basename(f))
                        if os.path.exists(dst):
                            try: os.remove(dst)
                            except Exception: pass
                        shutil.move(f, dst)
                    return backup_target

        elif phase_num == 4:
            plots_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, "each_tracker_plots")
            if os.path.isdir(plots_d) and len(glob.glob(os.path.join(plots_d, "TX_*.png"))) > 0:
                backup_root = os.path.join(base, "04_Tracker_plots_angles", y, m, ".backup", date_str)
                backup_target = os.path.join(backup_root, "each_tracker_plots")
                os.makedirs(backup_root, exist_ok=True)
                if os.path.exists(backup_target):
                    shutil.rmtree(backup_target, ignore_errors=True)
                shutil.move(plots_d, backup_target)
                os.makedirs(plots_d, exist_ok=True)
                return backup_target

        elif phase_num == 5:
            audit_file = os.path.join(base, "04_Tracker_plots_angles", y, m, date_str, f"health_check_{date_str}.csv")
            if os.path.isfile(audit_file):
                backup_root = os.path.join(base, "04_Tracker_plots_angles", y, m, ".backup", date_str)
                backup_target = os.path.join(backup_root, f"health_check_{date_str}.csv")
                os.makedirs(backup_root, exist_ok=True)
                if os.path.exists(backup_target):
                    try: os.remove(backup_target)
                    except Exception: pass
                shutil.move(audit_file, backup_target)
                return backup_target
    except Exception as e:
        print(f"[BACKUP] Avviso: impossibile completare backup fase {phase_num} per {date_str}: {e}")
    return ""


class AskReplaceOrBackupDialog(ctk.CTkToplevel):
    """
    Finestra modale che chiede UNA SOLA VOLTA all'utente se sostituire (sovrascrivere)
    i file vecchi o spostarli in una cartella '.backup' prima di rigenerarli.
    """
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"
    CLR_PRIMARY = "#2563EB"
    CLR_WARNING = "#F59E0B"
    CLR_SUCCESS = "#10B981"

    def __init__(self, parent, conflict_count, date_range_str, phase_names):
        super().__init__(parent)
        self.title("File Esistenti Rilevati - Sostituisci o Backup")
        self.result = None  # "replace", "backup", or None (cancel)

        w, h = 640, 490
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.minsize(580, 440)
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=self.CLR_BG)

        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try: self.iconbitmap(ico_path)
            except Exception: pass

        pad = ctk.CTkFrame(self, fg_color="transparent")
        pad.pack(fill="both", expand=True, padx=20, pady=16)

        # Header with warning badge
        hdr = ctk.CTkFrame(pad, fg_color=self.CLR_CARD, corner_radius=10)
        hdr.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(hdr, text="⚠️  FILE ESISTENTI RILEVATI NELL'INTERVALLO",
                     font=ctk.CTkFont(size=14, weight="bold"), text_color=self.CLR_WARNING).pack(anchor="w", padx=16, pady=(12, 4))
        
        info_txt = (f"Intervallo Date: {date_range_str}\n"
                    f"Rilevati output già generati per {conflict_count} combinazioni data/fase ({', '.join(phase_names)}).\n\n"
                    f"Come desideri procedere prima della nuova elaborazione?")
        ctk.CTkLabel(hdr, text=info_txt, font=ctk.CTkFont(size=11),
                     text_color=self.CLR_TEXT, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        # Option 1: Sostituisci
        opt1_box = ctk.CTkFrame(pad, fg_color=self.CLR_CARD, corner_radius=10, border_width=1, border_color="#334155")
        opt1_box.pack(fill="x", pady=(0, 8))
        opt1_inner = ctk.CTkFrame(opt1_box, fg_color="transparent")
        opt1_inner.pack(fill="x", padx=14, pady=10)
        ctk.CTkLabel(opt1_inner, text="OPZIONE 1: SOSTITUISCI (SOVRASCRIVI)",
                     font=ctk.CTkFont(size=11, weight="bold"), text_color="#38BDF8").pack(anchor="w")
        ctk.CTkLabel(opt1_inner, text="Sovrascrive i vecchi file direttamente con i nuovi risultati generati.",
                     font=ctk.CTkFont(size=10), text_color=self.CLR_TEXT_MUTED).pack(anchor="w", pady=(1, 6))
        btn_opt1 = ctk.CTkButton(opt1_inner, text="Sostituisci File Vecchi", height=32,
                                 fg_color=self.CLR_PRIMARY, hover_color="#1D4ED8",
                                 font=ctk.CTkFont(size=11, weight="bold"),
                                 command=self._on_replace)
        btn_opt1.pack(anchor="w")

        # Option 2: Sposta in .backup
        opt2_box = ctk.CTkFrame(pad, fg_color=self.CLR_CARD, corner_radius=10, border_width=1, border_color="#334155")
        opt2_box.pack(fill="x", pady=(0, 12))
        opt2_inner = ctk.CTkFrame(opt2_box, fg_color="transparent")
        opt2_inner.pack(fill="x", padx=14, pady=10)
        ctk.CTkLabel(opt2_inner, text="OPZIONE 2: SPOSTA IN .BACKUP (PRESERVA)",
                     font=ctk.CTkFont(size=11, weight="bold"), text_color=self.CLR_SUCCESS).pack(anchor="w")
        ctk.CTkLabel(opt2_inner, text="Crea la cartella .backup e vi sposta i contenuti esistenti prima della nuova esecuzione,\nmantenendo la stessa convenzione di nomi per consentirti di ritrovarli facilmente.",
                     font=ctk.CTkFont(size=10), text_color=self.CLR_TEXT_MUTED, justify="left").pack(anchor="w", pady=(1, 6))
        btn_opt2 = ctk.CTkButton(opt2_inner, text="Sposta in .backup e Rigenera", height=32,
                                 fg_color=self.CLR_SUCCESS, hover_color="#059669",
                                 font=ctk.CTkFont(size=11, weight="bold"),
                                 command=self._on_backup)
        btn_opt2.pack(anchor="w")

        # Bottom Cancel
        btn_cancel = ctk.CTkButton(pad, text="Annulla Operazione", height=30, width=140,
                                   fg_color="#334155", hover_color="#475569",
                                   font=ctk.CTkFont(size=11),
                                   command=self._on_cancel)
        btn_cancel.pack(side="right")

    def _on_replace(self):
        self.result = "replace"
        self.destroy()

    def _on_backup(self):
        self.result = "backup"
        self.destroy()

    def _on_cancel(self):
        self.result = None
        self.destroy()


class ModernSelectiveRangeDialog(ctk.CTkToplevel):
    """
    Finestra per l'esecuzione selettiva su intervallo date (Inizio - Fine):
    Consente di selezionare quali fasi eseguire (es. solo 1 e 2, solo 3, solo 4, ecc.)
    e rigenerarle, chiedendo una volta se sostituire o spostare in .backup.
    """
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_CARD_BORDER = "#334155"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_HV = "#1D4ED8"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"
    CLR_SUCCESS = "#10B981"
    CLR_WARNING = "#F59E0B"
    CLR_DANGER = "#EF4444"
    CLR_PURPLE = "#6366F1"
    CLR_PURPLE_HV = "#4F46E5"

    PHASE_LABELS = {
        1: "Fase 1: Estrazione",
        2: "Fase 2: Merge 1-min",
        3: "Fase 3: Panoramica 8K",
        4: "Fase 4: 370 Grafici TCU",
        5: "Fase 5: Health Check"
    }

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("GET Tracker Suite - Esecuzione Selettiva Date & Fasi (v3.3)")
        self.app = app
        self._running = False
        self._cancel = False

        w, h = 980, 760
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.minsize(920, 680)
        self.transient(parent)
        self.configure(fg_color=self.CLR_BG)

        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try: self.iconbitmap(ico_path)
            except Exception: pass

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Variables
        init_date = self.app.date_val.get() or datetime.now().strftime("%Y-%m-%d")
        self.start_date_var = tk.StringVar(value=init_date)
        self.end_date_var = tk.StringVar(value=init_date)

        self.var_fase1 = tk.BooleanVar(value=True)
        self.var_fase2 = tk.BooleanVar(value=True)
        self.var_fase3 = tk.BooleanVar(value=True)
        self.var_fase4 = tk.BooleanVar(value=True)
        self.var_fase5 = tk.BooleanVar(value=False)

        self.var_conflict_mode = tk.StringVar(value="ask")  # "ask", "replace", "backup"

        self._build_ui()

    def _build_ui(self):
        # 1. Header Banner
        hdr = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        hdr.pack(fill="x", padx=16, pady=(14, 6))

        h_top = ctk.CTkFrame(hdr, fg_color="transparent")
        h_top.pack(fill="x", padx=16, pady=(12, 2))
        ctk.CTkLabel(h_top, text="ESECUZIONE SELETTIVA RANGE DATE & FASI",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.CLR_TEXT).pack(side="left")
        v_tag = ctk.CTkFrame(h_top, fg_color=self.CLR_PURPLE, corner_radius=6)
        v_tag.pack(side="left", padx=(10, 0))
        ctk.CTkLabel(v_tag, text="v3.3 OPZIONE AVANZATA", font=ctk.CTkFont(size=10, weight="bold"),
                     text_color="#FFFFFF").pack(padx=6, pady=2)

        ctk.CTkLabel(hdr, text="Seleziona l'intervallo di date (Inizio - Fine) e scegli solo le operazioni desiderate (es. solo Fasi 1 e 2, solo Fase 3, o qualunque combinazione).\nGestione con richiesta singola per sovrascrivere o spostare in cartella '.backup' preservando i nomi.",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        # 2. Controls Grid (Two columns: Date Range + Phase Selection)
        top_grid = ctk.CTkFrame(self, fg_color="transparent")
        top_grid.pack(fill="x", padx=16, pady=4)

        # Left Card: Date Range
        date_card = ctk.CTkFrame(top_grid, fg_color=self.CLR_CARD, corner_radius=12)
        date_card.pack(side="left", fill="both", expand=True, padx=(0, 6))

        ctk.CTkLabel(date_card, text="1. INTERVALLO DATE", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w", padx=14, pady=(10, 6))

        d_rows = ctk.CTkFrame(date_card, fg_color="transparent")
        d_rows.pack(fill="x", padx=14, pady=2)

        # Start Date
        r1 = ctk.CTkFrame(d_rows, fg_color="transparent")
        r1.pack(fill="x", pady=3)
        ctk.CTkLabel(r1, text="Data Inizio:", width=75, anchor="w",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED).pack(side="left")
        self.ent_start = ctk.CTkEntry(r1, textvariable=self.start_date_var, width=115, height=28,
                                      font=ctk.CTkFont(size=11))
        self.ent_start.pack(side="left", padx=(0, 4))
        btn_cal_start = ctk.CTkButton(r1, text="📅", width=32, height=28, fg_color="#334155",
                                      hover_color="#475569", command=self._pick_start_date)
        btn_cal_start.pack(side="left")
        ToolTip(btn_cal_start, "Scegli la data di inizio dal calendario")

        # End Date
        r2 = ctk.CTkFrame(d_rows, fg_color="transparent")
        r2.pack(fill="x", pady=3)
        ctk.CTkLabel(r2, text="Data Fine:", width=75, anchor="w",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED).pack(side="left")
        self.ent_end = ctk.CTkEntry(r2, textvariable=self.end_date_var, width=115, height=28,
                                    font=ctk.CTkFont(size=11))
        self.ent_end.pack(side="left", padx=(0, 4))
        btn_cal_end = ctk.CTkButton(r2, text="📅", width=32, height=28, fg_color="#334155",
                                    hover_color="#475569", command=self._pick_end_date)
        btn_cal_end.pack(side="left")
        ToolTip(btn_cal_end, "Scegli la data di fine dal calendario")

        # Presets row
        pre_box = ctk.CTkFrame(date_card, fg_color="transparent")
        pre_box.pack(fill="x", padx=14, pady=(6, 10))
        for txt, fn in [("Oggi", self._preset_today), ("Ieri", self._preset_yesterday),
                        ("Ultimi 7 gg", self._preset_7d), ("Mese Attivo", self._preset_month)]:
            b = ctk.CTkButton(pre_box, text=txt, width=70, height=24, fg_color="#0F172A",
                              hover_color="#334155", font=ctk.CTkFont(size=10), command=fn)
            b.pack(side="left", padx=(0, 4))

        # Right Card: Phase Selection
        phase_card = ctk.CTkFrame(top_grid, fg_color=self.CLR_CARD, corner_radius=12)
        phase_card.pack(side="right", fill="both", expand=True, padx=(6, 0))

        ctk.CTkLabel(phase_card, text="2. OPERAZIONI DA ESEGUIRE", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w", padx=14, pady=(10, 4))

        p_inner = ctk.CTkFrame(phase_card, fg_color="transparent")
        p_inner.pack(fill="x", padx=14, pady=2)

        cb1 = ctk.CTkCheckBox(p_inner, text="Fase 1: Estrazione dati grezzi (01 -> 02_DownSampled)",
                              variable=self.var_fase1, font=ctk.CTkFont(size=11),
                              fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV)
        cb1.pack(anchor="w", pady=2)
        cb2 = ctk.CTkCheckBox(p_inner, text="Fase 2: Merge in memoria & 1-minuto (03_Merged_files)",
                              variable=self.var_fase2, font=ctk.CTkFont(size=11),
                              fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV)
        cb2.pack(anchor="w", pady=2)
        cb3 = ctk.CTkCheckBox(p_inner, text="Fase 3: Panoramica Multi-NCU 8K (NCU_TCU_ALL & NCU 1..3)",
                              variable=self.var_fase3, font=ctk.CTkFont(size=11),
                              fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV)
        cb3.pack(anchor="w", pady=2)
        cb4 = ctk.CTkCheckBox(p_inner, text="Fase 4: 370 Grafici Individuali TCU (each_tracker_plots)",
                              variable=self.var_fase4, font=ctk.CTkFont(size=11),
                              fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV)
        cb4.pack(anchor="w", pady=2)
        cb5 = ctk.CTkCheckBox(p_inner, text="Fase 5: Health Check & Diagnostica Anomalie (Audit CSV)",
                              variable=self.var_fase5, font=ctk.CTkFont(size=11),
                              fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV)
        cb5.pack(anchor="w", pady=2)

        # Shortcuts row
        sc_box = ctk.CTkFrame(phase_card, fg_color="transparent")
        sc_box.pack(fill="x", padx=14, pady=(6, 10))
        for txt, fn in [("Tutte 1-4", self._sel_all), ("Solo 1 & 2", self._sel_1_2),
                        ("Solo 3", self._sel_only_3), ("Solo 4", self._sel_only_4),
                        ("Deseleziona", self._sel_none)]:
            b = ctk.CTkButton(sc_box, text=txt, width=68, height=22, fg_color="#0F172A",
                              hover_color="#334155", font=ctk.CTkFont(size=9), command=fn)
            b.pack(side="left", padx=(0, 4))

        # 3. Conflict / Backup Mode Bar
        mode_bar = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=10)
        mode_bar.pack(fill="x", padx=16, pady=4)

        mb_in = ctk.CTkFrame(mode_bar, fg_color="transparent")
        mb_in.pack(fill="x", padx=14, pady=8)

        ctk.CTkLabel(mb_in, text="Gestione file esistenti:", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT).pack(side="left", padx=(0, 10))

        rb1 = ctk.CTkRadioButton(mb_in, text="Chiedi una volta (Consigliato)", variable=self.var_conflict_mode,
                                 value="ask", font=ctk.CTkFont(size=11), fg_color=self.CLR_PURPLE)
        rb1.pack(side="left", padx=(0, 12))
        rb2 = ctk.CTkRadioButton(mb_in, text="Sostituisci sempre", variable=self.var_conflict_mode,
                                 value="replace", font=ctk.CTkFont(size=11), fg_color=self.CLR_PURPLE)
        rb2.pack(side="left", padx=(0, 12))
        rb3 = ctk.CTkRadioButton(mb_in, text="Sposta sempre in .backup", variable=self.var_conflict_mode,
                                 value="backup", font=ctk.CTkFont(size=11), fg_color=self.CLR_PURPLE)
        rb3.pack(side="left")

        # 4. Treeview Table (Dates, Phases, Status)
        tbl_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        tbl_card.pack(fill="both", expand=True, padx=16, pady=4)

        t_hdr = ctk.CTkFrame(tbl_card, fg_color="transparent")
        t_hdr.pack(fill="x", padx=16, pady=(8, 4))
        ctk.CTkLabel(t_hdr, text="REGISTRO DETTAGLIATO ESECUZIONE SELETTIVA",
                     font=ctk.CTkFont(size=11, weight="bold"), text_color=self.CLR_TEXT_MUTED).pack(side="left")

        t_wrap = ctk.CTkFrame(tbl_card, fg_color="#0F172A", corner_radius=8)
        t_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        cols = ("date", "phases", "status", "backup", "details")
        self.tree = ttk.Treeview(t_wrap, columns=cols, show="headings", style="Monthly.Treeview", selectmode="browse", height=9)

        self.tree.heading("date", text="Data")
        self.tree.heading("phases", text="Fasi Selezionate")
        self.tree.heading("status", text="Stato Esecuzione")
        self.tree.heading("backup", text="Destinazione .backup")
        self.tree.heading("details", text="Dettagli & Durata")

        self.tree.column("date", width=105, anchor="center")
        self.tree.column("phases", width=145, anchor="center")
        self.tree.column("status", width=135, anchor="center")
        self.tree.column("backup", width=220, anchor="w")
        self.tree.column("details", width=290, anchor="w")

        sb = ttk.Scrollbar(t_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4, padx=(0, 4))

        self.tree.tag_configure("tag_ok", foreground="#34D399")
        self.tree.tag_configure("tag_running", foreground="#C084FC")
        self.tree.tag_configure("tag_error", foreground="#F87171")
        self.tree.tag_configure("tag_warn", foreground="#FBBF24")
        self.tree.tag_configure("tag_backup", foreground="#38BDF8")

        # 5. Bottom Progress & Actions Bar
        act_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        act_card.pack(fill="x", padx=16, pady=(4, 14))

        s_box = ctk.CTkFrame(act_card, fg_color="transparent")
        s_box.pack(fill="x", padx=16, pady=(8, 4))

        self.status_lbl = ctk.CTkLabel(s_box, text="Pronto. Imposta date e fasi, poi avvia.",
                                       font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT)
        self.status_lbl.pack(side="left")

        self.progress_bar = ctk.CTkProgressBar(act_card, height=8, corner_radius=4, progress_color=self.CLR_PURPLE)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", padx=16, pady=(0, 8))

        # Action Buttons Row
        btn_row = ctk.CTkFrame(act_card, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 10))

        self.btn_run = ctk.CTkButton(btn_row, text="▶  AVVIA ESECUZIONE SELETTIVA", height=36,
                                     corner_radius=8, font=ctk.CTkFont(size=12, weight="bold"),
                                     fg_color=self.CLR_PURPLE, hover_color=self.CLR_PURPLE_HV,
                                     command=self._start_execution)
        self.btn_run.pack(side="left", padx=(0, 8))
        ToolTip(self.btn_run, "Esegue le fasi selezionate per tutte le date specificate nell'intervallo")

        self.btn_stop = ctk.CTkButton(btn_row, text="⏹  Arresta", height=36, width=110,
                                      corner_radius=8, state="disabled",
                                      fg_color="#1E293B", hover_color=self.CLR_DANGER,
                                      font=ctk.CTkFont(size=11, weight="bold"),
                                      command=self._stop)
        self.btn_stop.pack(side="left", padx=(0, 8))

        self.btn_open_backup = ctk.CTkButton(btn_row, text="📁 Cartella .backup", height=36, width=140,
                                             corner_radius=8, fg_color="#1E293B", hover_color="#334155",
                                             border_width=1, border_color="#334155",
                                             font=ctk.CTkFont(size=11, weight="bold"),
                                             command=self._open_backup_folder)
        self.btn_open_backup.pack(side="left", padx=(0, 8))
        ToolTip(self.btn_open_backup, "Apre la cartella di backup della data di inizio in Esplora Risorse")

        btn_close = ctk.CTkButton(btn_row, text="Chiudi", height=36, width=100,
                                  corner_radius=8, fg_color="#334155", hover_color="#475569",
                                  font=ctk.CTkFont(size=11), command=self._on_close)
        btn_close.pack(side="right")

    # Calendar pickers
    def _pick_start_date(self):
        cur = self.start_date_var.get().strip()
        try: dt = datetime.strptime(cur, "%Y-%m-%d"); y, m, d = dt.year, dt.month, dt.day
        except Exception: today = datetime.now(); y, m, d = today.year, today.month, today.day
        def _cb(s): self.start_date_var.set(s)
        ModernCalendarPopup(self, y, m, d, _cb)

    def _pick_end_date(self):
        cur = self.end_date_var.get().strip()
        try: dt = datetime.strptime(cur, "%Y-%m-%d"); y, m, d = dt.year, dt.month, dt.day
        except Exception: today = datetime.now(); y, m, d = today.year, today.month, today.day
        def _cb(s): self.end_date_var.set(s)
        ModernCalendarPopup(self, y, m, d, _cb)

    # Date presets
    def _preset_today(self):
        t = datetime.now().strftime("%Y-%m-%d")
        self.start_date_var.set(t); self.end_date_var.set(t)

    def _preset_yesterday(self):
        y = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        self.start_date_var.set(y); self.end_date_var.set(y)

    def _preset_7d(self):
        now = datetime.now()
        self.end_date_var.set(now.strftime("%Y-%m-%d"))
        self.start_date_var.set((now - timedelta(days=6)).strftime("%Y-%m-%d"))

    def _preset_month(self):
        now = datetime.now()
        first_day = now.replace(day=1).strftime("%Y-%m-%d")
        last_day_num = calendar.monthrange(now.year, now.month)[1]
        last_day = now.replace(day=last_day_num).strftime("%Y-%m-%d")
        self.start_date_var.set(first_day)
        self.end_date_var.set(last_day)

    # Phase selection presets
    def _sel_all(self):
        for v in [self.var_fase1, self.var_fase2, self.var_fase3, self.var_fase4]: v.set(True)
        self.var_fase5.set(False)

    def _sel_1_2(self):
        self.var_fase1.set(True); self.var_fase2.set(True)
        self.var_fase3.set(False); self.var_fase4.set(False); self.var_fase5.set(False)

    def _sel_only_3(self):
        self.var_fase1.set(False); self.var_fase2.set(False)
        self.var_fase3.set(True); self.var_fase4.set(False); self.var_fase5.set(False)

    def _sel_only_4(self):
        self.var_fase1.set(False); self.var_fase2.set(False)
        self.var_fase3.set(False); self.var_fase4.set(True); self.var_fase5.set(False)

    def _sel_none(self):
        for v in [self.var_fase1, self.var_fase2, self.var_fase3, self.var_fase4, self.var_fase5]: v.set(False)

    def _get_selected_phases(self):
        phases = []
        if self.var_fase1.get(): phases.append(1)
        if self.var_fase2.get(): phases.append(2)
        if self.var_fase3.get(): phases.append(3)
        if self.var_fase4.get(): phases.append(4)
        if self.var_fase5.get(): phases.append(5)
        return phases

    def _get_date_list(self):
        s_str = self.start_date_var.get().strip()
        e_str = self.end_date_var.get().strip()
        try:
            s_dt = datetime.strptime(s_str, "%Y-%m-%d")
            e_dt = datetime.strptime(e_str, "%Y-%m-%d")
        except ValueError:
            return None, "Formato data non valido (usare AAAA-MM-GG)."
        if s_dt > e_dt:
            return None, "La data di inizio non può essere successiva alla data di fine."
        dates = []
        cur = s_dt
        while cur <= e_dt:
            dates.append(cur.strftime("%Y-%m-%d"))
            cur += timedelta(days=1)
        return dates, ""

    def _open_backup_folder(self):
        base = self.app.folder_path.get()
        start = self.start_date_var.get().strip()
        y, m = start[:4], start[5:7] if len(start) >= 7 else ("", "")
        candidates = [
            os.path.join(base, "04_Tracker_plots_angles", y, m, ".backup"),
            os.path.join(base, "03_Merged_files", y, m, ".backup"),
            os.path.join(base, "02_DownSampled_Files", y, m, ".backup")
        ]
        opened = False
        for p in candidates:
            if os.path.isdir(p):
                ok, res = open_path_native(p)
                if ok:
                    opened = True
                    break
        if not opened:
            messagebox.showinfo("Nessun Backup", f"Cartella .backup non ancora presente per {m}/{y}.", parent=self)

    def _stop(self):
        if self._running:
            self._cancel = True
            self.btn_stop.configure(state="disabled", fg_color="#1E293B", text_color=self.CLR_TEXT_MUTED)
            self.status_lbl.configure(text="Arresto in corso al termine dell'operazione corrente...")

    def _on_close(self):
        if self._running:
            if not messagebox.askyesno("Esecuzione in corso", "Un'elaborazione selettiva è attiva. Vuoi interromperla e chiudere?", parent=self):
                return
            self._cancel = True
        self.destroy()

    def _start_execution(self):
        if self._running: return
        base = self.app.folder_path.get()
        if not base or not os.path.isdir(base):
            messagebox.showerror("Cartella Non Valida", "Cartella principale SCADA non raggiungibile.", parent=self)
            return

        dates, err = self._get_date_list()
        if not dates:
            messagebox.showerror("Data Non Valida", err, parent=self)
            return

        selected_phases = self._get_selected_phases()
        if not selected_phases:
            messagebox.showwarning("Nessuna Fase", "Seleziona almeno una fase operativa da eseguire.", parent=self)
            return

        # 1. Scan for conflicts across requested dates & phases
        conflicts = []
        for d in dates:
            for p in selected_phases:
                if check_phase_existing_files(base, d, p):
                    conflicts.append((d, p))

        # 2. Determine replace vs backup
        chosen_action = "replace"
        mode_pref = self.var_conflict_mode.get()

        if conflicts:
            if mode_pref == "replace":
                chosen_action = "replace"
            elif mode_pref == "backup":
                chosen_action = "backup"
            else:
                # Ask ONCE
                phase_names = [self.PHASE_LABELS[p] for p in selected_phases]
                range_str = f"{dates[0]} -> {dates[-1]}" if len(dates) > 1 else dates[0]
                dlg = AskReplaceOrBackupDialog(self, len(conflicts), range_str, phase_names)
                self.wait_window(dlg)
                if dlg.result is None:
                    # User cancelled
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Esecuzione selettiva annullata dall'utente.")
                    return
                chosen_action = dlg.result

        # Populate tree initially
        for item in self.tree.get_children():
            self.tree.delete(item)
        phases_str = ", ".join(f"F{p}" for p in selected_phases)
        for d in dates:
            self.tree.insert("", "end", iid=d, values=(d, phases_str, "In coda", "-", "In attesa"), tags=("tag_warn",))

        self._running = True
        self._cancel = False
        self.btn_run.configure(state="disabled")
        self.btn_stop.configure(state="normal", fg_color=self.CLR_DANGER, hover_color="#B91C1C", text_color="#FFFFFF")
        self.progress_bar.set(0)

        threading.Thread(target=self._worker_run, args=(dates, selected_phases, chosen_action), daemon=True).start()

    def _worker_run(self, dates, selected_phases, action_mode):
        total_dates = len(dates)
        total_steps = total_dates * len(selected_phases)
        completed_steps = 0
        base = self.app.folder_path.get()
        t0 = datetime.now()

        phases_repr = ", ".join(self.PHASE_LABELS[p] for p in selected_phases)
        print("\n" + "#" * 65)
        print(f"[{t0.strftime('%H:%M:%S')}] === AVVIO ESECUZIONE SELETTIVA DATE & FASI (v3.3) ===")
        print(f"  Date: {dates[0]} -> {dates[-1]} ({total_dates} giorni)")
        print(f"  Fasi Selezionate: {phases_repr}")
        print(f"  Gestione File Esistenti: {'SPOSTA IN .BACKUP' if action_mode == 'backup' else 'SOSTITUISCI'}")
        print("#" * 65 + "\n")

        for idx, day_str in enumerate(dates, 1):
            if self._cancel:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Operazione interrotta dall'utente.")
                break

            day_t0 = datetime.now()
            print("=" * 60)
            print(f"[{day_t0.strftime('%H:%M:%S')}] GIORNO {idx}/{total_dates} -> {day_str}")
            print("=" * 60)

            self.after(0, lambda d=day_str: self.tree.item(d, values=(d, ", ".join(f"F{p}" for p in selected_phases), "In esecuzione...", "-", "Elaborazione in corso"), tags=("tag_running",)))

            day_ok = True
            backup_notes = []

            for p in selected_phases:
                if self._cancel: break

                # Handle backup if requested
                if action_mode == "backup":
                    bk = backup_phase_existing_files(base, day_str, p)
                    if bk:
                        backup_notes.append(os.path.basename(bk))
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] [BACKUP] Spostato in .backup: {bk}")

                # Update live status
                p_label = self.PHASE_LABELS[p]
                self.after(0, lambda d=day_str, pl=p_label, i=idx: self.status_lbl.configure(
                    text=f"[{i}/{total_dates}] {d} - {pl} in corso..."))

                # Execute specific phase
                p_ok = False
                try:
                    if p == 1:
                        p_ok = self.app.exec_step1(target_date=day_str, is_batch=True)
                    elif p == 2:
                        p_ok = self.app.exec_step2(target_date=day_str, is_batch=True)
                    elif p == 3:
                        p_ok = self.app.exec_step3(target_date=day_str, is_batch=True)
                    elif p == 4:
                        p_ok = self.app.exec_step4(target_date=day_str, is_batch=True, overwrite=True)
                    elif p == 5:
                        p_ok = self.app.exec_step5(target_date=day_str, is_batch=True)
                except Exception as ex:
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] ERRORE {p_label} ({day_str}): {ex}")
                    p_ok = False

                completed_steps += 1
                prog = completed_steps / total_steps if total_steps > 0 else 0
                self.after(0, lambda pr=prog: self.progress_bar.set(pr))

                if not p_ok:
                    day_ok = False
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] ATTENZIONE: {p_label} non riuscita per {day_str}.")

            elapsed_day = (datetime.now() - day_t0).total_seconds()
            bk_summary = ", ".join(backup_notes) if backup_notes else "Nessun backup"
            if action_mode == "replace":
                bk_summary = "Sostituiti direttamente"

            if day_ok:
                st_text = "COMPLETATO"
                tg = "tag_ok"
                det_text = f"Tutte le {len(selected_phases)} fasi completate [{elapsed_day:.1f}s]"
            else:
                st_text = "PARZIALE/ERR"
                tg = "tag_error"
                det_text = f"Completamento con errori [{elapsed_day:.1f}s]"

            self.after(0, lambda d=day_str, st=st_text, bk=bk_summary, det=det_text, t=tg:
                       self.tree.item(d, values=(d, ", ".join(f"F{p}" for p in selected_phases), st, bk, det), tags=(t,)))

        tot_elapsed = (datetime.now() - t0).total_seconds()
        print("\n" + "#" * 65)
        print(f"[{datetime.now().strftime('%H:%M:%S')}] === ESECUZIONE SELETTIVA CONCLUSA [{tot_elapsed:.1f}s] ===")
        print("#" * 65 + "\n")

        def _finish():
            self._running = False
            self.btn_run.configure(state="normal")
            self.btn_stop.configure(state="disabled", fg_color="#1E293B", text_color=self.CLR_TEXT_MUTED)
            self.progress_bar.set(1.0)
            self.status_lbl.configure(text=f"Elaborazione completata per {total_dates} date [{tot_elapsed:.1f}s].")
            self.app.check_status()
            messagebox.showinfo("Operazione Conclusa", f"Esecuzione selettiva completata per {total_dates} date ({phases_repr}).\nDurata: {tot_elapsed:.1f}s", parent=self)

        self.after(0, _finish)


class ModernMultiDayPlotDialog(ctk.CTkToplevel):
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_HV = "#1D4ED8"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Analisi Multi-giorno Tracker")
        w, h = 600, 620
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.minsize(580, 580)
        self.transient(parent)
        self.configure(fg_color=self.CLR_BG)
        self.app = app
        self._running = False

        # 1. Header Card
        hdr = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        hdr.pack(fill="x", padx=16, pady=(16, 8))
        ctk.CTkLabel(hdr, text="Analisi Multi-giorno Tracker", font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkLabel(hdr, text="Genera panoramiche e trend multi-date per intero impianto o singoli tracker",
                     font=ctk.CTkFont(size=12), text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(0, 12))

        # 2. Date Range Card with Calendar Popups
        range_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        range_card.pack(fill="x", padx=16, pady=6)
        ctk.CTkLabel(range_card, text="INTERVALLO DATE", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 8))

        dates_row = ctk.CTkFrame(range_card, fg_color="transparent")
        dates_row.pack(fill="x", padx=16, pady=(0, 12))

        # Start Date column with Calendar button
        col1 = ctk.CTkFrame(dates_row, fg_color="transparent")
        col1.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkLabel(col1, text="Data Inizio:", font=ctk.CTkFont(size=12), text_color=self.CLR_TEXT).pack(anchor="w", pady=(0, 2))
        c1_box = ctk.CTkFrame(col1, fg_color="transparent")
        c1_box.pack(fill="x")
        self.start_entry = ctk.CTkEntry(c1_box, height=32, corner_radius=8, fg_color="#0F172A", border_color="#334155")
        self.start_entry.insert(0, app.date_val.get())
        self.start_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        btn_c1 = ctk.CTkButton(c1_box, text="📅", width=36, height=32, corner_radius=8, fg_color="#334155",
                               hover_color="#475569", command=self._pick_start_date)
        btn_c1.pack(side="left")
        ToolTip(btn_c1, "Seleziona la data di inizio dal calendario")

        # End Date column with Calendar button
        col2 = ctk.CTkFrame(dates_row, fg_color="transparent")
        col2.pack(side="left", fill="x", expand=True, padx=(8, 0))
        ctk.CTkLabel(col2, text="Data Fine:", font=ctk.CTkFont(size=12), text_color=self.CLR_TEXT).pack(anchor="w", pady=(0, 2))
        c2_box = ctk.CTkFrame(col2, fg_color="transparent")
        c2_box.pack(fill="x")
        self.end_entry = ctk.CTkEntry(c2_box, height=32, corner_radius=8, fg_color="#0F172A", border_color="#334155")
        self.end_entry.insert(0, app.date_val.get())
        self.end_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        btn_c2 = ctk.CTkButton(c2_box, text="📅", width=36, height=32, corner_radius=8, fg_color="#334155",
                               hover_color="#475569", command=self._pick_end_date)
        btn_c2.pack(side="left")
        ToolTip(btn_c2, "Seleziona la data di fine dal calendario")

        # 3. Mode Selection Card
        mode_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        mode_card.pack(fill="x", padx=16, pady=6)
        ctk.CTkLabel(mode_card, text="MODALITA SELEZIONE", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 6))

        self.mode_var = ctk.StringVar(value="ncu")
        mode_seg = ctk.CTkSegmentedButton(mode_card, values=["Panoramica NCU", "Singolo Tracker TCU"],
                                          command=self._on_mode_change, height=32, corner_radius=8,
                                          selected_color=self.CLR_PRIMARY, selected_hover_color=self.CLR_PRIMARY_HV)
        mode_seg.set("Panoramica NCU")
        mode_seg.pack(fill="x", padx=16, pady=(0, 12))

        # 4. STATIC DEDICATED SELECTION CONTAINER (Packed BEFORE Action Card!)
        self.selection_container = ctk.CTkFrame(self, fg_color="transparent")
        self.selection_container.pack(fill="x", padx=16, pady=6)

        # NCU Panel
        self.ncu_panel = ctk.CTkFrame(self.selection_container, fg_color=self.CLR_CARD, corner_radius=12)
        ctk.CTkLabel(self.ncu_panel, text="SELEZIONA NCU", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 6))

        ncu_btns_frame = ctk.CTkFrame(self.ncu_panel, fg_color="transparent")
        ncu_btns_frame.pack(fill="x", padx=16, pady=(0, 14))
        self._ncu_vars = {
            "ALL": ctk.BooleanVar(value=True),
            "NCU1": ctk.BooleanVar(value=False),
            "NCU2": ctk.BooleanVar(value=False),
            "NCU3": ctk.BooleanVar(value=False)
        }
        for k in ["ALL", "NCU1", "NCU2", "NCU3"]:
            lbl = "Tutte (ALL)" if k == "ALL" else k
            cb = ctk.CTkCheckBox(ncu_btns_frame, text=lbl, variable=self._ncu_vars[k],
                                 checkbox_height=20, checkbox_width=20, corner_radius=6,
                                 fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV)
            cb.pack(side="left", padx=10)
        self.ncu_panel.pack(fill="x")

        # TCU Panel (Initially unmapped, packed in selection_container)
        self.tcu_panel = ctk.CTkFrame(self.selection_container, fg_color=self.CLR_CARD, corner_radius=12)
        ctk.CTkLabel(self.tcu_panel, text="SELEZIONA TRACKER TCU", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(12, 6))
        tracker_options = self._load_tracker_options()
        self.tcu_combo = ctk.CTkComboBox(self.tcu_panel, values=tracker_options,
                                         height=32, corner_radius=8, fg_color="#0F172A", border_color="#334155")
        self.tcu_combo.set(tracker_options[0])
        self.tcu_combo.pack(fill="x", padx=16, pady=(0, 14))

        # 5. Status & Action Bar (Guaranteed to be BELOW TCU selection)
        action_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        action_card.pack(fill="x", padx=16, pady=(6, 16))

        self.status_lbl = ctk.CTkLabel(action_card, text="Pronto.", font=ctk.CTkFont(size=12), text_color=self.CLR_TEXT_MUTED)
        self.status_lbl.pack(anchor="w", padx=16, pady=(12, 6))

        btn_row = ctk.CTkFrame(action_card, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 14))

        self.run_btn = ctk.CTkButton(btn_row, text="Avvia Generazione Trend", height=38, corner_radius=8,
                                     font=ctk.CTkFont(size=13, weight="bold"), fg_color=self.CLR_PRIMARY,
                                     hover_color=self.CLR_PRIMARY_HV, command=self._start)
        self.run_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ToolTip(self.run_btn, "Avvia l'elaborazione multi-giorno in parallelo e genera i grafici di trend")

        btn_close_m = ctk.CTkButton(btn_row, text="Chiudi", height=38, corner_radius=8, fg_color="#334155",
                                    hover_color="#475569", width=90, command=self.destroy)
        btn_close_m.pack(side="left")
        ToolTip(btn_close_m, "Chiude la finestra di analisi multi-giorno")

        self.grab_set()

    def _load_tracker_options(self):
        try:
            base = self.app.folder_path.get()
            date = self.app.date_val.get()
            y, m = date[:4], date[5:7]
            path = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
            if os.path.isfile(path):
                pairs = (pd.read_csv(path, usecols=["NCU", "TCU"])
                           .drop_duplicates()
                           .sort_values(["NCU", "TCU"]))
                opts = [f"Tracker {get_tracker_number(n, t)} (NCU {int(n)} - TCU {int(t)})" for n, t in pairs.itertuples(index=False)]
                opts.sort(key=lambda x: int(re.search(r"Tracker\s+(\d+)", x).group(1)) if re.search(r"Tracker\s+(\d+)", x) else 0)
                if opts:
                    return opts
        except Exception:
            pass
        return [f"Tracker {NCU_TCU_TO_TRACKER[(n, t)]} (NCU {n} - TCU {t})"
                for (n, t) in sorted(NCU_TCU_TO_TRACKER.keys(), key=lambda k: NCU_TCU_TO_TRACKER[k])]

    def _pick_start_date(self):
        cur = self.start_entry.get().strip()
        try:
            dt = datetime.strptime(cur, "%Y-%m-%d")
            y, m, d = dt.year, dt.month, dt.day
        except Exception:
            today = datetime.now()
            y, m, d = today.year, today.month, today.day

        def _on_start_picked(date_str):
            self.start_entry.delete(0, "end")
            self.start_entry.insert(0, date_str)

        ModernCalendarPopup(self, y, m, d, _on_start_picked)

    def _pick_end_date(self):
        cur = self.end_entry.get().strip()
        try:
            dt = datetime.strptime(cur, "%Y-%m-%d")
            y, m, d = dt.year, dt.month, dt.day
        except Exception:
            today = datetime.now()
            y, m, d = today.year, today.month, today.day

        def _on_end_picked(date_str):
            self.end_entry.delete(0, "end")
            self.end_entry.insert(0, date_str)

        ModernCalendarPopup(self, y, m, d, _on_end_picked)

    def _on_mode_change(self, choice):
        if choice == "Panoramica NCU":
            self.mode_var.set("ncu")
            self.tcu_panel.pack_forget()
            self.ncu_panel.pack(fill="x")
        else:
            self.mode_var.set("tcu")
            self.ncu_panel.pack_forget()
            self.tcu_panel.pack(fill="x")

    def _start(self):
        if self._running:
            return
        start = self.start_entry.get().strip()
        end = self.end_entry.get().strip()
        
        # Date validation: start <= end
        try:
            d_start = datetime.strptime(start, "%Y-%m-%d")
            d_end = datetime.strptime(end, "%Y-%m-%d")
        except ValueError:
            self.status_lbl.configure(text="Formato date non valido (YYYY-MM-DD).", text_color="#EF4444")
            messagebox.showerror("Errore Data", "Formato date non valido. Utilizzare il formato YYYY-MM-DD.", parent=self)
            return

        if d_start > d_end:
            self.status_lbl.configure(text="Errore: Data Inizio deve essere <= Data Fine!", text_color="#EF4444")
            messagebox.showerror("Intervallo Non Valido", f"La Data Inizio ({start}) non puo essere successiva alla Data Fine ({end}).", parent=self)
            return

        base = self.app.folder_path.get()
        out_dir = os.path.join(base, "04_Tracker_plots_angles", "multiday", f"{start}_to_{end}")

        if self.mode_var.get() == "ncu":
            ncus = []
            if self._ncu_vars["ALL"].get():
                ncus = [1, 2, 3]
            else:
                if self._ncu_vars["NCU1"].get(): ncus.append(1)
                if self._ncu_vars["NCU2"].get(): ncus.append(2)
                if self._ncu_vars["NCU3"].get(): ncus.append(3)
            if not ncus:
                self.status_lbl.configure(text="Seleziona almeno una NCU.", text_color="#EF4444")
                return
            self.status_lbl.configure(text="Estrazione e concatenazione dati multi-giorno...", text_color=self.CLR_PRIMARY)
            self._running = True
            self.run_btn.configure(state="disabled")
            threading.Thread(target=self._exec, args=(base, start, end, ncus, out_dir, None, None), daemon=True).start()
        else:
            sel_text = self.tcu_combo.get().strip()
            m = re.search(r"NCU\s*(\d+).*?TCU\s*(\d+)", sel_text, re.IGNORECASE)
            if m:
                target_ncu = int(m.group(1))
                target_tcu = int(m.group(2))
            else:
                self.status_lbl.configure(text="Formato non valido: usare 'NCU x - TCU y'.", text_color="#EF4444")
                return

            desc = f"NCU {target_ncu} - TCU {target_tcu}" if target_ncu is not None else f"TCU {target_tcu}"
            self.status_lbl.configure(text=f"Generazione trend multi-giorno {desc}...", text_color=self.CLR_PRIMARY)
            self._running = True
            self.run_btn.configure(state="disabled")
            threading.Thread(target=self._exec, args=(base, start, end, [], out_dir, target_ncu, target_tcu), daemon=True).start()

    def _exec(self, base, start, end, ncus, out_dir, target_ncu=None, target_tcu=None):
        try:
            msg = worker_generate_multiday_plots(base, start, end, ncus, out_dir, target_ncu=target_ncu, target_tcu=target_tcu)
            self.after(0, lambda: self._done(msg))
        except Exception as e:
            self.after(0, lambda: self._done(f"Errore: {e}"))

    def _done(self, msg):
        self._running = False
        self.run_btn.configure(state="normal")
        self.status_lbl.configure(text=msg, text_color="#10B981")
        messagebox.showinfo("Grafici Multi-giorno", msg, parent=self)


class ModernAdvancedSettingsDialog(ctk.CTkToplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("Impostazioni Avanzate")
        w, h = 540, 420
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
        self.configure(fg_color="#0B0F17")
        self.app = app

        tabview = ctk.CTkTabview(self, corner_radius=12, fg_color="#1E293B",
                                 segmented_button_selected_color="#2563EB",
                                 segmented_button_selected_hover_color="#1D4ED8")
        tabview.pack(fill="both", expand=True, padx=16, pady=(16, 8))

        # Tab 1: Diagnostica
        tab_diag = tabview.add("Soglie Diagnostica")
        ctk.CTkLabel(tab_diag, text="PARAMETRI SOGLIE DIAGNOSTICA", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#94A3B8").pack(anchor="w", padx=12, pady=(12, 8))

        row1 = ctk.CTkFrame(tab_diag, fg_color="transparent")
        row1.pack(fill="x", padx=12, pady=6)
        ctk.CTkLabel(row1, text="Soglia Angolo Minimo (deg):", font=ctk.CTkFont(size=12), width=220, anchor="w").pack(side="left")
        self.angle_entry = ctk.CTkEntry(row1, width=100, height=32, corner_radius=8, fg_color="#0F172A", border_color="#334155")
        self.angle_entry.insert(0, str(app.angle_threshold))
        self.angle_entry.pack(side="left")

        row2 = ctk.CTkFrame(tab_diag, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=6)
        ctk.CTkLabel(row2, text="Soglia Deviazione Target/Actual (deg):", font=ctk.CTkFont(size=12), width=220, anchor="w").pack(side="left")
        self.dev_entry = ctk.CTkEntry(row2, width=100, height=32, corner_radius=8, fg_color="#0F172A", border_color="#334155")
        self.dev_entry.insert(0, str(app.dev_threshold))
        self.dev_entry.pack(side="left")

        # Tab 2: Verifica Oraria
        tab_hr = tabview.add("Verifica Ore")
        ctk.CTkLabel(tab_hr, text="CONTROLLO ORE MANCANTI", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#94A3B8").pack(anchor="w", padx=12, pady=(12, 6))
        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try:
                self.iconbitmap(ico_path)
            except Exception:
                pass

        b_hr = ctk.CTkButton(tab_hr, text="Esegui Verifica File Orari", fg_color="#334155", hover_color="#475569",
                            height=32, corner_radius=8, command=self._run_hour_check)
        b_hr.pack(anchor="w", padx=12, pady=4)
        ToolTip(b_hr, "Scansiona la presenza dei 24 file orari grezzi nella cartella SCADA per la data attiva")

        self.hr_text = ctk.CTkTextbox(tab_hr, height=120, corner_radius=8, fg_color="#0F172A", border_color="#334155",
                                     font=ctk.CTkFont(family="Consolas", size=11))
        self.hr_text.pack(fill="both", expand=True, padx=12, pady=8)

        # Action Buttons
        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.pack(fill="x", padx=16, pady=(0, 16))
        b_save_s = ctk.CTkButton(btn_bar, text="Salva e Applica", fg_color="#2563EB", hover_color="#1D4ED8",
                                 font=ctk.CTkFont(weight="bold"), height=36, corner_radius=8, command=self._save)
        b_save_s.pack(side="right", padx=(6, 0))
        ToolTip(b_save_s, "Salva le nuove soglie di tolleranza e applicale all'elaborazione")

        b_cancel_s = ctk.CTkButton(btn_bar, text="Annulla", fg_color="#334155", hover_color="#475569",
                                   height=36, corner_radius=8, command=self.destroy)
        b_cancel_s.pack(side="right")
        ToolTip(b_cancel_s, "Chiude le impostazioni senza applicare modifiche")

        self.grab_set()

    def _save(self):
        try:
            self.app.angle_threshold = float(self.angle_entry.get())
            self.app.dev_threshold = float(self.dev_entry.get())
            self.destroy()
        except ValueError:
            messagebox.showerror("Valore Non Valido", "Le soglie devono essere valori numerici.", parent=self)

    def _run_hour_check(self):
        warns = check_missing_hours(self.app.folder_path.get(), self.app.date_val.get())
        self.hr_text.delete("1.0", "end")
        self.hr_text.insert("end", "\n".join(warns) if warns else "Nessuna anomalia - tutte le ore risultano presenti.")



def open_path_native(path):
    """Apre un file o cartella su Windows gestendo sia percorsi UNC che lettere mappate."""
    if not path:
        return False, "Percorso non specificato"
    p = os.path.normpath(path)
    if p.startswith(r"\\") or p.startswith("//"):
        p = r"\\" + p.lstrip(r"\/")

    if not os.path.exists(p):
        p_lower = p.lower()
        if p_lower.startswith(r"\\s01\get"):
            alt_p = "Z:" + p[len(r"\\s01\get"):]
            if os.path.exists(alt_p):
                p = alt_p

    try:
        os.startfile(p)
        return True, p
    except Exception:
        try:
            import subprocess
            subprocess.Popen(["explorer", p])
            return True, p
        except Exception as e:
            return False, str(e)


class ModernMonthlyPipelineDialog(ctk.CTkToplevel):
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_CARD_BORDER = "#334155"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_HV = "#1D4ED8"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"
    CLR_SUCCESS = "#10B981"
    CLR_WARNING = "#F59E0B"
    CLR_DANGER = "#EF4444"
    CLR_INFO = "#38BDF8"
    CLR_TEAL = "#0D9488"
    CLR_TEAL_HV = "#0F766E"

    MONTH_NAMES = [
        "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno",
        "Luglio", "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"
    ]
    MONTH_MAP = {name: f"{i:02d}" for i, name in enumerate(MONTH_NAMES, 1)}

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("GET Tracker Suite - Elaborazione Mensile Automatica")
        self.app = app
        self._running = False
        self._cancel = False
        self._records = []
        self._summary = {}

        w, h = 980, 750
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = max(0, (self.winfo_screenwidth() - w) // 2)
            py = max(0, (self.winfo_screenheight() - h) // 2)
        self.geometry(f"{w}x{h}+{px}+{py}")
        self.minsize(940, 680)
        self.transient(parent)
        self.configure(fg_color=self.CLR_BG)

        ico_path = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        if os.path.isfile(ico_path):
            try: self.iconbitmap(ico_path)
            except Exception: pass

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # 1. Header Banner
        hdr = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        hdr.pack(fill="x", padx=16, pady=(14, 6))

        ctk.CTkLabel(hdr, text="ELABORAZIONE MENSILE ORIGINALI & AUTO-PIPELINE",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkLabel(hdr, text="Verifica integrità 24h nei dati grezzi, archivio registro audit ed esecuzione automatica per tutti i giorni mancanti",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED).pack(anchor="w", padx=16, pady=(0, 12))

        # 2. Controls & Month Selector Card
        ctrl_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        ctrl_card.pack(fill="x", padx=16, pady=4)

        ctrl_inner = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        ctrl_inner.pack(fill="x", padx=16, pady=10)

        ctk.CTkLabel(ctrl_inner, text="Seleziona Mese:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=self.CLR_TEXT).pack(side="left", padx=(0, 8))

        today = datetime.now()
        cur_year = today.year
        cur_month_idx = today.month

        try:
            active_date = self.app.date_val.get()
            if active_date:
                dt_act = datetime.strptime(active_date, "%Y-%m-%d")
                cur_year = dt_act.year
                cur_month_idx = dt_act.month
        except Exception:
            pass

        years = [str(y) for y in range(cur_year - 3, cur_year + 3)]
        self.cb_year = ctk.CTkComboBox(ctrl_inner, values=years, width=85, height=32,
                                       fg_color="#0F172A", border_color=self.CLR_CARD_BORDER)
        self.cb_year.set(str(cur_year))
        self.cb_year.pack(side="left", padx=(0, 6))

        self.cb_month = ctk.CTkComboBox(ctrl_inner, values=self.MONTH_NAMES, width=125, height=32,
                                        fg_color="#0F172A", border_color=self.CLR_CARD_BORDER)
        self.cb_month.set(self.MONTH_NAMES[cur_month_idx - 1])
        self.cb_month.pack(side="left", padx=(0, 8))

        self.btn_scan = ctk.CTkButton(ctrl_inner, text="Scansiona Mese", width=115, height=32,
                                      fg_color="#334155", hover_color="#475569",
                                      font=ctk.CTkFont(size=11, weight="bold"),
                                      command=self._scan_month)
        self.btn_scan.pack(side="left", padx=(0, 14))
        ToolTip(self.btn_scan, "Verifica tutti i giorni del mese selezionato nei file grezzi e aggiorna la tabella")

        # Filters
        self.var_only_24h = tk.BooleanVar(value=True)
        cb_24h = ctk.CTkCheckBox(ctrl_inner, text="Solo giorni 24h",
                                 variable=self.var_only_24h, font=ctk.CTkFont(size=11),
                                 fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV)
        cb_24h.pack(side="left", padx=(0, 10))
        ToolTip(cb_24h, "Se selezionato, la pipeline elabora esclusivamente i giorni con tutti i 24 file orari presenti e integri")

        self.var_hide_absent = tk.BooleanVar(value=True)
        cb_hide = ctk.CTkCheckBox(ctrl_inner, text="Nascondi assenti/futuri",
                                  variable=self.var_hide_absent, font=ctk.CTkFont(size=11),
                                  fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV,
                                  command=self._populate_tree)
        cb_hide.pack(side="left", padx=(0, 10))
        ToolTip(cb_hide, "Nasconde dalla tabella i giorni futuri o senza alcuna cartella in 01_Original_files")

        self.var_save_record = tk.BooleanVar(value=True)
        cb_rec = ctk.CTkCheckBox(ctrl_inner, text="Salva audit",
                                 variable=self.var_save_record, font=ctk.CTkFont(size=11),
                                 fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV)
        cb_rec.pack(side="left")
        ToolTip(cb_rec, "Salva automaticamente registro_verifica_YYYY_MM.csv e .json nella cartella dei dati grezzi")

        # 3. KPI Summary Bar (5 Metrics)
        kpi_card = ctk.CTkFrame(self, fg_color="transparent")
        kpi_card.pack(fill="x", padx=16, pady=4)

        def make_kpi(parent, title, val_text, color):
            box = ctk.CTkFrame(parent, fg_color=self.CLR_CARD, corner_radius=10, border_width=1, border_color="#26354A")
            box.pack(side="left", fill="both", expand=True, padx=3)
            ctk.CTkLabel(box, text=title, font=ctk.CTkFont(size=9, weight="bold"), text_color=self.CLR_TEXT_MUTED).pack(pady=(6, 0))
            lbl = ctk.CTkLabel(box, text=val_text, font=ctk.CTkFont(size=16, weight="bold"), text_color=color)
            lbl.pack(pady=(0, 6))
            return lbl

        self.lbl_kpi_total = make_kpi(kpi_card, "GIORNI TROVATI", "-", self.CLR_TEXT)
        self.lbl_kpi_valid = make_kpi(kpi_card, "VALIDI 24H", "-", self.CLR_SUCCESS)
        self.lbl_kpi_incomplete = make_kpi(kpi_card, "INCOMPLETI (<24H)", "-", self.CLR_WARNING)
        self.lbl_kpi_completed = make_kpi(kpi_card, "GIÀ COMPLETATI", "-", self.CLR_INFO)
        self.lbl_kpi_missing = make_kpi(kpi_card, "DA ELABORARE", "-", "#34D399")

        # 4. Table Frame - THEMED IN PURE MODERN DARK
        tbl_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        tbl_card.pack(fill="both", expand=True, padx=16, pady=4)

        t_hdr = ctk.CTkFrame(tbl_card, fg_color="transparent")
        t_hdr.pack(fill="x", padx=16, pady=(8, 4))
        ctk.CTkLabel(t_hdr, text="DETTAGLIO GIORNI E STATO INTELLIGENTE PIPELINE",
                     font=ctk.CTkFont(size=11, weight="bold"), text_color=self.CLR_TEXT_MUTED).pack(side="left")

        # Apply Clam Dark Theme for this Dialog's Treeview
        t_style = ttk.Style()
        try:
            t_style.theme_use("clam")
        except Exception:
            pass
        t_style.configure("Monthly.Treeview",
                          background="#0F172A",
                          foreground="#F8FAFC",
                          fieldbackground="#0F172A",
                          rowheight=26,
                          borderwidth=0,
                          font=("Segoe UI", 10))
        t_style.configure("Monthly.Treeview.Heading",
                          background="#1E293B",
                          foreground="#F8FAFC",
                          relief="flat",
                          font=("Segoe UI", 10, "bold"))
        t_style.map("Monthly.Treeview",
                    background=[("selected", "#2563EB")],
                    foreground=[("selected", "#FFFFFF")])
        t_style.map("Monthly.Treeview.Heading",
                    background=[("active", "#334155")])

        t_wrap = ctk.CTkFrame(tbl_card, fg_color="#0F172A", corner_radius=8)
        t_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        cols = ("date", "hours", "status_orig", "status_pipe", "details")
        self.tree = ttk.Treeview(t_wrap, columns=cols, show="headings", style="Monthly.Treeview", selectmode="browse", height=11)

        self.tree.heading("date", text="Data")
        self.tree.heading("hours", text="Ore 24H")
        self.tree.heading("status_orig", text="File Grezzi")
        self.tree.heading("status_pipe", text="Stato Pipeline")
        self.tree.heading("details", text="Dettagli Integrità / Ore Mancanti")

        self.tree.column("date", width=105, anchor="center")
        self.tree.column("hours", width=75, anchor="center")
        self.tree.column("status_orig", width=145, anchor="center")
        self.tree.column("status_pipe", width=155, anchor="center")
        self.tree.column("details", width=420, anchor="w")

        sb = ttk.Scrollbar(t_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        sb.pack(side="right", fill="y", pady=4, padx=(0, 4))

        self.tree.tag_configure("tag_valid", foreground="#34D399")
        self.tree.tag_configure("tag_incomplete", foreground="#FBBF24")
        self.tree.tag_configure("tag_absent", foreground="#64748B")
        self.tree.tag_configure("tag_completed", foreground="#60A5FA")
        self.tree.tag_configure("tag_todo", foreground="#38BDF8")
        self.tree.tag_configure("tag_running", foreground="#C084FC")
        self.tree.tag_configure("tag_error", foreground="#F87171")

        # 5. Status & Progress Bar
        act_card = ctk.CTkFrame(self, fg_color=self.CLR_CARD, corner_radius=12)
        act_card.pack(fill="x", padx=16, pady=(4, 14))

        s_box = ctk.CTkFrame(act_card, fg_color="transparent")
        s_box.pack(fill="x", padx=16, pady=(8, 4))

        self.status_lbl = ctk.CTkLabel(s_box, text="Pronto. Seleziona il mese e avvia la verifica.",
                                       font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT)
        self.status_lbl.pack(side="left")

        self.progress_bar = ctk.CTkProgressBar(act_card, height=8, corner_radius=4, progress_color=self.CLR_TEAL)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", padx=16, pady=(0, 8))

        # Action Buttons Row
        btn_row = ctk.CTkFrame(act_card, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 10))

        # Left action buttons
        self.btn_run = ctk.CTkButton(btn_row, text="▶  AVVIA PIPELINE GIORNI MANCANTI", height=36,
                                     corner_radius=8, font=ctk.CTkFont(size=12, weight="bold"),
                                     fg_color=self.CLR_TEAL, hover_color=self.CLR_TEAL_HV,
                                     command=self._start_batch_execution)
        self.btn_run.pack(side="left", padx=(0, 6))
        ToolTip(self.btn_run, "Esegue sequenzialmente Fasi 1-4 per tutti i giorni mancanti con dati corretti a 24 ore")

        self.btn_verify = ctk.CTkButton(btn_row, text="📋 Solo Verifica & Salva", height=36,
                                        corner_radius=8, fg_color="#334155", hover_color="#475569",
                                        font=ctk.CTkFont(size=11, weight="bold"),
                                        command=self._verify_and_save_only)
        self.btn_verify.pack(side="left", padx=(0, 6))
        ToolTip(self.btn_verify, "Esegue il controllo integrità 24h e salva i file CSV e JSON senza avviare la pipeline")

        self.btn_open_folder = ctk.CTkButton(btn_row, text="📁 Cartella Mese", height=36, width=120,
                                            corner_radius=8, fg_color="#1E293B", hover_color="#334155",
                                            border_width=1, border_color="#334155",
                                            font=ctk.CTkFont(size=11, weight="bold"),
                                            command=self._open_month_folder)
        self.btn_open_folder.pack(side="left", padx=(0, 6))
        ToolTip(self.btn_open_folder, "Apre la cartella 01_Original_files del mese selezionato in Esplora Risorse")

        self.btn_open_record = ctk.CTkButton(btn_row, text="📄 Registro CSV", height=36, width=120,
                                            corner_radius=8, fg_color="#1E293B", hover_color="#334155",
                                            border_width=1, border_color="#334155",
                                            font=ctk.CTkFont(size=11, weight="bold"),
                                            command=self._open_record_csv)
        self.btn_open_record.pack(side="left", padx=(0, 6))
        ToolTip(self.btn_open_record, "Apre il file CSV del registro di verifica mensile")

        self.btn_open_selective = ctk.CTkButton(btn_row, text="⚡ Esecuzione Selettiva Fasi...", height=36, width=190,
                                               corner_radius=8, fg_color="#6366F1", hover_color="#4F46E5",
                                               font=ctk.CTkFont(size=11, weight="bold"),
                                               command=self.app.open_selective_pipeline_dialog)
        self.btn_open_selective.pack(side="left", padx=(0, 6))
        ToolTip(self.btn_open_selective, "Apri la finestra per eseguire solo specifiche fasi (es. solo 1 e 2, solo 3, ecc.) su un intervallo di date")

        # Right control buttons (close packed first so it is always visible!)
        self.btn_close = ctk.CTkButton(btn_row, text="Chiudi", height=36, width=75,
                                       corner_radius=8, fg_color="#334155", hover_color="#475569",
                                       font=ctk.CTkFont(size=11, weight="bold"),
                                       command=self._on_close)
        self.btn_close.pack(side="right")

        self.btn_stop = ctk.CTkButton(btn_row, text="⏹ Interrompi", height=36, width=95,
                                      corner_radius=8, fg_color="#1E293B", hover_color="#DC2626",
                                      text_color=self.CLR_TEXT_MUTED, border_width=1, border_color="#334155",
                                      state="disabled", font=ctk.CTkFont(size=11, weight="bold"),
                                      command=self._stop)
        self.btn_stop.pack(side="right", padx=(0, 6))
        ToolTip(self.btn_stop, "Interrompe l'elaborazione batch al termine della fase corrente")

        self.after(100, self._scan_month)

    def _get_current_year_month(self):
        y = self.cb_year.get().strip()
        m_name = self.cb_month.get().strip()
        m = self.MONTH_MAP.get(m_name, "10")
        return y, m

    def _scan_month(self):
        if self._running: return
        base = self.app.folder_path.get()
        y, m = self._get_current_year_month()

        self.status_lbl.configure(text=f"Scansione del mese {m}/{y} in corso...")
        self.update_idletasks()

        records, summary = verify_month_original_files(base, y, m)
        self._records = records
        self._summary = summary

        # Update KPIs
        self.lbl_kpi_total.configure(text=str(summary["days_found"]))
        self.lbl_kpi_valid.configure(text=str(summary["valid_24h_days"]))
        self.lbl_kpi_incomplete.configure(text=str(summary["incomplete_days"]))
        self.lbl_kpi_completed.configure(text=str(summary["already_completed"]))
        self.lbl_kpi_missing.configure(text=str(summary["missing_to_process"]))

        self._populate_tree()

        if self.var_save_record.get():
            save_month_verification_record(base, y, m, records, summary)

        self.status_lbl.configure(
            text=f"Mese {m}/{y}: {summary['days_found']} giorni trovati | {summary['valid_24h_days']} validi 24h | {summary['missing_to_process']} da elaborare."
        )

    def _populate_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        hide_absent = self.var_hide_absent.get()
        today_str = datetime.now().strftime("%Y-%m-%d")

        for r in self._records:
            is_present = r.get("folder_exists", False)
            if hide_absent and not is_present:
                continue

            d = r["date"]
            hrs = f"{len(r.get('valid_hours', []))}/24"
            st_orig = r["status_orig"]
            st_pipe = r["pipeline_status"]
            det = r["details"]

            if not is_present:
                tag = "tag_absent"
                if d > today_str:
                    st_orig = "DATA FUTURA"
                    st_pipe = "-"
                    det = "Data futura"
            elif r["is_24h_valid"]:
                tag = "tag_completed" if st_pipe == "COMPLETATO" else "tag_valid"
            else:
                tag = "tag_incomplete"

            self.tree.insert("", "end", iid=d, values=(d, hrs, st_orig, st_pipe, det), tags=(tag,))

    def _verify_and_save_only(self):
        base = self.app.folder_path.get()
        y, m = self._get_current_year_month()
        records, summary = verify_month_original_files(base, y, m)
        csv_p, json_p = save_month_verification_record(base, y, m, records, summary)
        self._scan_month()
        msg_v = (f"Controllo 24 ore completato per {m}/{y}.\n\n"
                 f"Giorni validi 24h: {summary['valid_24h_days']}\n"
                 f"Giorni incompleti: {summary['incomplete_days']}\n"
                 f"Da elaborare: {summary['missing_to_process']}\n\n"
                 f"Registro salvato in:\n{csv_p}")
        messagebox.showinfo("Verifica Completata", msg_v, parent=self)

    def _open_month_folder(self):
        base = self.app.folder_path.get()
        y, m = self._get_current_year_month()
        path = os.path.join(base, "01_Original_files", y, m)
        ok, res = open_path_native(path)
        if not ok:
            messagebox.showwarning("Non Trovata", f"Cartella non esistente o non accessibile:\n{res}", parent=self)

    def _open_record_csv(self):
        base = self.app.folder_path.get()
        y, m = self._get_current_year_month()
        path = os.path.join(base, "01_Original_files", y, m, f"registro_verifica_{y}_{m}.csv")
        ok, res = open_path_native(path)
        if not ok:
            messagebox.showinfo("Registro Non Trovato", "Esegui prima la verifica per generare il file CSV.", parent=self)

    def _stop(self):
        if self._running:
            self._cancel = True
            self.btn_stop.configure(state="disabled", fg_color="#1E293B", text_color=self.CLR_TEXT_MUTED)
            self.status_lbl.configure(text="Arresto in corso al termine della fase attuale...")

    def _on_close(self):
        if self._running:
            if not messagebox.askyesno("Batch in corso", "Un'elaborazione batch è attiva. Vuoi interromperla e chiudere?", parent=self):
                return
            self._cancel = True
        self.destroy()

    def _start_batch_execution(self):
        if self._running: return
        base = self.app.folder_path.get()
        y, m = self._get_current_year_month()

        records, summary = verify_month_original_files(base, y, m)
        self._records = records
        self._summary = summary

        only_24h = self.var_only_24h.get()
        days_to_run = []
        for r in records:
            if not r["folder_exists"]: continue
            if r["pipeline_status"] == "COMPLETATO": continue
            if only_24h and not r["is_24h_valid"]: continue
            days_to_run.append(r["date"])

        if not days_to_run:
            msg = "Nessun giorno mancante da elaborare nel mese selezionato."
            if only_24h and summary["incomplete_days"] > 0 and summary["valid_24h_days"] == summary["already_completed"]:
                msg += "\n(Nota: " + str(summary.get("incomplete_days", 0)) + " giorni presenti sono incompleti/minori di 24 ore).\n"
            messagebox.showinfo("Nessun Giorno da Elaborare", msg, parent=self)
            return

        msg_batch = (f"Trovati {len(days_to_run)} giorni mancanti da elaborare per {m}/{y}.\n\n"
                     f"Per ciascun giorno verranno eseguite in sequenza le 4 fasi:\n"
                     f"1. Estrazione Dati\n"
                     f"2. Merge & Downsample\n"
                     f"3. Panoramica Multi-NCU\n"
                     f"4. 370 Grafici TCU\n\n"
                     f"Continuare?")
        if not messagebox.askyesno("Avvio Batch", msg_batch, parent=self):
            return

        self._running = True
        self._cancel = False
        self.btn_run.configure(state="disabled")
        self.btn_verify.configure(state="disabled")
        self.btn_scan.configure(state="disabled")
        self.btn_stop.configure(state="normal", fg_color=self.CLR_DANGER, hover_color="#B91C1C", text_color="#FFFFFF")
        self.progress_bar.set(0)

        threading.Thread(target=self._worker_batch_run, args=(days_to_run, y, m), daemon=True).start()

    def _worker_batch_run(self, days_to_run, year_str, month_str):
        total_days = len(days_to_run)
        base = self.app.folder_path.get()
        t_batch_start = datetime.now()

        print("\n" + "#" * 65)
        print(f"[{t_batch_start.strftime('%H:%M:%S')}] === AVVIO AUTO-PIPELINE MENSILE ({month_str}/{year_str}) ===")
        print(f"  Giorni totali da elaborare: {total_days}")
        print(f"  Elenco: {', '.join(days_to_run)}")
        print("#" * 65 + "\n")

        success_count = 0
        error_count = 0

        for idx, day_str in enumerate(days_to_run, 1):
            if self._cancel:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] BATCH: Operazione interrotta dall'utente.")
                break

            t_day_start = datetime.now()
            print("\n" + "=" * 60)
            print(f"[{t_day_start.strftime('%H:%M:%S')}] GIORNO {idx}/{total_days} -> {day_str} - AVVIO 4 FASI")
            print("=" * 60)

            self.after(0, lambda d=day_str, i=idx: self._update_day_running_ui(d, i, total_days))

            day_ok = True
            try:
                # FASE 1: Estrazione
                if self._cancel: break
                self.after(0, lambda d=day_str, i=idx: self.status_lbl.configure(
                    text=f"[{i}/{total_days}] {d} - FASE 1: Estrazione dati grezzi in corso..."))
                ok1 = self.app.exec_step1(target_date=day_str, is_batch=True)
                if not ok1 or self._cancel:
                    day_ok = False
                    error_count += 1
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] FASE 1 fallita o incompleta per {day_str}. Giorno interrotto.")
                    self.after(0, lambda d=day_str: self._update_day_error_ui(d))
                    continue

                # FASE 2: Merge & Downsample
                if self._cancel: break
                self.after(0, lambda d=day_str, i=idx: self.status_lbl.configure(
                    text=f"[{i}/{total_days}] {d} - FASE 2: Merge in memoria & 1-minuto in corso..."))
                ok2 = self.app.exec_step2(target_date=day_str, is_batch=True)
                if not ok2 or self._cancel:
                    day_ok = False
                    error_count += 1
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] FASE 2 fallita per {day_str}. Giorno interrotto.")
                    self.after(0, lambda d=day_str: self._update_day_error_ui(d))
                    continue

                # FASE 3: Panoramica NCU 8K
                if self._cancel: break
                self.after(0, lambda d=day_str, i=idx: self.status_lbl.configure(
                    text=f"[{i}/{total_days}] {d} - FASE 3: Panoramica Multi-NCU 8K in corso..."))
                ok3 = self.app.exec_step3(target_date=day_str, is_batch=True)
                if not ok3 or self._cancel:
                    day_ok = False
                    error_count += 1
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] FASE 3 fallita per {day_str}. Giorno interrotto.")
                    self.after(0, lambda d=day_str: self._update_day_error_ui(d))
                    continue

                # FASE 4: 370 Grafici Individuali TCU
                if self._cancel: break
                self.after(0, lambda d=day_str, i=idx: self.status_lbl.configure(
                    text=f"[{i}/{total_days}] {d} - FASE 4: Plotting 370 TCU in corso..."))
                ok4 = self.app.exec_step4(target_date=day_str, is_batch=True)
                if not ok4 or self._cancel:
                    day_ok = False
                    error_count += 1
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] FASE 4 fallita per {day_str}. Giorno interrotto.")
                    self.after(0, lambda d=day_str: self._update_day_error_ui(d))
                    continue

            except Exception as e:
                day_ok = False
                error_count += 1
                print(f"[{datetime.now().strftime('%H:%M:%S')}] ERRORE eccezione durante elaborazione {day_str}: {e}")

            if day_ok:
                success_count += 1
                elapsed = (datetime.now() - t_day_start).total_seconds()
                print("=" * 60)
                print(f"[{datetime.now().strftime('%H:%M:%S')}] GIORNO {idx}/{total_days} -> {day_str} COMPLETATO [{elapsed:.1f}s]")
                print("=" * 60)
                self.after(0, lambda d=day_str, prog=(idx / total_days): self._update_day_completed_ui(d, prog))
            else:
                self.after(0, lambda d=day_str: self._update_day_error_ui(d))

        t_batch_end = datetime.now()
        tot_elapsed = (t_batch_end - t_batch_start).total_seconds()
        print("\n" + "#" * 65)
        print(f"[{t_batch_end.strftime('%H:%M:%S')}] === AUTO-PIPELINE MENSILE CONCLUSA [{tot_elapsed:.1f}s] ===")
        print(f"  Completati con successo: {success_count}/{total_days}")
        if error_count > 0:
            print(f"  Errori riscontrati: {error_count}")
        if self._cancel:
            print("  Stato: Interrotto dall'utente")
        print("#" * 65 + "\n")

        self.after(0, lambda: self._on_batch_finished(success_count, total_days, self._cancel))

    def _update_day_running_ui(self, day_str, idx, total):
        self.status_lbl.configure(text=f"[{idx}/{total}] Elaborazione giorno {day_str}... Fasi 1-4 in esecuzione")
        if self.tree.exists(day_str):
            vals = list(self.tree.item(day_str, "values"))
            if len(vals) >= 4:
                vals[3] = "IN CORSO..."
                self.tree.item(day_str, values=vals, tags=("tag_running",))
        self.app.date_val.set(day_str)

    def _update_day_completed_ui(self, day_str, progress):
        self.progress_bar.set(progress)
        if self.tree.exists(day_str):
            vals = list(self.tree.item(day_str, "values"))
            if len(vals) >= 4:
                vals[3] = "COMPLETATO"
                self.tree.item(day_str, values=vals, tags=("tag_completed",))

    def _update_day_error_ui(self, day_str):
        if self.tree.exists(day_str):
            vals = list(self.tree.item(day_str, "values"))
            if len(vals) >= 4:
                vals[3] = "ERRORE"
                self.tree.item(day_str, values=vals, tags=("tag_error",))

    def _on_batch_finished(self, success_count, total_days, was_cancelled):
        self._running = False
        self._cancel = False
        self.btn_run.configure(state="normal")
        self.btn_verify.configure(state="normal")
        self.btn_scan.configure(state="normal")
        self.btn_stop.configure(state="disabled", fg_color="#1E293B", text_color=self.CLR_TEXT_MUTED)

        self._scan_month()
        self.app.root.after(0, self.app.check_status)

        if was_cancelled:
            self.status_lbl.configure(text=f"Batch interrotto. Giorni completati: {success_count}/{total_days}")
            messagebox.showwarning("Interrotto", f"Elaborazione batch interrotta dall'utente.\nGiorni completati: {success_count}/{total_days}", parent=self)
        else:
            self.status_lbl.configure(text=f"Elaborazione mensile completata con successo! Giorni elaborati: {success_count}/{total_days}")
            messagebox.showinfo("Completato", f"Elaborazione mensile completata con successo!\nGiorni elaborati: {success_count}/{total_days}", parent=self)

class ModernTextRedirector:
    def __init__(self, widget):
        self.widget = widget
        self.terminal = sys.__stdout__

    def write(self, s):
        try:
            self.widget.insert("end", s)
            self.widget.see("end")
        except Exception:
            pass
        if self.terminal:
            try:
                self.terminal.write(s)
                self.terminal.flush()
            except Exception:
                pass

    def flush(self):
        if self.terminal:
            try:
                self.terminal.flush()
            except Exception:
                pass


class ModernTrackerSuiteApp:
    CLR_BG = "#0B0F17"
    CLR_CARD = "#1E293B"
    CLR_CARD_BORDER = "#334155"
    CLR_PRIMARY = "#2563EB"
    CLR_PRIMARY_HV = "#1D4ED8"
    CLR_SUCCESS = "#10B981"
    CLR_WARNING = "#F59E0B"
    CLR_DANGER = "#EF4444"
    CLR_TEXT = "#F8FAFC"
    CLR_TEXT_MUTED = "#94A3B8"

    def __init__(self, root):
        self.root = root
        self.root.title("GET - SCADA Tracker Suite v3.3 Pro")
        win_w, win_h = 1200, 920
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        win_w = min(win_w, max(1120, sw - 60))
        win_h = min(win_h, max(760, sh - 80))
        x = max(0, (sw - win_w) // 2)
        y = max(0, (sh - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{x}+{y}")
        self.root.minsize(1080, 780)
        self.root.configure(fg_color=self.CLR_BG)

        # Dynamically detect logical CPU cores and calculate 4 quartiles (25%, 50%, 75%, 100%)
        self.total_cores = max(1, multiprocessing.cpu_count())
        q25 = max(1, round(self.total_cores * 0.25))
        q50 = max(1, round(self.total_cores * 0.50))
        q75 = max(1, round(self.total_cores * 0.75))
        q100 = self.total_cores

        quartile_map = {}
        for count, label in [(q25, f"{q25} (25%)"), (q50, f"{q50} (50%)"),
                             (q75, f"{q75} (75%)"), (q100, f"{q100} (100% Max)")]:
            quartile_map[count] = label

        self.core_options = list(quartile_map.values())
        self.cpu_cores = q75
        self.default_core_str = quartile_map[q75]

        # Load App Logo and set Windows Icon
        self.logo_image = None
        logo_ico = get_resource_path(os.path.join("assets", "tracker_suite_logo.ico"))
        logo_png = get_resource_path(os.path.join("assets", "tracker_suite_logo.png"))

        if os.path.isfile(logo_ico):
            try:
                self.root.iconbitmap(logo_ico)
            except Exception:
                pass

        if os.path.isfile(logo_png):
            try:
                from PIL import Image
                pil_logo = Image.open(logo_png)
                self.logo_image = ctk.CTkImage(light_image=pil_logo, dark_image=pil_logo, size=(36, 36))
            except Exception:
                pass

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
        self._cached_step1_dfs = []
        self._status_badges = {}

        self._build_modern_ui()
        sys.stdout = ModernTextRedirector(self.log_text)
        print("=== GET - SCADA Tracker Suite v3.3 Pro ===")
        print(f"Cores: {self.cpu_cores} | Active Date: {self.date_val.get()}")

        self._date_after_id = None
        self.var_year.trace_add("write", self.update_date_str)
        self.var_month.trace_add("write", self.update_date_str)
        self.var_day.trace_add("write", self.update_date_str)
        self.folder_path.trace_add("write", lambda *a: self.root.after(300, self._on_date_or_root_changed))
        self.date_val.trace_add("write", self._trigger_date_changed)

        self.root.after(400, self.check_status)

    def _trigger_date_changed(self, *args):
        if hasattr(self, "_date_after_id") and self._date_after_id:
            try:
                self.root.after_cancel(self._date_after_id)
            except Exception:
                pass
        self._date_after_id = self.root.after(200, self._on_date_or_root_changed)

    def update_date_str(self, *args):
        y = self.var_year.get().strip()
        m = self.var_month.get().strip().zfill(2)
        d = self.var_day.get().strip().zfill(2)
        new_val = f"{y}-{m}-{d}"
        self.date_val.set(new_val)
        if hasattr(self, "hero_date_pill") and self.hero_date_pill is not None:
            self.hero_date_pill.configure(text=f"Data Selezionata: {new_val}")

    def _on_date_or_root_changed(self):
        if hasattr(self, "hero_date_pill") and self.hero_date_pill is not None:
            self.hero_date_pill.configure(text=f"Data Selezionata: {self.date_val.get()}")
        self.check_status()

    def _build_modern_ui(self):
        # 1. TOP HEADER APP BAR
        hdr_frame = ctk.CTkFrame(self.root, fg_color=self.CLR_CARD, corner_radius=12, height=64)
        hdr_frame.pack(fill="x", padx=16, pady=(10, 6))
        hdr_frame.pack_propagate(False)

        # Right Controls (packed right first to guarantee full visibility without truncation)
        right_ctrls = ctk.CTkFrame(hdr_frame, fg_color="transparent")
        right_ctrls.pack(side="right", padx=16, fill="y")

        ctk.CTkLabel(right_ctrls, text="Core CPU:", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(side="left", padx=(0, 6))
        self.core_menu = ctk.CTkOptionMenu(right_ctrls, values=self.core_options, width=110, height=28,
                                           corner_radius=8, fg_color="#0F172A", button_color="#334155",
                                           command=self._on_core_changed)
        self.core_menu.set(self.default_core_str)
        self.core_menu.pack(side="left", padx=(0, 10))
        ToolTip(self.core_menu, "Seleziona la percentuale di core CPU logici da dedicare ai calcoli paralleli")

        self.net_badge = ctk.CTkLabel(right_ctrls, text="● Rete Connessa", font=ctk.CTkFont(size=11, weight="bold"),
                                      text_color=self.CLR_SUCCESS)
        self.net_badge.pack(side="left", padx=(0, 10))
        ToolTip(self.net_badge, "Stato connettività verso la cartella condivisa di rete SMB")

        self.btn_guide = ctk.CTkButton(right_ctrls, text="📖 Guida Utente", width=120, height=28, corner_radius=8,
                                       fg_color="#1E293B", border_width=1, border_color="#334155", hover_color="#334155",
                                       font=ctk.CTkFont(size=11, weight="bold"),
                                       command=self.open_user_guide)
        self.btn_guide.pack(side="left")
        ToolTip(self.btn_guide, "Apre la Guida Utente interattiva in HTML nel browser predefinito")

        # Left Brand
        left_brand = ctk.CTkFrame(hdr_frame, fg_color="transparent")
        left_brand.pack(side="left", padx=16, fill="y")

        if self.logo_image:
            ctk.CTkLabel(left_brand, text="", image=self.logo_image).pack(side="left", padx=(0, 10))

        ctk.CTkLabel(left_brand, text="GET TRACKER SUITE", font=ctk.CTkFont(size=18, weight="bold"),
                     text_color=self.CLR_TEXT).pack(side="left", padx=(0, 8))

        v_pill = ctk.CTkFrame(left_brand, fg_color=self.CLR_PRIMARY, corner_radius=6)
        v_pill.pack(side="left", padx=(0, 10))
        ctk.CTkLabel(v_pill, text="v3.3 PRO", font=ctk.CTkFont(size=10, weight="bold"),
                     text_color="#FFFFFF").pack(padx=6, pady=2)

        ctk.CTkLabel(left_brand, text="| Mazara del Vallo PV Plant",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED).pack(side="left")

        # 2. WORKSPACE CONFIGURATION CARD
        cfg_card = ctk.CTkFrame(self.root, fg_color=self.CLR_CARD, corner_radius=12)
        cfg_card.pack(fill="x", padx=16, pady=(0, 6))

        # Row 1: Folder Path
        r1 = ctk.CTkFrame(cfg_card, fg_color="transparent")
        r1.pack(fill="x", padx=16, pady=(10, 4))
        ctk.CTkLabel(r1, text="Cartella Progetto:", font=ctk.CTkFont(size=12, weight="bold"),
                     width=115, anchor="w", text_color=self.CLR_TEXT).pack(side="left")
        e_path = ctk.CTkEntry(r1, textvariable=self.folder_path, height=32, corner_radius=8,
                              fg_color="#0F172A", border_color=self.CLR_CARD_BORDER, font=ctk.CTkFont(size=11))
        e_path.pack(side="left", fill="x", expand=True, padx=(4, 8))
        btn_browse = ctk.CTkButton(r1, text="Sfoglia...", width=95, height=32, corner_radius=8, fg_color="#334155",
                                  hover_color="#475569", command=self.browse)
        btn_browse.pack(side="left")
        ToolTip(btn_browse, "Seleziona la cartella principale del progetto contenente i dati SCADA")

        # Row 2: Date Selector & Quick Actions
        r2 = ctk.CTkFrame(cfg_card, fg_color="transparent")
        r2.pack(fill="x", padx=16, pady=(0, 10))
        ctk.CTkLabel(r2, text="Data Analisi:", font=ctk.CTkFont(size=12, weight="bold"),
                     width=115, anchor="w", text_color=self.CLR_TEXT).pack(side="left")

        date_box = ctk.CTkFrame(r2, fg_color="#0F172A", corner_radius=8, border_width=1, border_color=self.CLR_CARD_BORDER)
        date_box.pack(side="left", padx=(4, 8))
        ctk.CTkEntry(date_box, textvariable=self.var_year, width=48, height=30, border_width=0,
                     fg_color="transparent", justify="center", font=ctk.CTkFont(family="Consolas", size=12)).pack(side="left", padx=2)
        ctk.CTkLabel(date_box, text="-", text_color=self.CLR_TEXT_MUTED).pack(side="left")
        ctk.CTkEntry(date_box, textvariable=self.var_month, width=32, height=30, border_width=0,
                     fg_color="transparent", justify="center", font=ctk.CTkFont(family="Consolas", size=12)).pack(side="left", padx=2)
        ctk.CTkLabel(date_box, text="-", text_color=self.CLR_TEXT_MUTED).pack(side="left")
        ctk.CTkEntry(date_box, textvariable=self.var_day, width=32, height=30, border_width=0,
                     fg_color="transparent", justify="center", font=ctk.CTkFont(family="Consolas", size=12)).pack(side="left", padx=2)

        btn_cal = ctk.CTkButton(r2, text="Calendario", width=85, height=32, corner_radius=8, fg_color="#334155",
                                hover_color="#475569", command=self.open_calendar)
        btn_cal.pack(side="left", padx=(0, 4))
        ToolTip(btn_cal, "Apre il calendario grafico per selezionare rapidamente la data d'analisi")

        btn_prev = ctk.CTkButton(r2, text="◀", width=36, height=32, corner_radius=8, fg_color="#1E293B",
                                 border_width=1, border_color=self.CLR_CARD_BORDER, hover_color="#334155",
                                 font=ctk.CTkFont(size=12, weight="bold"), command=self._prev_day)
        btn_prev.pack(side="left", padx=(0, 4))
        ToolTip(btn_prev, "Giorno precedente (◀) - Cambia data rapidamente")

        btn_next = ctk.CTkButton(r2, text="▶", width=36, height=32, corner_radius=8, fg_color="#1E293B",
                                 border_width=1, border_color=self.CLR_CARD_BORDER, hover_color="#334155",
                                 font=ctk.CTkFont(size=12, weight="bold"), command=self._next_day)
        btn_next.pack(side="left", padx=(0, 8))
        ToolTip(btn_next, "Giorno successivo (▶) - Cambia data rapidamente")

        btn_yest = ctk.CTkButton(r2, text="Ieri", width=50, height=32, corner_radius=8, fg_color="#1E293B",
                                 border_width=1, border_color=self.CLR_CARD_BORDER, hover_color="#334155",
                                 command=self._set_yesterday)
        btn_yest.pack(side="left", padx=(0, 6))
        ToolTip(btn_yest, "Imposta la data al giorno precedente")

        btn_today = ctk.CTkButton(r2, text="Oggi", width=50, height=32, corner_radius=8, fg_color="#1E293B",
                                  border_width=1, border_color=self.CLR_CARD_BORDER, hover_color="#334155",
                                  command=self._set_today)
        btn_today.pack(side="left", padx=(0, 8))
        ToolTip(btn_today, "Imposta la data al giorno odierno")

        btn_check = ctk.CTkButton(r2, text="Aggiorna Stato", width=105, height=32, corner_radius=8, fg_color="#1E293B",
                                  border_width=1, border_color=self.CLR_CARD_BORDER, hover_color="#334155",
                                  command=self.check_status)
        btn_check.pack(side="left")
        ToolTip(btn_check, "Scansiona le cartelle su disco e aggiorna i badge di stato delle 5 fasi")

        # Right Action Buttons
        btn_adv = ctk.CTkButton(r2, text="Impostazioni", width=95, height=32, corner_radius=8, fg_color="#334155",
                                hover_color="#475569", command=self.open_advanced)
        btn_adv.pack(side="right")
        ToolTip(btn_adv, "Configura le soglie critiche di angolo (default 28°) e deviazione ammessa")

        btn_multi = ctk.CTkButton(r2, text="Grafici Multi-giorno", width=140, height=32, corner_radius=8,
                                  fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV,
                                  font=ctk.CTkFont(weight="bold"), command=self.open_multiday)
        btn_multi.pack(side="right", padx=(0, 8))
        ToolTip(btn_multi, "Apre lo strumento di generazione trend multi-data per intero impianto o singoli tracker")

        # 3. TABVIEW (Pipeline / Diagnostics / Console)
        self.tabs = ctk.CTkTabview(self.root, corner_radius=12, fg_color=self.CLR_CARD,
                                  segmented_button_selected_color=self.CLR_PRIMARY,
                                  segmented_button_selected_hover_color=self.CLR_PRIMARY_HV)
        self.tabs.pack(fill="both", expand=True, padx=16, pady=(2, 8))

        tab_pipe = self.tabs.add("Vista Pipeline")
        tab_dash = self.tabs.add("Diagnostica Impianto")
        tab_log  = self.tabs.add("Console di Sistema")

        self._build_pipeline_tab(tab_pipe)
        self._build_dashboard_tab(tab_dash)
        self._build_console_tab(tab_log)

    def _build_pipeline_tab(self, parent):
        tab_box = ctk.CTkFrame(parent, fg_color="transparent")
        tab_box.pack(fill="both", expand=True, padx=8, pady=4)

        # 1. HERO BANNER: ONE CLICK RUN ALL
        hero = ctk.CTkFrame(tab_box, fg_color="#0F172A", corner_radius=12, border_width=1, border_color=self.CLR_PRIMARY)
        hero.pack(fill="x", pady=(0, 4))

        h_in = ctk.CTkFrame(hero, fg_color="transparent")
        h_in.pack(fill="x", padx=18, pady=8)

        h_txt = ctk.CTkFrame(h_in, fg_color="transparent")
        h_txt.pack(side="left", fill="y")
        ctk.CTkLabel(h_txt, text="ESECUZIONE PIPELINE AUTOMATICA", font=ctk.CTkFont(size=15, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w")
        ctk.CTkLabel(h_txt, text="Elabora sequenzialmente: Estrazione -> Merge In-Memory -> Panoramica NCU -> 370 Grafici",
                     font=ctk.CTkFont(size=11), text_color=self.CLR_TEXT_MUTED).pack(anchor="w", pady=(2, 4))

        self.hero_date_pill = ctk.CTkLabel(h_txt, text=f"Data Selezionata: {self.date_val.get()}",
                                          font=ctk.CTkFont(size=10, weight="bold"), text_color="#38BDF8")
        self.hero_date_pill.pack(anchor="w")

        btn_box = ctk.CTkFrame(h_in, fg_color="transparent")
        btn_box.pack(side="right", fill="y", padx=(8, 0))

        self.btn_quick = ctk.CTkButton(btn_box, text="▶  AVVIA PIPELINE GIORNO", height=36, width=250,
                                       corner_radius=8, font=ctk.CTkFont(size=12, weight="bold"),
                                       fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV,
                                       command=self.run_quick_all)
        self.btn_quick.pack(pady=(0, 6))
        ToolTip(self.btn_quick, "Elaborazione rapida sequenziale del giorno attivo: Estrazione -> Merge in memoria -> Panoramica 8K -> 370 Grafici")

        self.btn_month_pipeline = ctk.CTkButton(btn_box, text="📅  AUTO-PIPELINE MENSILE ▾", height=34, width=250,
                                                corner_radius=8, font=ctk.CTkFont(size=11, weight="bold"),
                                                fg_color="#0D9488", hover_color="#0F766E",
                                                command=self.open_monthly_pipeline_dialog)
        self.btn_month_pipeline.pack(pady=(0, 6))
        ToolTip(self.btn_month_pipeline, "Verifica dati grezzi 24h per l'intero mese, salva il registro ed esegue automaticamente le 4 fasi per tutti i giorni mancanti")

        self.btn_selective_pipeline = ctk.CTkButton(btn_box, text="⚡  PIPELINE DATE & FASI ▾", height=34, width=250,
                                                    corner_radius=8, font=ctk.CTkFont(size=11, weight="bold"),
                                                    fg_color="#6366F1", hover_color="#4F46E5",
                                                    command=self.open_selective_pipeline_dialog)
        self.btn_selective_pipeline.pack()
        ToolTip(self.btn_selective_pipeline, "Esecuzione selettiva su intervallo date: scegli quali fasi eseguire (es. solo 1 e 2, solo 3, ecc.) con opzione sostituzione o .backup")

        # 2. Progress Bar
        self.progress_bar = ctk.CTkProgressBar(tab_box, height=8, corner_radius=4, progress_color=self.CLR_PRIMARY)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", pady=(0, 4))

        # 3. COMPACT MANUAL STAGES PANEL (Pixel-aligned columns)
        stages_card = ctk.CTkFrame(tab_box, fg_color="#182234", corner_radius=10, border_width=1, border_color="#26354A")
        stages_card.pack(fill="x", pady=(0, 4))

        # Header
        stg_hdr = ctk.CTkFrame(stages_card, fg_color="transparent")
        stg_hdr.pack(fill="x", padx=16, pady=(6, 2))
        ctk.CTkLabel(stg_hdr, text="FASI ESECUTIVE MANUALI",
                     font=ctk.CTkFont(size=11, weight="bold"), text_color=self.CLR_TEXT_MUTED).pack(side="left")
        btn_stg_sel = ctk.CTkButton(stg_hdr, text="⚡ Range Date & Fasi Selettive...", height=24, width=205,
                                    corner_radius=6, font=ctk.CTkFont(size=10, weight="bold"),
                                    fg_color="#334155", hover_color="#475569",
                                    command=self.open_selective_pipeline_dialog)
        btn_stg_sel.pack(side="right")
        ToolTip(btn_stg_sel, "Apri la finestra per eseguire solo specifiche fasi (es. solo 1 e 2, solo 3, ecc.) su un intervallo di date")

        stages = [
            ("step1", "FASE 1: ESTRAZIONE DATI", "Stream buffer 16MB da file grezzi", self.run_step1),
            ("step2", "FASE 2: MERGE & DOWNSAMPLE", "Unione 1-minuto con filtraggio errori com.", self.run_step2),
            ("step3", "FASE 3: PANORAMICA MULTI-NCU", "Grafici d'insieme NCU 1,2,3 e ALL", self.run_step3),
            ("step4", "FASE 4: GRAFICI INDIVIDUALI", "Plot parallelo per 370 tracker TCU", self.run_step4),
            ("step5", "FASE 5: DIAGNOSTICA HEALTH CHECK", "Audit stalli 31.7°, vento ed anomalie", self.run_step5),
        ]

        for code, title, sub, cmd in stages:
            row = ctk.CTkFrame(stages_card, fg_color="transparent", height=30)
            row.pack(fill="x", padx=16, pady=1)

            left_box = ctk.CTkFrame(row, fg_color="transparent")
            left_box.pack(side="left", fill="y")
            
            # Fixed width title for razor-sharp column alignment of subtitles
            ctk.CTkLabel(left_box, text=title, font=ctk.CTkFont(size=11, weight="bold"),
                         width=255, anchor="w", text_color=self.CLR_TEXT).pack(side="left")
            ctk.CTkLabel(left_box, text=f"|  {sub}", font=ctk.CTkFont(size=10),
                         text_color=self.CLR_TEXT_MUTED).pack(side="left")

            right_box = ctk.CTkFrame(row, fg_color="transparent")
            right_box.pack(side="right", fill="y")

            badge_frame = ctk.CTkFrame(right_box, fg_color="#0F172A", corner_radius=6, border_width=1, border_color="#334155", width=110, height=26)
            badge_frame.pack_propagate(False)
            badge_frame.pack(side="left", padx=(0, 10))
            badge = ctk.CTkLabel(badge_frame, text="DA ESEGUIRE", font=ctk.CTkFont(size=10, weight="bold"),
                                 text_color=self.CLR_TEXT_MUTED, anchor="center")
            badge.pack(expand=True)
            self._status_badges[code] = badge

            btn = ctk.CTkButton(right_box, text="Esegui", width=75, height=25, corner_radius=6,
                                font=ctk.CTkFont(size=11), fg_color="#334155", hover_color="#475569", command=cmd)
            btn.pack(side="left")
            stage_tooltips = {
                "step1": "Estrae gli angoli Target e Actual dai 24 file orari grezzi con buffer 16MB",
                "step2": "Filtra anomalie di comunicazione SCADA e calcola i valori medi al minuto",
                "step3": "Genera le panoramiche 8K Ultra HD per tutte le NCU ed esporta i record sotto soglia",
                "step4": "Elabora in parallelo i grafici individuali con orari di tracking per i 370 tracker TCU",
                "step5": "Esegue l'audit diagnostico completo (stalli 31.7°, interventi vento, errori telemetria)"
            }
            ToolTip(btn, stage_tooltips.get(code, "Esegui questa fase"))

        ctk.CTkFrame(stages_card, fg_color="transparent", height=4).pack()

        # 4. REPORT GENERATION CARD (3-Column Symmetrical Stacked Layout: PDF / Word / Template)
        rep_card = ctk.CTkFrame(tab_box, fg_color="#182234", corner_radius=10, border_width=1, border_color="#26354A")
        rep_card.pack(fill="x", pady=4)
        r_in = ctk.CTkFrame(rep_card, fg_color="transparent")
        r_in.pack(fill="x", padx=16, pady=8)

        ctk.CTkLabel(r_in, text="REPORTISTICA E DOCUMENTI DI USCITA", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=self.CLR_TEXT).pack(anchor="w", pady=(0, 6))

        cols_box = ctk.CTkFrame(r_in, fg_color="transparent")
        cols_box.pack(fill="x")
        cols_box.grid_columnconfigure((0, 1, 2), weight=1, uniform="report_cols")

        # ==================== COLUMN 1: PDF REPORTS ====================
        c_pdf = ctk.CTkFrame(cols_box, fg_color="#0F172A", corner_radius=8, border_width=1, border_color="#334155")
        c_pdf.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        c_pdf_hdr = ctk.CTkFrame(c_pdf, fg_color="transparent")
        c_pdf_hdr.pack(fill="x", padx=12, pady=(6, 4))
        ctk.CTkLabel(c_pdf_hdr, text="DOCUMENTI PDF", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#38BDF8").pack(side="left")

        b_pdf1 = ctk.CTkButton(c_pdf, text="PDF Campione (5 TCU + NCU + Tot)", fg_color="#1E293B",
                               hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                               command=self.run_pdf_random)
        b_pdf1.pack(fill="x", padx=10, pady=(0, 4))
        ToolTip(b_pdf1, "Genera dossier PDF con panoramiche Totale/NCU e 5 grafici TCU a campione per ciascun NCU")

        b_pdf2 = ctk.CTkButton(c_pdf, text="PDF Completo (Tutti TCU + NCU + Tot)", fg_color="#1E293B",
                               hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                               command=self.run_pdf_full)
        b_pdf2.pack(fill="x", padx=10, pady=(0, 8))
        ToolTip(b_pdf2, "Genera dossier PDF completo con tutte le panoramiche Totale/NCU e tutti i 370 grafici TCU")

        # ==================== COLUMN 2: WORD REPORTS ====================
        c_word = ctk.CTkFrame(cols_box, fg_color="#0F172A", corner_radius=8, border_width=1, border_color="#334155")
        c_word.grid(row=0, column=1, sticky="nsew", padx=3)

        c_word_hdr = ctk.CTkFrame(c_word, fg_color="transparent")
        c_word_hdr.pack(fill="x", padx=12, pady=(6, 4))
        ctk.CTkLabel(c_word_hdr, text="RELAZIONI WORD (.DOCX)", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#60A5FA").pack(side="left")

        b_doc1 = ctk.CTkButton(c_word, text="Word (5 TCU + NCU + Tot)", fg_color="#1E293B",
                               hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                               command=self.run_official_report_sample)
        b_doc1.pack(fill="x", padx=10, pady=(0, 4))
        ToolTip(b_doc1, "Genera relazione Word (.docx) con panoramiche e 5 grafici TCU a campione per ciascun NCU")

        b_doc2 = ctk.CTkButton(c_word, text="Word Completo (Tutti TCU + NCU + Tot)", fg_color="#1E293B",
                               hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                               command=self.run_official_report)
        b_doc2.pack(fill="x", padx=10, pady=(0, 8))
        ToolTip(b_doc2, "Genera relazione Word (.docx) completa con tutte le panoramiche e tutti i 370 grafici TCU")

        # ==================== COLUMN 3: TEMPLATE & OUTPUT ====================
        c_tpl = ctk.CTkFrame(cols_box, fg_color="#0F172A", corner_radius=8, border_width=1, border_color="#334155")
        c_tpl.grid(row=0, column=2, sticky="nsew", padx=(6, 0))

        c_tpl_hdr = ctk.CTkFrame(c_tpl, fg_color="transparent")
        c_tpl_hdr.pack(fill="x", padx=12, pady=(6, 4))
        ctk.CTkLabel(c_tpl_hdr, text="MODELLO WORD & ARCHIVIO", font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#A78BFA").pack(side="left")

        b_tpl = ctk.CTkButton(c_tpl, text="Modello Word Template (.docx)", fg_color="#1E293B",
                              hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                              command=self.open_word_template_file)
        b_tpl.pack(fill="x", padx=10, pady=(0, 4))
        ToolTip(b_tpl, "Apre il file modello Microsoft Word (YYYY.MM.DD - Report Tracker.docx) utilizzato per generare i report")

        b_out = ctk.CTkButton(c_tpl, text="Apri Cartella Output Report", fg_color="#1E293B",
                              hover_color="#334155", height=34, corner_radius=6, font=ctk.CTkFont(size=11, weight="bold"),
                              command=self.open_report_output_folder)
        b_out.pack(fill="x", padx=10, pady=(0, 8))
        ToolTip(b_out, "Apre la cartella di output (05_Tracker_Report_PDF) per accedere direttamente ai file generati")

    def _build_dashboard_tab(self, parent):
        top_bar = ctk.CTkFrame(parent, fg_color="#0F172A", corner_radius=10)
        top_bar.pack(fill="x", padx=12, pady=(10, 6))

        tb_in = ctk.CTkFrame(top_bar, fg_color="transparent")
        tb_in.pack(fill="x", padx=14, pady=10)

        self.dash_label = ctk.CTkLabel(tb_in, text="Nessun Health Check eseguito per questa data.",
                                      font=ctk.CTkFont(size=13, weight="bold"), text_color=self.CLR_TEXT)
        self.dash_label.pack(side="left")

        btn_exp = ctk.CTkButton(tb_in, text="Esporta Tabella CSV", width=140, height=32, corner_radius=8,
                                fg_color=self.CLR_PRIMARY, hover_color=self.CLR_PRIMARY_HV,
                                command=self.export_health_csv)
        btn_exp.pack(side="right")
        ToolTip(btn_exp, "Esporta le anomalie diagnostiche rilevate per la data selezionata in file CSV")

        # Treeview styled frame for health issues
        table_frame = ctk.CTkFrame(parent, fg_color="#0F172A", corner_radius=10)
        table_frame.pack(fill="both", expand=True, padx=12, pady=6)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Modern.Treeview", background="#0F172A", foreground="#F8FAFC", fieldbackground="#0F172A",
                        rowheight=26, font=("Segoe UI", 10))
        style.configure("Modern.Treeview.Heading", background="#1E293B", foreground="#F8FAFC", font=("Segoe UI", 10, "bold"))
        style.map("Modern.Treeview", background=[("selected", "#2563EB")], foreground=[("selected", "#FFFFFF")])

        cols = ("NCU", "TCU", "Tipo", "Severita", "Dettaglio")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", style="Modern.Treeview")
        self.tree.heading("NCU", text="NCU")
        self.tree.heading("TCU", text="TCU")
        self.tree.heading("Tipo", text="Tipo Anomalia")
        self.tree.heading("Severita", text="Severita")
        self.tree.heading("Dettaglio", text="Dettaglio & Valori")

        self.tree.column("NCU", width=60, anchor="center")
        self.tree.column("TCU", width=70, anchor="center")
        self.tree.column("Tipo", width=150, anchor="center")
        self.tree.column("Severita", width=110, anchor="center")
        self.tree.column("Dettaglio", width=480, anchor="w")

        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        vsb.pack(side="right", fill="y", padx=(0, 4), pady=4)

        self.tree.bind("<Double-1>", self.on_dash_double_click)

        self.tree.tag_configure("stuck", foreground="#EF4444")
        self.tree.tag_configure("wind", foreground="#38BDF8")
        self.tree.tag_configure("nodata", foreground="#CBD5E1")
        self.tree.tag_configure("comm", foreground="#F59E0B")
        self.tree.tag_configure("jump", foreground="#EAB308")
        self.tree.tag_configure("low", foreground="#A855F7")

    def _build_console_tab(self, parent):
        ctrls = ctk.CTkFrame(parent, fg_color="transparent")
        ctrls.pack(fill="x", padx=12, pady=(10, 4))

        ctk.CTkLabel(ctrls, text="CONSOLE OUTPUT DI SISTEMA", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=self.CLR_TEXT_MUTED).pack(side="left")

        btn_clr_c = ctk.CTkButton(ctrls, text="Pulisci Console", width=110, height=28, corner_radius=6,
                                fg_color="#334155", hover_color="#475569", command=self._clear_console)
        btn_clr_c.pack(side="right")
        ToolTip(btn_clr_c, "Cancella la cronologia dei messaggi registrati nella console")

        btn_cpy_c = ctk.CTkButton(ctrls, text="Copia Tutto", width=90, height=28, corner_radius=6,
                                fg_color="#334155", hover_color="#475569", command=self._copy_console)
        btn_cpy_c.pack(side="right", padx=6)
        ToolTip(btn_cpy_c, "Copia l'intero testo dei log negli appunti di sistema")

        self.log_text = ctk.CTkTextbox(parent, corner_radius=10, fg_color="#080C14",
                                      font=ctk.CTkFont(family="Consolas", size=11), text_color="#E2E8F0")
        self.log_text.pack(fill="both", expand=True, padx=12, pady=(0, 10))

    def _clear_console(self):
        self.log_text.delete("1.0", "end")

    def _copy_console(self):
        content = self.log_text.get("1.0", "end")
        self.root.clipboard_clear()
        self.root.clipboard_append(content)

    def _on_core_changed(self, choice):
        try:
            self.cpu_cores = int(choice.split()[0])
        except (ValueError, IndexError):
            self.cpu_cores = self.total_cores
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Core CPU impostati su: {self.cpu_cores} / {self.total_cores} disponibili")

    def _set_today(self):
        t = datetime.now()
        self.var_year.set(str(t.year))
        self.var_month.set(str(t.month).zfill(2))
        self.var_day.set(str(t.day).zfill(2))

    def _set_yesterday(self):
        y = datetime.now() - timedelta(days=1)
        self.var_year.set(str(y.year))
        self.var_month.set(str(y.month).zfill(2))
        self.var_day.set(str(y.day).zfill(2))

    def _prev_day(self):
        try:
            y = int(self.var_year.get().strip())
            m = int(self.var_month.get().strip())
            d = int(self.var_day.get().strip())
            dt = datetime(y, m, d) - timedelta(days=1)
            self.var_year.set(str(dt.year))
            self.var_month.set(str(dt.month).zfill(2))
            self.var_day.set(str(dt.day).zfill(2))
        except Exception:
            self._set_yesterday()

    def _next_day(self):
        try:
            y = int(self.var_year.get().strip())
            m = int(self.var_month.get().strip())
            d = int(self.var_day.get().strip())
            dt = datetime(y, m, d) + timedelta(days=1)
            self.var_year.set(str(dt.year))
            self.var_month.set(str(dt.month).zfill(2))
            self.var_day.set(str(dt.day).zfill(2))
        except Exception:
            self._set_today()

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.folder_path.get())
        if d:
            self.folder_path.set(d)
            self._on_date_or_root_changed()

    def open_advanced(self):
        ModernAdvancedSettingsDialog(self.root, self)

    def open_multiday(self):
        ModernMultiDayPlotDialog(self.root, self)

    def open_user_guide(self):
        guide_path = get_resource_path("GUIDA_UTENTE.html")
        if guide_path and os.path.isfile(guide_path):
            import webbrowser
            webbrowser.open(f"file:///{os.path.abspath(guide_path).replace(os.sep, '/')}")
        else:
            messagebox.showerror("Guida Non Trovata", "Il file GUIDA_UTENTE.html non e stato trovato.", parent=self.root)

    def _ui_error(self, title, msg):
        self.root.after(0, lambda: messagebox.showerror(title, msg, parent=self.root))

    def _ui_warning(self, title, msg):
        self.root.after(0, lambda: messagebox.showwarning(title, msg, parent=self.root))

    def _ui_info(self, title, msg):
        self.root.after(0, lambda: messagebox.showinfo(title, msg, parent=self.root))

    def _set_progress(self, fraction):
        self.root.after(0, lambda: self.progress_bar.set(fraction))

    # Note: Pipeline buttons are not currently disabled during execution;
    # concurrent runs of Step 1 and Step 2 could race on _cached_step1_dfs.
    def run_thread(self, target):
        threading.Thread(target=target, daemon=True).start()

    def open_calendar(self):
        try:
            y = int(self.var_year.get())
            m = int(self.var_month.get())
            d = int(self.var_day.get())
        except Exception:
            today = datetime.now()
            y, m, d = today.year, today.month, today.day

        def _on_picked(date_str):
            parts = date_str.split("-")
            if len(parts) == 3:
                self.var_year.set(parts[0])
                self.var_month.set(parts[1])
                self.var_day.set(parts[2])
                self.update_date_str()
                self.check_status()

        ModernCalendarPopup(self.root, y, m, d, _on_picked)

    def check_status(self):
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]

        # Check Step 1
        orig_dir = os.path.join(base, "01_Original_files", y, m, date)
        step1_badge = self._status_badges.get("step1")
        if step1_badge:
            has_orig = os.path.isdir(orig_dir) and len(glob.glob(os.path.join(orig_dir, "*.*"))) > 0
            down_dir = os.path.join(base, "02_DownSampled_Files", y, m, date)
            has_down = os.path.isdir(down_dir) and len(glob.glob(os.path.join(down_dir, "*.csv"))) > 0
            if has_down:
                step1_badge.configure(text="COMPLETATO", text_color=self.CLR_SUCCESS)
            elif has_orig:
                step1_badge.configure(text="PRONTO", text_color=self.CLR_PRIMARY)
            else:
                step1_badge.configure(text="ASSENTE", text_color=self.CLR_TEXT_MUTED)

        # Check Step 2
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        step2_badge = self._status_badges.get("step2")
        if step2_badge:
            if os.path.isfile(merged):
                step2_badge.configure(text="COMPLETATO", text_color=self.CLR_SUCCESS)
            elif has_down:
                step2_badge.configure(text="PRONTO", text_color=self.CLR_PRIMARY)
            else:
                step2_badge.configure(text="ASSENTE", text_color=self.CLR_TEXT_MUTED)

        # Check Step 3
        ov_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        ov_img = os.path.join(ov_dir, f"NCU_TCU_{date}_ALL.png")
        step3_badge = self._status_badges.get("step3")
        if step3_badge:
            if os.path.isfile(ov_img):
                step3_badge.configure(text="COMPLETATO", text_color=self.CLR_SUCCESS)
            elif os.path.isfile(merged):
                step3_badge.configure(text="PRONTO", text_color=self.CLR_PRIMARY)
            else:
                step3_badge.configure(text="ASSENTE", text_color=self.CLR_TEXT_MUTED)

        # Check Step 4
        plots_d = os.path.join(ov_dir, "each_tracker_plots")
        step4_badge = self._status_badges.get("step4")
        if step4_badge:
            n_plots = len(glob.glob(os.path.join(plots_d, "TX_*.png"))) if os.path.isdir(plots_d) else 0
            if n_plots >= 360:
                step4_badge.configure(text="COMPLETATO", text_color=self.CLR_SUCCESS)
            elif n_plots > 0:
                step4_badge.configure(text=f"{n_plots}/370", text_color=self.CLR_WARNING)
            elif os.path.isfile(merged):
                step4_badge.configure(text="PRONTO", text_color=self.CLR_PRIMARY)
            else:
                step4_badge.configure(text="ASSENTE", text_color=self.CLR_TEXT_MUTED)

        # Check Step 5
        step5_badge = self._status_badges.get("step5")
        if step5_badge:
            if self.health_issues:
                step5_badge.configure(text="ANALIZZATO", text_color=self.CLR_SUCCESS)
            elif os.path.isfile(merged):
                step5_badge.configure(text="PRONTO", text_color=self.CLR_PRIMARY)
            else:
                step5_badge.configure(text="ASSENTE", text_color=self.CLR_TEXT_MUTED)

    # --- PIPELINE EXECUTIONS ---
    def run_step1(self): self.run_thread(self.exec_step1)
    def exec_step1(self, target_date=None, is_batch=False):
        t0 = datetime.now()
        base = self.folder_path.get()
        date = target_date or self.date_val.get()
        if target_date:
            self.root.after(0, lambda d=target_date: self.date_val.set(d))
        y, m = date[:4], date[5:7]
        ok, msg = self._check_network()
        if not ok:
            if not is_batch:
                self._ui_warning("Rete Non Raggiungibile", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: ANNULLATO - {msg}")
            return False
        in_d = os.path.join(base, "01_Original_files", y, m, date)
        out_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        ok, msg = self._check_write_perm(out_d)
        if not ok:
            if not is_batch:
                self._ui_error("Permesso di Scrittura Negato", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: ANNULLATO - {msg}")
            return False
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 1: ESTRAZIONE - AVVIATO")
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
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: Nessun file trovato. ANNULLATO.")
            return False

        print(f"  Trovati {total} file grezzi da elaborare.")
        self._cached_step1_dfs = []
        args_list = [(f, os.path.join(out_d, os.path.basename(f))) for f in files]
        completed = 0
        failed = 0
        workers = max(1, min(self.cpu_cores, 8))
        with ProcessPoolExecutor(workers) as ex:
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
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] FAIL {fname} - {result.get('msg', 'errore sconosciuto')}")
                except Exception as e:
                    failed += 1
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] ERRORE {os.path.basename(src)} - {e}")
                self._set_progress(completed / total if total > 0 else 0)

        elapsed = (datetime.now() - t0).total_seconds()
        print(f"{'='*60}")
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 1: ESTRAZIONE - COMPLETATO ({completed}/{total} OK) [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)
        return completed > 0

    def run_step2(self): self.run_thread(self.exec_step2)
    def exec_step2(self, target_date=None, is_batch=False):
        t0 = datetime.now()
        base = self.folder_path.get()
        date = target_date or self.date_val.get()
        if target_date:
            self.root.after(0, lambda d=target_date: self.date_val.set(d))
        y, m = date[:4], date[5:7]
        in_d = os.path.join(base, "02_DownSampled_Files", y, m, date)
        out_d = os.path.join(base, "03_Merged_files", y, m)
        ok, msg = self._check_write_perm(out_d)
        if not ok:
            if not is_batch:
                self._ui_error("Permesso Negato", msg)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: ANNULLATO - {msg}")
            return False
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 2: MERGE & DOWNSAMPLE - AVVIATO")
        print(f"  Input:  {in_d}")
        print(f"  Output: {out_d}")
        print(f"{'='*60}")

        files = glob.glob(os.path.join(in_d, "*.csv"))
        total = len(files)
        if total == 0:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: Nessun file trovato. ANNULLATO.")
            return False

        dfs = []
        cached = getattr(self, "_cached_step1_dfs", None)
        if cached and len(cached) == total:
            print(f"  [{datetime.now().strftime('%H:%M:%S')}] In-Memory Pipeline: Utilizzo di {len(cached)} blocchi precalcolati da Step 1...")
            dfs = cached
            self._cached_step1_dfs = []
        else:
            workers = max(1, min(self.cpu_cores, 8))
            with ProcessPoolExecutor(workers) as ex:
                for done_count, r in enumerate(ex.map(worker_read_csv, files), 1):
                    if isinstance(r, dict) and r.get("status") == "ok" and not r["df"].empty:
                        dfs.append(r["df"])
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] OK ({done_count}/{total})")
                    elif isinstance(r, dict) and r.get("msg"):
                        print(f"  [{datetime.now().strftime('%H:%M:%S')}] WARN {r['msg']}")
                    self._set_progress(done_count / total if total > 0 else 0)

        if not dfs:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: Nessun dato valido estratto.")
            return False

        print(f"  [{datetime.now().strftime('%H:%M:%S')}] Consolidamento dati a 1-minuto...")
        full = pd.concat(dfs, ignore_index=True)
        final = full.groupby(["NCU", "TCU", "TC", "Parametro", "Timestamp"], as_index=False)["Valore"].mean()
        final = final.sort_values(["NCU", "TCU", "TC", "Timestamp"]).reset_index(drop=True)

        out_file = os.path.join(out_d, f"{date}_1min_merged.csv")
        final.to_csv(out_file, index=False)

        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 2: MERGE - COMPLETATO ({out_file}) [{elapsed:.1f}s]")
        del final, dfs, full
        gc.collect()
        self.root.after(0, self.check_status)
        return os.path.isfile(out_file)

    def run_step3(self): self.run_thread(self.exec_step3)
    def exec_step3(self, target_date=None, is_batch=False):
        t0 = datetime.now()
        base = self.folder_path.get()
        date = target_date or self.date_val.get()
        if target_date:
            self.root.after(0, lambda d=target_date: self.date_val.set(d))
        y, m = date[:4], date[5:7]
        merged = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(merged):
            if not is_batch:
                self._ui_error("Prerequisito Mancante", "Step 3 richiede il file unito da Step 2. Esegui prima Step 2.")
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 3: File unito non trovato ({merged}).")
            return False
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 3: PANORAMICA NCU - AVVIATO")
        print(f"  Data: {date}")
        print(f"{'='*60}")
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        result = worker_overview_analysis(merged, out_d, date, self.angle_threshold)
        msg = result.get("msg", "OK") if isinstance(result, dict) else result
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 3: PANORAMICA - {msg} [{elapsed:.1f}s]")
        self.root.after(0, self.check_status)
        return True

    def run_step4(self): self.run_thread(self.exec_step4)
    def exec_step4(self, target_date=None, is_batch=False, overwrite=True):
        t0 = datetime.now()
        base = self.folder_path.get()
        date = target_date or self.date_val.get()
        if target_date:
            self.root.after(0, lambda d=target_date: self.date_val.set(d))
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(csv_p):
            if not is_batch:
                self._ui_error("Prerequisito Mancante", "Step 4 richiede il file unito da Step 2.")
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: File unito non trovato ({csv_p}).")
            return False
        ok, en, it = validate_merged_file(csv_p, date)
        if not ok:
            print(f"[VALIDATE] {en}")
            if not is_batch:
                self._ui_error("Validazione Fallita", it)
            return False
        out_d = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        os.makedirs(out_d, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 4: GRAFICI INDIVIDUALI (370 TCU) - AVVIATO")
        print(f"  Output: {out_d}")
        print(f"{'='*60}")
        df = pd.read_csv(csv_p, dtype={"NCU": int, "TCU": int, "TC": int, "Valore": float})
        groups = [(n, t, g.to_dict("list"), os.path.join(out_d, f"TX_{n}_TCU_{int(t)}.png"), overwrite)
                  for (n, t), g in df.groupby(["NCU", "TCU"])]
        groups.sort(key=lambda grp: get_tracker_number(grp[0], grp[1]))
        total = len(groups)
        print(f"  Generazione di {total} grafici...")
        done = 0
        workers = max(1, min(self.cpu_cores, 8))
        with ProcessPoolExecutor(workers) as ex:
            for result in ex.map(worker_plot_file, groups):
                done += 1
                self._set_progress(done / total if total > 0 else 0)
                is_ok = (isinstance(result, dict) and result.get("status") == "ok") or result == "OK"
                status = "OK" if is_ok else "WARN"
                print(f"  [{datetime.now().strftime('%H:%M:%S')}] {done}/{total} {status}")

        elapsed = (datetime.now() - t0).total_seconds()
        print(f"{'='*60}")
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 4: GRAFICI INDIVIDUALI - COMPLETATO ({done}/{total}) [{elapsed:.1f}s]")
        print(f"{'='*60}")
        self.root.after(0, self.check_status)
        return done > 0

    def run_step5(self): self.run_thread(self.exec_step5)
    def exec_step5(self, target_date=None, is_batch=False):
        t0 = datetime.now()
        base = self.folder_path.get()
        date = target_date or self.date_val.get()
        if target_date:
            self.root.after(0, lambda d=target_date: self.date_val.set(d))
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        if not os.path.isfile(csv_p):
            if not is_batch:
                self._ui_error("Prerequisito Mancante", "Step 5 richiede il file unito da Step 2.")
            print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 5: File unito non trovato ({csv_p}).")
            return False
        print(f"\n{'='*60}")
        print(f"[{t0.strftime('%H:%M:%S')}] STEP 5: HEALTH CHECK - AVVIATO")
        print(f"  Input: {csv_p}")
        print(f"{'='*60}")
        issues = worker_health_check(csv_p, date, self.angle_threshold, self.dev_threshold)
        if not is_batch:
            self.root.after(0, lambda: self.show_health_results(issues))
        # Export audit csv for the date
        try:
            audit_csv = os.path.join(base, "04_Tracker_plots_angles", y, m, date, f"health_check_{date}.csv")
            os.makedirs(os.path.dirname(audit_csv), exist_ok=True)
            pd.DataFrame(issues).to_csv(audit_csv, index=False)
        except Exception:
            pass
        elapsed = (datetime.now() - t0).total_seconds()
        issue_counts = Counter(i["Type"] for i in issues)
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(issue_counts.items()))
        print(f"[{datetime.now().strftime('%H:%M:%S')}] STEP 5: HEALTH CHECK - {len(issues)} anomalie trovate [{summary}] [{elapsed:.1f}s]")
        print(f"{'='*60}")

    def open_selective_pipeline_dialog(self):
        if hasattr(self, "_selective_dlg") and self._selective_dlg is not None and self._selective_dlg.winfo_exists():
            self._selective_dlg.lift()
            self._selective_dlg.focus()
            return
        self._selective_dlg = ModernSelectiveRangeDialog(self.root, self)

    def open_monthly_pipeline_dialog(self):
        if hasattr(self, "_month_dlg") and self._month_dlg is not None and self._month_dlg.winfo_exists():
            self._month_dlg.lift()
            self._month_dlg.focus()
            return
        self._month_dlg = ModernMonthlyPipelineDialog(self.root, self)

    def open_report_output_folder(self):
        base = self.folder_path.get()
        date = self.date_val.get()
        y, m = date[:4], date[5:7] if len(date) >= 7 else ("", "")
        out_dir = os.path.join(base, "05_Tracker_Report_PDF", y, m)
        if not os.path.isdir(os.path.normpath(out_dir)):
            out_dir = os.path.join(base, "05_Tracker_Report_PDF")
        ok, res = open_path_native(out_dir)
        if ok:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] CARTELLA REPORT APERTA: {res}")
        else:
            self._ui_warning("Cartella Non Trovata", f"Cartella report non ancora creata in:\n{out_dir}")

    def open_word_template_file(self):
        base = self.folder_path.get()
        tpl = os.path.join(base, TEMPLATE_FILENAME)
        if not os.path.isfile(os.path.normpath(tpl)):
            if os.path.isfile(TEMPLATE_FILENAME):
                tpl = os.path.abspath(TEMPLATE_FILENAME)
            else:
                self._ui_warning("File Modello Mancante", f"File modello Word non trovato in:\n{tpl}")
                return
        ok, res = open_path_native(tpl)
        if ok:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] MODELLO WORD APERTO: {res}")
        else:
            self._ui_error("Errore Apertura", f"Impossibile aprire il file modello Word:\n{res}")

    def run_quick_all(self):
        def _run():
            t0 = datetime.now()
            print(f"\n{'#'*60}")
            print(f"[{t0.strftime('%H:%M:%S')}] === PIPELINE AUTOMATICA AVVIATA ===")
            steps = [
                ("FASE 1: ESTRAZIONE", self.exec_step1),
                ("FASE 2: MERGE", self.exec_step2),
                ("FASE 3: PANORAMICA", self.exec_step3),
                ("FASE 4: GRAFICI INDIVIDUALI", self.exec_step4),
                ("FASE 5: HEALTH CHECK", self.exec_step5)
            ]
            for name, fn in steps:
                t1 = datetime.now()
                try:
                    fn()
                    elapsed = (datetime.now() - t1).total_seconds()
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] {name} - COMPLETATO [{elapsed:.1f}s]")
                except Exception as e:
                    elapsed = (datetime.now() - t1).total_seconds()
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] {name} - ERRORE: {e} [{elapsed:.1f}s]")
                    break
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] === PIPELINE COMPLETATA CON SUCCESSO === [{(datetime.now()-t0).total_seconds():.1f}s]")
                print(f"{'#'*60}")
            self.root.after(0, self.check_status)
        self.run_thread(_run)

    def show_health_results(self, issues):
        for r in self.tree.get_children(): self.tree.delete(r)
        type_prio = {"STUCK": 0, "HIGH WIND MODE": 1, "NO DATA": 2, "LOW ANGLE": 3, "COMM ERROR": 4, "SUDDEN JUMP": 5}
        issues.sort(key=lambda x: (type_prio.get(x["Type"], 9), x["NCU"], x["TCU"]))

        type_tags = {
            "STUCK": "stuck", "HIGH WIND MODE": "wind", "NO DATA": "nodata",
            "COMM ERROR": "comm", "SUDDEN JUMP": "jump", "LOW ANGLE": "low"
        }
        self.health_issues = {}
        for issue in issues:
            key = (issue["NCU"], issue["TCU"])
            self.health_issues.setdefault(key, []).append(issue)
            tag = type_tags.get(issue["Type"], "low")
            disp_type = TYPE_DISPLAY.get(issue["Type"], issue["Type"])
            self.tree.insert("", "end", values=(issue["NCU"], issue["TCU"], disp_type, issue["Sev"], issue["Msg"]),
                             tags=(tag,))

        self.dash_label.configure(text=f"Health Check: {len(issues)} anomalie rilevate.")
        self.tabs.set("Diagnostica Impianto")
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

    def export_health_csv(self):
        if not self.health_issues:
            messagebox.showinfo("Nessun Dato", "Nessuna anomalia presente da esportare.", parent=self.root)
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path: return
        rows = [it for sub in self.health_issues.values() for it in sub]
        pd.DataFrame(rows).to_csv(path, index=False)
        print(f"Tabella anomalie esportata in: {path}")

    def run_pdf_full(self): self.run_thread(self.exec_pdf_full)
    def exec_pdf_full(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        overview_dir = os.path.join(base, "04_Tracker_plots_angles", y, m, date)
        plots_dir = os.path.join(overview_dir, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Report_{date}.pdf")
        print(f"\n{'='*60}\n[{t0.strftime('%H:%M:%S')}] PDF FULL EXPORT - AVVIATO\n  Output: {out_pdf}\n{'='*60}")
        msg = worker_generate_pdf_from_images(overview_dir, plots_dir, out_pdf, date)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] PDF FULL EXPORT - {msg} [{elapsed:.1f}s]\n{'='*60}")

    def run_pdf_random(self): self.run_thread(self.exec_pdf_random)
    def exec_pdf_random(self):
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        csv_p = os.path.join(base, "03_Merged_files", y, m, f"{date}_1min_merged.csv")
        img_f = os.path.join(base, "04_Tracker_plots_angles", y, m, date, "each_tracker_plots")
        out_pdf = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"Tracker_Sample_{date}.pdf")
        print(f"\n{'='*60}\n[{t0.strftime('%H:%M:%S')}] PDF CAMPIONE - AVVIATO\n  Output: {out_pdf}\n{'='*60}")
        msg = worker_generate_random_pdf(csv_p, img_f, out_pdf, date)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] PDF CAMPIONE - {msg} [{elapsed:.1f}s]\n{'='*60}")

    def _check_template(self):
        base = self.folder_path.get()
        if not base:
            return False, "Cartella principale non impostata."
        template_path = os.path.join(base, TEMPLATE_FILENAME)
        if not os.path.isfile(template_path):
            return False, f"Template mancante:\n{template_path}\n\nPosiziona il file template nella cartella principale."
        return True, ""

    def run_official_report(self): self.run_thread(self.exec_official_report)
    def exec_official_report(self):
        ok, msg = self._check_template()
        if not ok:
            self._ui_error("Template Mancante", msg)
            return
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        template = os.path.join(base, TEMPLATE_FILENAME)
        out_docx = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker.docx")
        print(f"\n{'='*60}\n[{t0.strftime('%H:%M:%S')}] REPORT UFFICIALE DOCX - AVVIATO\n  Output: {out_docx}\n{'='*60}")
        msg = worker_generate_official_report(base, date, template, out_docx, sample_n=0)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] REPORT UFFICIALE DOCX - {msg} [{elapsed:.1f}s]\n{'='*60}")

    def run_official_report_sample(self): self.run_thread(self.exec_official_report_sample)
    def exec_official_report_sample(self):
        ok, msg = self._check_template()
        if not ok:
            self._ui_error("Template Mancante", msg)
            return
        t0 = datetime.now()
        base, date = self.folder_path.get(), self.date_val.get()
        y, m = date[:4], date[5:7]
        template = os.path.join(base, TEMPLATE_FILENAME)
        out_docx = os.path.join(base, "05_Tracker_Report_PDF", y, m, f"{date} - Report Tracker SAMPLE.docx")
        print(f"\n{'='*60}\n[{t0.strftime('%H:%M:%S')}] DOCX CAMPIONE - AVVIATO\n  Output: {out_docx}\n{'='*60}")
        msg = worker_generate_official_report(base, date, template, out_docx, sample_n=5)
        elapsed = (datetime.now() - t0).total_seconds()
        print(f"[{datetime.now().strftime('%H:%M:%S')}] DOCX CAMPIONE - {msg} [{elapsed:.1f}s]\n{'='*60}")

    def _check_network(self):
        base = self.folder_path.get()
        if not base or not os.path.isdir(base):
            return False, "Cartella di rete non raggiungibile. Verifica la connessione VPN o il percorso di rete."
        return True, ""

    def _check_write_perm(self, path):
        try:
            os.makedirs(path, exist_ok=True)
            test_file = os.path.join(path, f"._test_{datetime.now().strftime('%H%M%S')}.tmp")
            with open(test_file, "w") as f: f.write("ok")
            os.remove(test_file)
            return True, ""
        except Exception as e:
            return False, f"Impossibile scrivere nella cartella:\n{path}\n\nErrore: {e}"


if __name__ == "__main__":
    multiprocessing.freeze_support()
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk()
    app = ModernTrackerSuiteApp(root)
    root.mainloop()
