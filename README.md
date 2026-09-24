# SCADA Tracker Suite v3.0 Pro

Sistema integrato per l'acquisizione, elaborazione, diagnostica avanzata e reportistica automatizzata dei dati telemetrici dei tracker solari (NCU / TCU) dell'impianto fotovoltaico **A2A Mazara del Vallo** (Sicilia, Italia).

---

## 🚀 Avvio Rapido

La suite può essere avviata in due modalità:
1. **Applicazione Eseguibile Standalone (Consigliata)**:
   - Doppio clic su **`TRACKER_SUITE_V3.0.exe`** (nessuna installazione Python richiesta).
2. **Script Python sorgente**:
   - Eseguire: `python TRACKER_SUITE_V3.0.py`
3. **Guida Utente Interattiva**:
   - Aprire **`GUIDA_UTENTE.html`** nel browser per il manuale operativo completo con screenshot annotati e risoluzione anomalie.

---

## 📁 Struttura della Directory

```
07 - Tracker Suite/
├── TRACKER_SUITE_V3.0.exe           # Eseguibile desktop standalone (Produzione)
├── TRACKER_SUITE_V3.0.py            # Codice sorgente principale v3.0 Pro
├── GUIDA_UTENTE.html                # Manuale utente interattivo completo in HTML
├── YYYY.MM.DD - Report Tracker.docx # Template ufficiale per generazione report Word
├── README.md                        # Documentazione principale del progetto
│
├── 00_Auto_Downloader/              # Motore di acquisizione automatica da SCADA Xenon
│   ├── scada_automation_gui.py      # Interfaccia grafica di download automatico
│   └── scada_automation.py          # Script e schedulatori di scraping
│
├── assets/                          # Risorse grafiche e branding ufficiale
│   ├── tracker_suite_logo.ico       # Icona multi-risoluzione per finestre e taskbar
│   ├── tracker_suite_logo.png       # Logo applicativo 512x512 con bordi smussati
│   ├── tracker_suite_v3.0_logo.jpg  # Artwork master ad alta risoluzione
│   └── guida_interfaccia_annotata.png # Screenshot annotato dell'interfaccia
│
├── tools/                           # Strumenti e utility diagnostiche ausiliarie
│   ├── tracker_profile_summary.py   # Aggregatore profili statistici 5-minuti (JSON)
│   ├── restructure.py               # Riorganizzazione cartelle storiche SCADA
│   ├── coordinate_check.py          # Ispezione coordinate schermo per automazione
│   └── README.md                    # Documentazione d'uso delle utility
│
├── archive/                         # Archivio versioni storiche (v2.10 - v2.14)
│   ├── TRACKER_SUITE_V2.14.py       # Release precedente v2.14
│   ├── TRACKER_SUITE_V2.13.py       # Release v2.13
│   ├── TRACKER_SUITE_V2.12.py       # Release v2.12
│   ├── TRACKER_SUITE_V2.11.py       # Release v2.11
│   ├── tracker_suite_v2.10_OPTIMIZED.py # Release v2.10
│   └── README.md                    # Registro storico delle release archiviate
│
└── example_data/                    # Dati di test per validazione ed esercizio
```

---

## ⚡ Pipeline di Elaborazione Dati

```
Client SCADA Xenon -> 00_Auto_Downloader -> 01_Original_files (24 file orari grezzi)
       │
       ▼
 [FASE 1: ESTRAZIONE] ───────────────> Buffer I/O 16MB -> 02_DownSampled_Files (1-min)
       │
       ▼
 [FASE 2: MERGE IN-MEMORY] ──────────> Filtro rumore SCADA -> 03_Merged_files (*_1min_merged.csv)
       │
       ├─────────────────────────────┐
       ▼                             ▼
 [FASE 3: PANORAMICA 8K]       [FASE 4: 370 GRAFICI TCU] 
 (Overview Ultra HD NCU 1..3)  (Trend paralleli Target vs Actual)
       │                             │
       └──────────────┬──────────────┘
                      ▼
               [FASE 5: HEALTH CHECK & AUDIT]
               - Stalli critici a 31.7° (problema meccanico/attuatore)
               - Interventi di sicurezza vento (Wind Stow a ~90°)
               - Errori di comunicazione SCADA e scostamenti limite
                      │
                      ▼
               [REPORTISTICA & DOSSIER]
               - PDF Completo (370 grafici TCU per audit tecnico)
               - PDF Campione casuale rapido
               - Relazione formale Word (.docx) su template aziendale
```

---

## 💻 Requisiti di Sistema

- **Sistema Operativo**: Microsoft Windows 10 / 11 (64-bit) o Windows Server.
- **Accesso di Rete**: Percorso condiviso SMB accessibile (es. `//s01/get/...`).
- **Core CPU**: Rilevamento automatico con quartili di parallelismo configurabili (25%, 50%, 75%, 100%).
- **Librerie Python (per sviluppo da sorgente)**: `customtkinter`, `pandas`, `matplotlib`, `python-docx`, `astral`, `tkcalendar`, `babel`, `pillow`.
