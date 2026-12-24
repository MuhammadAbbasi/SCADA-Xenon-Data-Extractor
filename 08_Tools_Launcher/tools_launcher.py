"""
Mazara 01 - Tools Launcher
==========================
One window with every tool of "08 - Software - Tools", 1 click to launch.

- Finds every *.exe next to the launcher (sub-folders such as .old are ignored),
  so a replaced / new tool shows up on its own.
- apps.json (same folder) gives each tool a name, description, category, tile
  colour and an optional "resource". Tools with the same resource never run
  together; resource "scada" is also blocked while the shared SCADA lock
  (scada_lock.py, used by SCADA Tracker Sync) is held, unless the tool has
  "coexists_with_tracker": true (it waits for Tracker Sync by itself).
- Shows running state (click = bring to front), Stop, version and date.
"""
import ctypes
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from datetime import datetime
from tkinter import messagebox, ttk

import psutil

try:
    import scada_lock
except Exception:  # launcher still works without the SCADA lock check
    scada_lock = None

__version__ = "1.0"
APP_TITLE = "Mazara 01 · Strumenti"
DEFAULT_DIR = r"\\S01\get\2025.01 Mazara 01 A2A\08 - Software - Tools"
CONFIG_NAME = "apps.json"
NEW_DAYS = 7
STATUS_EVERY_MS = 2000
RESCAN_EVERY_S = 15

# ── colours ────────────────────────────────────────────────────────────────────
BG = "#12161f"
PANEL = "#1a1f2b"
CARD = "#212838"
CARD_HI = "#283149"
BORDER = "#2e3850"
TEXT = "#e8ecf4"
MUTED = "#8b95ab"
ACCENT = "#3b82f6"
GREEN = "#22c55e"
AMBER = "#f59e0b"
RED = "#ef4444"
FONT = "Segoe UI"

CARD_W, CARD_H, GAP = 270, 196, 14

CATEGORY_ORDER = ["SCADA", "VCOM", "Analisi", "Report", "Tracker", "Altro"]

DEFAULT_CONFIG = {
    "_help": ("pattern = file name (wildcards * ?). resource: tools with the same "
              "resource never run together; 'scada' also waits for the shared SCADA lock. "
              "coexists_with_tracker: true = skip the lock check (tool waits for Tracker Sync itself). "
              "logo: optional .png/.gif (path relative to this folder) instead of the exe icon. "
              "hidden: true = do not show."),
    "apps": [
        {"pattern": "01 SCADA_Dati_Extractor*.exe", "name": "SCADA Dati Extractor",
         "description": "Estrazione dati SCADA ogni 15 minuti", "category": "SCADA",
         "icon": "DE", "color": "#2563eb", "resource": "scada"},
        {"pattern": "01.2 SCADA_All_Parameters*.exe", "name": "SCADA All Parameters",
         "description": "Download di tutti i parametri SCADA", "category": "SCADA",
         "icon": "AP", "color": "#1d4ed8", "resource": "scada"},
        {"pattern": "06 scada_automation*.exe", "name": "SCADA Auto Downloader",
         "description": "Download automatico dei report orari CSV (condivide SCADA con Tracker Sync)",
         "category": "SCADA", "icon": "AD", "color": "#0ea5e9", "resource": "scada",
         "coexists_with_tracker": True},
        {"pattern": "02 VCOM_Data_Extractor*.exe", "name": "VCOM Data Extractor",
         "description": "Estrazione potenza attiva da VCOM", "category": "VCOM",
         "icon": "VC", "color": "#8b5cf6"},
        {"pattern": "Verifica Completezza Dati*.exe", "name": "Verifica Completezza Dati",
         "description": "Controllo dei dati mancanti", "category": "Analisi",
         "icon": "VD", "color": "#14b8a6"},
        {"pattern": "03 PR_Calculator*.exe", "name": "PR Calculator",
         "description": "Calcolo del Performance Ratio", "category": "Analisi",
         "icon": "PR", "color": "#10b981"},
        {"pattern": "04 Report_Umidita_SCADA*.exe", "name": "Report Umidità SCADA",
         "description": "Report umidità da SCADA", "category": "Report",
         "icon": "RU", "color": "#f59e0b", "resource": "scada"},
        {"pattern": "05 Generatore_Report_Umidita_Oraria*.exe", "name": "Report Umidità Oraria",
         "description": "Generatore report umidità orario", "category": "Report",
         "icon": "UO", "color": "#d97706", "resource": "scada"},
        {"pattern": "TRACKER_SUITE*.exe", "name": "Tracker Suite",
         "description": "Analisi tracker e report", "category": "Tracker",
         "icon": "TS", "color": "#ec4899"},
    ],
}

