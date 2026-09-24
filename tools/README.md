# Strumenti di Supporto e Diagnostica (Tools)

Cartella dedicata agli script ausiliari e alle utility di elaborazione e calibrazione per l'impianto fotovoltaico di Mazara del Vallo.

---

## 🛠️ Moduli Disponibili

### 1. `tracker_profile_summary.py`
- **Descrizione**: Analizza e aggrega i dataset consolidati a 1 minuto (`03_Merged_files/YYYY/MM/*.csv`) per generare profili statistici di comportamento per ogni tracker TCU in slot temporali di 5 minuti.
- **Metriche**: Calcola percentili di distribuzione (p05, p50, p95) e valori estremi (min/max) di Angolo Target, Angolo Attuale e Scostamento (Attuale - Target).
- **Output**: File JSON strutturati in `03_Merged_files/_summary_json/` per analisi comparative stagionali.

### 2. `restructure.py`
- **Descrizione**: Utility di migrazione e riorganizzazione automatica dell'alberatura delle directory storiche dei report (`YYYY/MM/YYYY-MM-DD`).
- **Funzionalità**: Standardizza percorsi e convenzioni di denominazione per cartelle di dati grezzi, campionati, uniti e grafici.

### 3. `coordinate_check.py`
- **Descrizione**: Utility di calibrazione e ispezione delle coordinate schermo (X, Y) per script di automazione GUI del client SCADA Xenon.
- **Uso**: Eseguire da terminale per ottenere a intervalli regolari la posizione corrente del cursore del mouse.
