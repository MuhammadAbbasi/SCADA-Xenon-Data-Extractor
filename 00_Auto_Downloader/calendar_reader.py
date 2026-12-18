"""
calendar_reader.py - reads the zenon calendar layout from the screen.

zenon draws the calendar itself (no UI Automation / Win32 controls to query),
so instead of clicking a fixed pixel grid we *read* the calendar each time:

  * navy header bar  "Wo Mo Di Mi Do Fr Sa So"  -> exact column centres
  * navy week numbers in the "Wo" column         -> exact row centres
  * black digits = current month, grey = other month, black box = selected

From that we find where day 1 of the displayed month is, verify the displayed
month really is the target month (number of days + weekday of the 1st must
match), and return the screen centre of the target day.  After the click the
same reader confirms the target cell is the highlighted one.

No OCR, no templates, no calibration: works if the window moves or the
calendar shifts by a few rows/pixels.
"""
import calendar
import datetime

import numpy as np

# Wide search area around the usual calendar position (left, top, width, height).
# Only needs to contain the whole calendar; the reader finds it inside.
CALENDAR_SEARCH_REGION = (680, 470, 380, 300)

CURRENT, OTHER, SELECTED, EMPTY = "cur", "oth", "sel", "empty"


def _navy_mask(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    return (r < 60) & (g < 60) & (b > 90) & (b < 190)


def _runs(idx, max_gap=1):
    """Group sorted integer indexes into runs [(start, end), ...]."""
    if len(idx) == 0:
        return []
    splits = np.where(np.diff(idx) > max_gap)[0] + 1
    return [(int(p[0]), int(p[-1])) for p in np.split(idx, splits)]


def _find_header(rgb):
    """Locate the navy header bar holding 8 labels (Wo + 7 weekdays).
    Returns (top, bottom, [8 x-centres]) or None."""
    navy = _navy_mask(rgb)
    band_rows = np.where(navy.sum(1) > 80)[0]
    for top, bottom in _runs(band_rows, max_gap=2):
        h = bottom - top + 1
        if not (10 <= h <= 40):
            continue
        band = navy[top:bottom + 1]
        # header background columns: navy in a good share of the band rows
        bg_cols = np.where(band.sum(0) >= 0.3 * h)[0]
        for x0, x1 in _runs(bg_cols, max_gap=3):
            if not (120 <= x1 - x0 <= 500):
                continue
            # text = non-navy pixels inside the band (white labels)
            inner = band[2:-2, x0:x1 + 1]
            text_cols = np.where((~inner).sum(0) > 0)[0]
            groups = _runs(text_cols, max_gap=5)
            if len(groups) == 8:
                centres = [x0 + (a + b) / 2.0 for a, b in groups]
                return top, bottom, centres
    return None


def _find_rows(rgb, header_bottom, wo_x, pitch_x):
    """Row centres from the navy week numbers in the 'Wo' column."""
    half = max(6, int(pitch_x * 0.35))
    x0, x1 = int(wo_x - half), int(wo_x + half)
    start = header_bottom + 2
    ink = rgb[start:start + int(pitch_x * 9), x0:x1].mean(axis=2) < 200
    ys = np.where(ink.sum(1) > 0)[0]
    rows = []
    for a, b in _runs(ys, max_gap=4):  # ClearType digits come in fragments
        if 6 <= b - a + 1 <= 25:      # digit height; ignore frame lines
            c = start + (a + b) / 2.0
            if len(rows) >= 2 and c - rows[-1] > 1.6 * (rows[1] - rows[0]):
                break  # left the calendar
            rows.append(c)
    return rows[:6]


def _classify(rgb, cx, cy, hw, hh):
    cell = rgb[int(cy - hh):int(cy + hh) + 1, int(cx - hw):int(cx + hw) + 1]
    if cell.size == 0:
        return EMPTY
    lum = cell.mean(axis=2)
    if (lum < 40).mean() > 0.35:
        return SELECTED
    if (lum < 70).sum() >= 4:
        return CURRENT
    if ((lum > 90) & (lum < 200)).sum() >= 4:
        return OTHER
    return EMPTY


def read_layout(rgb, offset=(0, 0)):
    """Analyse an RGB image of (part of) the screen.
    Returns dict(cols=[7 screen x], rows=[screen y], states=[[...]]) or None."""
    rgb = np.asarray(rgb)[..., :3].astype(np.int16)
    hdr = _find_header(rgb)
    if not hdr:
        return None
    top, bottom, centres = hdr
    pitch_x = float(np.median(np.diff(centres[1:])))
    rows = _find_rows(rgb, bottom, centres[0], pitch_x)
    if len(rows) < 4:
        return None
    pitch_y = float(np.median(np.diff(rows)))
    hw, hh = pitch_x / 2 - 3, pitch_y / 2 - 3
    day_cols = centres[1:]
    states = [[_classify(rgb, cx, cy, hw, hh) for cx in day_cols] for cy in rows]
    ox, oy = offset
    return {
        "cols": [ox + c for c in day_cols],
        "rows": [oy + r for r in rows],
        "pitch": (pitch_x, pitch_y),
        "states": states,
    }


def locate_day(layout, target_date):
    """Find the target day in a layout.
    Returns (x, y, info) or (None, None, reason).  Fails if the calendar
    is not showing target_date's month."""
    flat = [s for row in layout["states"] for s in row]
    n_days = calendar.monthrange(target_date.year, target_date.month)[1]
    wd1 = datetime.date(target_date.year, target_date.month, 1).weekday()
    in_month = lambda s: s in (CURRENT, SELECTED)

    candidates = []
    for start in range(wd1, len(flat) - n_days + 1, 7):
        if not all(in_month(s) for s in flat[start:start + n_days]):
            continue
        before = flat[start - 1] if start > 0 else EMPTY
        after = flat[start + n_days] if start + n_days < len(flat) else EMPTY
        if before == CURRENT or after == CURRENT:
            continue  # run is longer than this month -> wrong month shown
        candidates.append(start)

    if len(candidates) != 1:
        n_cur = sum(in_month(s) for s in flat)
        return None, None, (f"calendar does not show {target_date:%m/%Y} "
                            f"(found {n_cur} current-month cells, expected {n_days} "
                            f"starting on weekday {wd1}; candidates={candidates})")
    idx = candidates[0] + target_date.day - 1
    r, c = divmod(idx, 7)
    return (int(round(layout["cols"][c])), int(round(layout["rows"][r])),
            {"row": r, "col": c, "state": flat[idx]})


def grab(region=None):
    """Screenshot the search region; returns (rgb ndarray, offset)."""
    import pyautogui
    region = region or CALENDAR_SEARCH_REGION
    img = pyautogui.screenshot(region=region)
    return np.array(img), (region[0], region[1])


def find_date_on_screen(target_date, region=None):
    """Screenshot + read + locate. Returns (x, y, info_or_reason)."""
    rgb, off = grab(region)
    layout = read_layout(rgb, off)
    if layout is None:
        return None, None, "calendar not found in search region"
    return locate_day(layout, target_date)


def is_date_selected(target_date, region=None):
    """True if the target day cell is the highlighted one, False if not,
    None if the calendar could not be read."""
    x, y, info = find_date_on_screen(target_date, region)
    if x is None:
        return None
    return info["state"] == SELECTED


if __name__ == "__main__":
    # Read-only self test: open the SCADA calendar, then run
    #   python calendar_reader.py 2026-11-27
    # It prints the grid it sees and saves calendar_reader_check.png with the
    # target cell marked. Nothing is clicked.
    import sys
    import cv2
    target = datetime.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else datetime.date.today()
    rgb, off = grab()
    lay = read_layout(rgb, off)
    if lay is None:
        sys.exit("Calendar not found in CALENDAR_SEARCH_REGION %s" % (CALENDAR_SEARCH_REGION,))
    print("columns x:", [round(c) for c in lay["cols"]])
    print("rows    y:", [round(r) for r in lay["rows"]])
    for row in lay["states"]:
        print("  ", " ".join(f"{s:>5}" for s in row))
    x, y, info = locate_day(lay, target)
    print(target, "->", (x, y), info)
    out = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if x is not None:
        cv2.circle(out, (x - off[0], y - off[1]), 11, (0, 0, 255), 2)
    cv2.imwrite("calendar_reader_check.png", out)
    print("saved calendar_reader_check.png")
