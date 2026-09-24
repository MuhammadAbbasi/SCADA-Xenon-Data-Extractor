# SCADA Xenon Data Extractor - Solar Tracker Suite

A comprehensive Python suite for automated extraction, processing, analysis, and reporting of solar tracker angle data from the SCADA Xenon Web Client. Built for the A2A Mazara solar installation (Mazara del Vallo, Sicily, Italy).

---

## Architecture Overview

```
SCADA Web Client -> 00_Auto_Downloader -> 01_Original_files (Raw CSV)
       -> Step 1: EXTRACT (Downsampled CSV)
       -> Step 2: MERGE (1-min resampled dataset)
       -> Step 3: OVERVIEW PLOTS (All trackers & NCU overviews)
       -> Step 4: INDIVIDUAL PLOTS (Target vs Actual per TCU)
       -> Step 5: HEALTH CHECK (Fault & deviation detection)
       -> Step 6-8: REPORT EXPORT (Full PDF, Sample PDF, Official DOCX)
```

---

## Application Versions

| Application | File | Status | Description |
|---|---|---|---|
| **Tracker Suite v3.0** | `TRACKER_SUITE_V3.0.py` | **Production (Latest)** | Modern dark theme, centered windows, Multi-day Plot dialog, robust CSV delimiter parsing, saturated NCU palettes |
| **Tracker Suite v2.14** | `TRACKER_SUITE_V2.14.py` | Stable | Structured logging, worker status dicts, enhanced error dialogues |
| **Tracker Suite v2.13** | `TRACKER_SUITE_V2.13.py` | Archived | UI redesign and modernized styling |
| **Tracker Suite v2.12** | `TRACKER_SUITE_V2.12.py` | Archived | Standalone analysis with matplotlib styling |
| **Tracker Suite v2.11** | `TRACKER_SUITE_V2.11.py` | Archived | Prior release |
| **Tracker Suite v2.10** | `tracker_suite_v2.10_OPTIMIZED.py` | Archived | Initial optimized pipeline release |
| **SCADA Auto-Downloader** | `00_Auto_Downloader/` | Production | Automated SCADA Xenon browser scraper with template matching |
| **Profile Summariser** | `tracker_profile_summary.py` | Production | Aggregates merged CSVs into JSON behavior profiles with 5-minute slots |
| **Coordinate Check** | `coordinate_check.py` | Utility | Mouse and screen coordinate inspector for GUI automation |

---

## Project Structure

```
SCADA-Xenon-Data-Extractor/
├── 00_Auto_Downloader/               # Automated SCADA Xenon web client scraping
│   ├── scada_automation.py           # Core automation engine
│   ├── scada_automation_gui.py       # Desktop UI for scheduler & scraper
│   └── assets/                       # UI button templates and icons
├── TRACKER_SUITE_V3.0.py             # Current Production Application
├── TRACKER_SUITE_V2.14.py            # Previous Production Version
├── TRACKER_SUITE_V2.13.py            # Archived Version
├── TRACKER_SUITE_V2.12.py            # Archived Version
├── TRACKER_SUITE_V2.11.py            # Archived Version
├── tracker_suite_v2.10_OPTIMIZED.py  # Archived Version
├── tracker_profile_summary.py        # 5-minute slot behavior profile generator
├── coordinate_check.py               # Screen coordinate helper for automation
├── YYYY.MM.DD - Report Tracker.docx  # DOCX official report template
├── tracker_suite_logo.svg            # Tracker Suite SVG logo
├── tracker_suite_v3.0_logo.jpg       # v3.0 banner logo
├── tracker_suite_v2.13_logo.jpg      # v2.13 banner logo
├── README.md                         # Project documentation
└── .gitignore                        # Git exclusion rules
```

> **Note on Data Directories**: The raw, processed, and export data folders (`01_Original_files`, `02_DownSampled_Files`, `03_Merged_files`, `04_Tracker_plots_angles`, `05_Tracker_Report_PDF`) total over 2 TB and are strictly excluded from version control via `.gitignore`.

---

## Features & Highlights

### 1. Tracker Suite v3.0
- **Modern Slate Dark Theme**: Professional `#0B0F17` background with `#161F30` cards and vibrant `#2563EB` primary accents.
- **Centered Window Placement**: Automatically centers on any monitor resolution (`1920x1080`, 2K, 4K) upon launch.
- **Dynamic Multi-day Plot Dialog**: Centered modal with live toggle between NCU Aggregate and Single TCU Tracker views.
- **High-Contrast NCU Curves**: Calibrated colormaps (`Blues`, `Greens`, `Reds`) sampled from `0.45` to `0.98` to prevent washed-out white lines on white canvas.
- **Robust CSV Validation**: Automatically detects comma (`,`) and semicolon (`;`) delimiters, dynamically locating timestamp columns and checking date integrity.
- **Interactive Health Dashboard**: Live table with severity pill badges. Double-clicking any row opens the corresponding tracker's angle chart.

### 2. SCADA Auto-Downloader (`00_Auto_Downloader`)
- OpenCV-based template matching to interact with the SCADA Xenon Web Client.
- Automatic navigation, date selection, and batch file export.
- Background worker execution with pause/resume support.

### 3. Profile Summariser (`tracker_profile_summary.py`)
- Reads 1-minute merged datasets and compiles statistical histograms (p05, p50, p95).
- Detects recurring seasonal tracker patterns without outlier skewing.

---

## Pipeline Steps

| Step | Name | Input | Output | Purpose |
|---|---|---|---|---|
| **Step 1** | **EXTRACT** | `01_Original_files/` | `02_DownSampled_Files/` | Filters target and actual angle parameters from raw files |
| **Step 2** | **MERGE** | `02_DownSampled_Files/` | `03_Merged_files/` | Resamples to 1-minute intervals and consolidates daily data |
| **Step 3** | **OVERVIEW** | `03_Merged_files/` | `04_Tracker_plots_angles/` | Generates full-site and per-NCU overview angle curves |
| **Step 4** | **INDIVIDUAL PLOTS**| `03_Merged_files/` | `.../each_tracker_plots/` | Exports individual NCU-TCU comparison plots |
| **Step 5** | **HEALTH CHECK** | `03_Merged_files/` | Health Dashboard | Scans daylight hours for stuck, deviated, or jumping trackers |
| **Step 6** | **FULL PDF** | Overviews & plots | `05_Tracker_Report_PDF/` | Compiles comprehensive 370+ page PDF inspection book |
| **Step 7** | **SAMPLE PDF** | Overviews & sample | `05_Tracker_Report_PDF/` | Creates lightweight PDF with 5 random TCUs per NCU |
| **Step 8** | **DOCX REPORT** | Template & plots | `05_Tracker_Report_PDF/` | Builds formal report matching official client formatting |

---

## Installation & Requirements

### Prerequisites
- Python 3.10 or higher
- Windows 10/11 (with display scaling support)

### Installation
Clone or navigate to the repository directory and install the required dependencies:

```bash
pip install pandas matplotlib astral pytz pyautogui pygetwindow opencv-python numpy tkcalendar python-docx Pillow
```

For running the Tracker Suite GUI only (without the web automation scraper):

```bash
pip install pandas matplotlib astral pytz Pillow python-docx tkcalendar
```

---

## Usage

### Launching the Tracker Suite GUI
```bash
python TRACKER_SUITE_V3.0.py
```

### Launching the SCADA Auto-Downloader
```bash
python 00_Auto_Downloader/scada_automation_gui.py
```

### Running Behavior Profile Summaries
```bash
python tracker_profile_summary.py
```

---

## License

Internal project for A2A Mazara Solar Facility. All rights reserved.