# ── win32 helpers ──────────────────────────────────────────────────────────────
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)


def bring_to_front(pids) -> bool:
    pids = set(pids)
    found = []

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and _u32.IsWindowVisible(hwnd) and _u32.GetWindowTextLengthW(hwnd):
            found.append(hwnd)
        return True

    _u32.EnumWindows(_EnumProc(cb), 0)
    for hwnd in found:
        if _u32.IsIconic(hwnd):
            _u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        _u32.SetForegroundWindow(hwnd)
    return bool(found)


def single_instance() -> bool:
    _k32.CreateMutexW(None, False, "Local\\Mazara_Tools_Launcher")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = _u32.FindWindowW(None, APP_TITLE)
        if hwnd:
            _u32.ShowWindow(hwnd, 9)
            _u32.SetForegroundWindow(hwnd)
        return False
    return True


# ── application logos ──────────────────────────────────────────────────────────
_g32 = ctypes.WinDLL("gdi32", use_last_error=True)
_u32.PrivateExtractIconsW.argtypes = (wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                      wintypes.UINT, wintypes.UINT)
_u32.DrawIconEx.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int,
                            ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT)
_u32.GetDC.restype = wintypes.HDC
_u32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
_u32.FillRect.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH)
_u32.DestroyIcon.argtypes = (wintypes.HICON,)
_g32.CreateCompatibleDC.restype = wintypes.HDC
_g32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
_g32.CreateDIBSection.restype = wintypes.HBITMAP
_g32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                  ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
_g32.SelectObject.restype = wintypes.HGDIOBJ
_g32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
_g32.CreateSolidBrush.restype = wintypes.HBRUSH
_g32.CreateSolidBrush.argtypes = (wintypes.COLORREF,)
_g32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
_g32.DeleteDC.argtypes = (wintypes.HDC,)


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def exe_icon_ppm(path: str, size: int, bg: str):
    """The exe's own icon, drawn on the card colour, as PPM bytes (None if it has none)."""
    hicon, icon_id = wintypes.HICON(), wintypes.UINT()
    if _u32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon),
                                 ctypes.byref(icon_id), 1, 0) < 1 or not hicon:
        return None
    r, g, b = int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16)
    screen = _u32.GetDC(None)
    dc = _g32.CreateCompatibleDC(screen)
    bih = _BIH(ctypes.sizeof(_BIH), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    bmp = _g32.CreateDIBSection(dc, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
    old = _g32.SelectObject(dc, bmp)
    brush = _g32.CreateSolidBrush(r | (g << 8) | (b << 16))
    try:
        _u32.FillRect(dc, ctypes.byref(wintypes.RECT(0, 0, size, size)), brush)
        _u32.DrawIconEx(dc, 0, 0, hicon, size, size, 0, None, 3)  # DI_NORMAL
        raw = ctypes.string_at(bits, size * size * 4)
    finally:
        _g32.SelectObject(dc, old)
        _g32.DeleteObject(brush)
        _g32.DeleteObject(bmp)
        _g32.DeleteDC(dc)
        _u32.ReleaseDC(None, screen)
        _u32.DestroyIcon(hicon)
    rgb = bytearray(size * size * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    return b"P6 %d %d 255\n" % (size, size) + bytes(rgb)


_LOGO_CACHE = {}
ICON_CACHE = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                          "Mazara_Tools_Launcher", "icons")


def app_logo(app, size: int):
    """PhotoImage of the tool's logo: apps.json 'logo' (png/gif) or the exe icon."""
    key = (app["path"], app["mtime"], app.get("logo"), size)
    if key in _LOGO_CACHE:
        return _LOGO_CACHE[key]
    img = None
    try:
        if app.get("logo"):
            lp = app["logo"] if os.path.isabs(app["logo"]) else \
                os.path.join(os.path.dirname(app["path"]), app["logo"])
            img = tk.PhotoImage(file=lp)
            f = max(1, max(img.width(), img.height()) // size)
            if f > 1:
                img = img.subsample(f)
        else:
            ppm = None
            cache = os.path.join(ICON_CACHE, hashlib.sha1(
                f"{app['file']}|{app['mtime']}|{app['size']}|{size}|{CARD}".encode()).hexdigest() + ".ppm")
            try:
                with open(cache, "rb") as fh:
                    ppm = fh.read()
            except OSError:
                ppm = exe_icon_ppm(app["path"], size, CARD)
                if ppm:
                    try:
                        os.makedirs(ICON_CACHE, exist_ok=True)
                        with open(cache, "wb") as fh:
                            fh.write(ppm)
                    except OSError:
                        pass
            if ppm:
                img = tk.PhotoImage(data=ppm, format="ppm")
    except Exception:
        img = None
    _LOGO_CACHE[key] = img
    return img


# ── data ──────────────────────────────────────────────────────────────────────
def tools_dir() -> str:
    for i, a in enumerate(sys.argv[1:], 1):
        if a == "--dir" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return DEFAULT_DIR


def self_name() -> str:
    return os.path.basename(sys.executable).lower() if getattr(sys, "frozen", False) else ""


def load_config(folder: str) -> list:
    path = os.path.join(folder, CONFIG_NAME)
    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2, ensure_ascii=False)
        except OSError:
            pass
        return DEFAULT_CONFIG["apps"]
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f).get("apps", [])
    except Exception as e:
        messagebox.showwarning(APP_TITLE, f"{CONFIG_NAME} non valido, uso i valori predefiniti.\n\n{e}")
        return DEFAULT_CONFIG["apps"]


def pretty_name(fname: str) -> str:
    s = os.path.splitext(fname)[0]
    s = re.sub(r"^\d+(\.\d+)?\s+", "", s)
    s = re.sub(r"[ _.-]*[vV]\d+(\.\d+)*$", "", s)
    return re.sub(r"[_]+", " ", s).strip()


def version_of(fname: str) -> str:
    m = re.findall(r"[vV](\d+(?:\.\d+)*)", os.path.splitext(fname)[0])
    return f"v{m[-1]}" if m else ""


def initials(name: str) -> str:
    words = [w for w in re.split(r"\W+", name) if w]
    return ("".join(w[0] for w in words[:2]) or "?").upper()


def scan(folder: str, config: list) -> list:
    apps = []
    me = self_name()
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return apps
    for fname in names:
        path = os.path.join(folder, fname)
        if not fname.lower().endswith(".exe") or fname.lower() == me or \
                "tools launcher" in fname.lower() or not os.path.isfile(path):
            continue
        cfg = next((c for c in config
                    if fnmatch.fnmatch(fname.lower(), c.get("pattern", "").lower())), {})
        if cfg.get("hidden"):
            continue
        st = os.stat(path)
        name = cfg.get("name") or pretty_name(fname)
        apps.append({
            "file": fname, "path": path, "name": name,
            "description": cfg.get("description", ""),
            "category": cfg.get("category", "Altro"),
            "icon": (cfg.get("icon") or initials(name))[:3],
            "color": cfg.get("color", "#475569"),
            "logo": cfg.get("logo", ""),
            "resource": (cfg.get("resource") or "").lower(),
            "coexists": bool(cfg.get("coexists_with_tracker")),
            "version": version_of(fname),
            "mtime": st.st_mtime, "size": st.st_size,
        })
    return apps


def running_map(files) -> dict:
    """exe file name (lower) -> list of pids."""
    want = {f.lower() for f in files}
    out = {}
    me = os.getpid()
    for p in psutil.process_iter(["name", "pid"]):
        n = (p.info.get("name") or "").lower()
        if n in want and p.info["pid"] != me:
            out.setdefault(n, []).append(p.info["pid"])
    return out


# ── UI ────────────────────────────────────────────────────────────────────────
class Card:
    def __init__(self, parent, app, launcher):
        self.app, self.l = app, launcher
        self.f = tk.Frame(parent, bg=CARD, width=CARD_W, height=CARD_H,
                          highlightthickness=1, highlightbackground=BORDER)
        self.f.pack_propagate(False)
        self.f.grid_propagate(False)

        top = tk.Frame(self.f, bg=CARD)
        top.pack(fill="x", padx=14, pady=(14, 4))
        tile = tk.Canvas(top, width=48, height=48, bg=CARD, highlightthickness=0)
        tile.pack(side="left")
        self.logo = app_logo(app, 48)
        if self.logo:
            tile.create_image(24, 24, image=self.logo)
        else:  # no icon in the exe: coloured tile with initials
            self._round_rect(tile, 2, 2, 46, 46, 11, app["color"])
            tile.create_text(24, 24, text=app["icon"], fill="white", font=(FONT, 13, "bold"))

        txt = tk.Frame(top, bg=CARD)
        txt.pack(side="left", fill="x", expand=True, padx=(10, 0))
        row = tk.Frame(txt, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text=app["name"], bg=CARD, fg=TEXT, font=(FONT, 11, "bold"),
                 anchor="w").pack(side="left")
        mrow = tk.Frame(txt, bg=CARD)
        mrow.pack(fill="x")
        meta = "  ·  ".join(x for x in (app["version"], datetime.fromtimestamp(app["mtime"])
                                        .strftime("%d/%m/%Y")) if x)
        tk.Label(mrow, text=meta, bg=CARD, fg=MUTED, font=(FONT, 8), anchor="w").pack(side="left")
        if time.time() - app["mtime"] < NEW_DAYS * 86400:
            tk.Label(mrow, text=" NUOVO ", bg=GREEN, fg="#04210f",
                     font=(FONT, 7, "bold")).pack(side="left", padx=6)

        tk.Label(self.f, text=app["description"] or app["file"], bg=CARD, fg="#b8c1d6",
                 font=(FONT, 9), wraplength=CARD_W - 30, justify="left",
                 anchor="nw", height=2).pack(fill="x", padx=14, pady=(4, 0))

        self.status = tk.Label(self.f, text="", bg=CARD, fg=MUTED, font=(FONT, 8),
                               anchor="w", wraplength=CARD_W - 30, justify="left")
        self.status.pack(fill="x", padx=14, pady=(2, 0))

        btns = tk.Frame(self.f, bg=CARD)
        btns.pack(side="bottom", fill="x", padx=14, pady=12)
        self.main = tk.Button(btns, text="Avvia", command=self.on_main, bg=ACCENT, fg="white",
                              activebackground="#2563eb", activeforeground="white", bd=0,
                              font=(FONT, 10, "bold"), cursor="hand2", padx=16, pady=5)
        self.main.pack(side="left", fill="x", expand=True)
        self.stop = tk.Button(btns, text="Stop", command=self.on_stop, bg="#3a2026", fg="#fca5a5",
                              activebackground=RED, activeforeground="white", bd=0,
                              font=(FONT, 10, "bold"), cursor="hand2", padx=12, pady=5)
        self.stop_shown = False

        self.f.bind("<Enter>", lambda e: self._hover(True))
        self.f.bind("<Leave>", lambda e: self._hover(False))
        self.f.bind("<Double-Button-1>", lambda e: self.on_main())
        self.f.bind("<MouseWheel>", launcher.on_wheel)
        for w in self._all(self.f):
            w.bind("<MouseWheel>", launcher.on_wheel, add="+")
        self.state = None

    @staticmethod
    def _round_rect(c, x1, y1, x2, y2, r, color):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        c.create_polygon(pts, smooth=True, fill=color, outline=color)

    def _all(self, w):
        for c in w.winfo_children():
            yield c
            yield from self._all(c)

    def _hover(self, on):
        self.f.configure(highlightbackground=ACCENT if on else BORDER)

    def set_state(self, running, blocked_by):
        state = (bool(running), blocked_by)
        if state == self.state:
            return
        self.state = state
        if running:
            self.status.configure(text="●  In esecuzione", fg=GREEN)
            self.main.configure(text="Mostra", bg="#1f3b2a", fg="#86efac",
                                activebackground=GREEN, state="normal", cursor="hand2")
            if not self.stop_shown:
                self.stop.pack(side="left", padx=(8, 0))
                self.stop_shown = True
        else:
            if self.stop_shown:
                self.stop.pack_forget()
                self.stop_shown = False
            if blocked_by:
                self.status.configure(text=f"🔒  {blocked_by}", fg=AMBER)
                self.main.configure(text="Bloccato", bg="#3a3322", fg="#fcd34d",
                                    activebackground="#3a3322", cursor="arrow")
            else:
                self.status.configure(text="●  Pronto", fg=MUTED)
                self.main.configure(text="Avvia", bg=ACCENT, fg="white",
                                    activebackground="#2563eb", cursor="hand2")

    def on_main(self):
        self.l.launch(self.app)

    def on_stop(self):
        self.l.stop(self.app)


class Launcher:
    def __init__(self):
        self.folder = tools_dir()
        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG)
        self.root.geometry("1220x780")
        self.root.minsize(620, 460)
        try:
            ico = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "launcher.ico")
            self.root.iconbitmap(default=ico)
        except tk.TclError:
            pass

        self.config = load_config(self.folder)
        self.apps, self.cards = [], {}
        self.running, self.scada_owner = {}, ""
        self.category = "Tutti"
        self.cols = 0
        self.last_scan = 0.0
        self.lock = scada_lock.ScadaLock("Tools Launcher") if scada_lock else None
        self.starting = {}  # file -> time launched (guards double clicks)

        self._build_header()
        self._build_body()
        self._build_footer()
        self.rescan(force=True)
        self.root.after(200, self.poll)

    # ── layout ────────────────────────────────────────────────────────────────
    def _build_header(self):
        h = tk.Frame(self.root, bg=PANEL)
        h.pack(fill="x")
        left = tk.Frame(h, bg=PANEL)
        left.pack(side="left", padx=22, pady=14)
        tk.Label(left, text="Mazara 01", bg=PANEL, fg=TEXT, font=(FONT, 18, "bold")).pack(anchor="w")
        tk.Label(left, text="Strumenti e automazioni  ·  1 click per avviare", bg=PANEL, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w")

        right = tk.Frame(h, bg=PANEL)
        right.pack(side="right", padx=22)
        self.scada_pill = tk.Label(right, text="", bg="#1c2a22", fg=GREEN, font=(FONT, 9, "bold"),
                                   padx=12, pady=5)
        self.scada_pill.pack(side="right", padx=(12, 0))
        sbox = tk.Frame(right, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        sbox.pack(side="right")
        tk.Label(sbox, text="🔍", bg=CARD, fg=MUTED, font=(FONT, 10)).pack(side="left", padx=(8, 0))
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.relayout(force=True))
        e = tk.Entry(sbox, textvariable=self.search, bg=CARD, fg=TEXT, insertbackground=TEXT,
                     bd=0, font=(FONT, 10), width=26)
        e.pack(side="left", padx=8, pady=6)
        self.root.bind("<Control-f>", lambda _e: e.focus_set())
        self.root.bind("<Escape>", lambda _e: self.search.set(""))

        self.chips_bar = tk.Frame(self.root, bg=BG)
        self.chips_bar.pack(fill="x", padx=22, pady=(12, 0))

    def _build_body(self):
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=8, pady=8)
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure("Dark.Vertical.TScrollbar", background=CARD_HI, troughcolor=BG,
                     bordercolor=BG, arrowcolor=MUTED, lightcolor=CARD_HI, darkcolor=CARD_HI)
        st.map("Dark.Vertical.TScrollbar", background=[("active", BORDER)])
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview,
                           style="Dark.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.canvas, bg=BG)
        self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.relayout())
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.empty = tk.Label(self.grid, text="", bg=BG, fg=MUTED, font=(FONT, 11))

    def _build_footer(self):
        f = tk.Frame(self.root, bg=PANEL)
        f.pack(fill="x", side="bottom")
        tk.Label(f, text=self.folder, bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left", padx=22, pady=7)
        for txt, cmd in (("Modifica apps.json", self.open_config), ("Apri cartella", self.open_folder),
                         ("Aggiorna", lambda: self.rescan(force=True, reload=True))):
            tk.Button(f, text=txt, command=cmd, bg=PANEL, fg="#93c5fd", activebackground=CARD,
                      activeforeground=TEXT, bd=0, font=(FONT, 8), cursor="hand2").pack(side="right", padx=8)
        tk.Label(f, text=f"v{__version__}", bg=PANEL, fg="#56607a", font=(FONT, 8)).pack(side="right", padx=8)

    def on_wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120), "units")

    def _build_chips(self):
        for w in self.chips_bar.winfo_children():
            w.destroy()
        cats = sorted({a["category"] for a in self.apps},
                      key=lambda c: (CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else 99, c))
        for c in ["Tutti"] + cats:
            n = len(self.apps) if c == "Tutti" else sum(a["category"] == c for a in self.apps)
            on = c == self.category
            tk.Button(self.chips_bar, text=f"{c}  {n}", bd=0, cursor="hand2", padx=12, pady=4,
                      font=(FONT, 9, "bold" if on else "normal"),
                      bg=ACCENT if on else CARD, fg="white" if on else "#b8c1d6",
                      activebackground=CARD_HI, activeforeground=TEXT,
                      command=lambda c=c: self.set_category(c)).pack(side="left", padx=(0, 6))

    def set_category(self, c):
        self.category = c
        self._build_chips()
        self.relayout(force=True)

    # ── data / grid ───────────────────────────────────────────────────────────
    def rescan(self, force=False, reload=False):
        self.last_scan = time.time()
        if reload:
            self.config = load_config(self.folder)
        apps = scan(self.folder, self.config)
        key = [(a["file"], a["mtime"], a["name"], a["description"], a["category"],
                a["color"], a["icon"], a["logo"], a["resource"], a["coexists"]) for a in apps]
        if not force and key == getattr(self, "_key", None):
            return
        self._key = key
        self.apps = apps
        for c in self.cards.values():
            c.f.destroy()
        self.cards = {a["file"]: Card(self.grid, a, self) for a in apps}
        if self.category != "Tutti" and self.category not in {a["category"] for a in apps}:
            self.category = "Tutti"
        self._build_chips()
        self.relayout(force=True)
        self.refresh_states()

    def visible(self):
        q = self.search.get().strip().lower()
        cats = {c: i for i, c in enumerate(CATEGORY_ORDER)}
        out = [a for a in self.apps
               if (self.category == "Tutti" or a["category"] == self.category)
               and (not q or q in " ".join((a["name"], a["description"], a["category"], a["file"])).lower())]
        return sorted(out, key=lambda a: (cats.get(a["category"], 99), a["file"].lower()))

    def relayout(self, force=False):
        width = max(self.canvas.winfo_width(), CARD_W + 2 * GAP)
        cols = max(1, (width - GAP) // (CARD_W + GAP))
        if not force and cols == self.cols:
            return
        self.cols = cols
        for c in self.cards.values():
            c.f.grid_forget()
        self.empty.grid_forget()
        vis = self.visible()
        for i, a in enumerate(vis):
            self.cards[a["file"]].f.grid(row=i // cols, column=i % cols, padx=(GAP, 0), pady=(GAP, 0))
        if not vis:
            self.empty.configure(text="Nessuno strumento trovato." if self.apps else
                                 f"Nessun .exe trovato in\n{self.folder}")
            self.empty.grid(row=0, column=0, padx=30, pady=40)
        self.canvas.yview_moveto(0)

    # ── status polling ────────────────────────────────────────────────────────
    def poll(self):
        """Apply the last background result and start the next check.
        Tk is only touched here, on the main thread."""
        result, self._result = getattr(self, "_result", None), None
        if result is not None:
            self.running, self.scada_owner = result
            self.refresh_states()
        if not getattr(self, "_checking", False):
            self._checking = True
            files = [a["file"] for a in self.apps]
            threading.Thread(target=self._check, args=(files,), daemon=True).start()
        if time.time() - self.last_scan > RESCAN_EVERY_S:
            self.rescan()
        self.root.after(STATUS_EVERY_MS if result is not None else 300, self.poll)

    def _check(self, files):
        try:
            running = running_map(files)
        except Exception:
            running = self.running
        owner = ""
        if self.lock:
            try:
                owner = self.lock.owner_text()
            except Exception:
                owner = ""
        self._result = (running, owner)
        self._checking = False

    def blocked_reason(self, app):
        """Why this app may not start now ('' = free)."""
        res = app["resource"]
        if not res:
            return ""
        for other in self.apps:
            if other is not app and other["resource"] == res and \
                    (self.running.get(other["file"].lower()) or self._starting(other)):
                return f"{res.upper()} in uso da {other['name']}"
        if res == "scada" and not app["coexists"] and self.scada_owner:
            return f"SCADA in uso da {self.scada_owner}"
        return ""

    def _starting(self, app):
        return time.time() - self.starting.get(app["file"], 0) < 8

    def refresh_states(self):
        busy = [a["name"] for a in self.apps if a["resource"] == "scada" and
                self.running.get(a["file"].lower())]
        who = ", ".join(busy) or self.scada_owner
        if who:
            self.scada_pill.configure(text=f"SCADA in uso · {who}", bg="#3a3322", fg="#fcd34d")
        else:
            self.scada_pill.configure(text="SCADA libero", bg="#1c2a22", fg=GREEN)
        for a in self.apps:
            card = self.cards.get(a["file"])
            if card:
                running = self.running.get(a["file"].lower()) or self._starting(a)
                card.set_state(running, "" if running else self.blocked_reason(a))

    # ── actions ───────────────────────────────────────────────────────────────
    def launch(self, app):
        pids = self.running.get(app["file"].lower())
        if pids:
            if not bring_to_front(pids):
                messagebox.showinfo(APP_TITLE, f"{app['name']} è già in esecuzione "
                                    "(senza finestra visibile, es. in background).")
            return
        if self._starting(app):
            return
        reason = self.blocked_reason(app)
        if reason:
            messagebox.showwarning(APP_TITLE, f"Impossibile avviare {app['name']}.\n\n{reason}.\n\n"
                                   "Attendi la fine dell'altra operazione e riprova.")
            return
        if not os.path.exists(app["path"]):
            messagebox.showerror(APP_TITLE, f"File non trovato:\n{app['path']}")
            self.rescan(force=True)
            return
        try:
            subprocess.Popen([app["path"]], cwd=self.folder, close_fds=True,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"Avvio di {app['name']} non riuscito:\n{e}")
            return
        self.starting[app["file"]] = time.time()
        self.refresh_states()

    def stop(self, app):
        pids = self.running.get(app["file"].lower(), [])
        if not pids:
            return
        extra = ("\n\nUn download SCADA in corso verrà interrotto." if app["resource"] == "scada" else "")
        if not messagebox.askyesno(APP_TITLE, f"Chiudere {app['name']}?{extra}", icon="warning"):
            return
        procs = []
        for pid in pids:
            try:
                p = psutil.Process(pid)
                procs += p.children(recursive=True) + [p]
            except psutil.Error:
                pass
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(procs, timeout=3)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        self.starting.pop(app["file"], None)
        self.running.pop(app["file"].lower(), None)
        self.refresh_states()

    def open_folder(self):
        os.startfile(self.folder)

    def open_config(self):
        path = os.path.join(self.folder, CONFIG_NAME)
        if not os.path.exists(path):
            load_config(self.folder)
        try:
            subprocess.Popen(["notepad.exe", path])
        except OSError as e:
            messagebox.showerror(APP_TITLE, str(e))

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if single_instance():
        Launcher().run()
