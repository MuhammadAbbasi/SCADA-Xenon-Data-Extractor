# SCADA Auto Downloader v1.5

**Estrazione Automatica & Monitoraggio Report SCADA Tracker (Mazara 01 A2A)**

Software Python / Executable Windows per l'estrazione automatizzata dei report orari CSV dal sistema SCADA Web Client.

---

## 🔍 Analisi e Risoluzione del Problema di Selezione Data (18 Nov vs 25 Nov)

### Causa della selezione errata:
Nel mese di **Novembre 2026**, il 1° giorno del mese è una **Domenica** (`weekday = 6`).
Nelle versioni precedenti (v1.4 e inferiori), la funzione `get_date_grid_coords()` calcolava il lunedì di riferimento sottraendo il giorno della settimana (`first_day - timedelta(days=6)` = **26 Ottobre**).
Questo faceva presumere all'algoritmo che la prima riga visibile del calendario (Riga 0) contenesse l'intera settimana dal 26 Ottobre al 1° Novembre.

Tuttavia, nell'interfaccia SCADA Web Client / calendario europeo, quando si visualizza Novembre la **Riga 0 inizia con Lunedì 2 Novembre** (Settimana 45):
- **Riga 0**: Lun 2 Nov – Mer 4 Nov – Dom 8 Nov
- **Riga 1**: Lun 9 Nov – Mer 11 Nov – Dom 15 Nov
- **Riga 2**: Lun 16 Nov – **Mer 18 Nov** – Dom 22 Nov  *(posizione reale di 18 Nov: Y = 616)*
- **Riga 3**: Lun 23 Nov – **Mer 25 Nov** – Dom 29 Nov  *(posizione reale di 25 Nov: Y = 640)*

A causa del calcolo basato sul 26 Ottobre, `row` per il 18 Novembre risultava:
$$\text{delta} = (18\text{ Nov} - 26\text{ Ott}) = 23\text{ giorni} \implies \text{row} = 23 // 7 = \mathbf{3}$$
Il software cliccava quindi alla **Riga 3** ($Y = 640$), dove sullo schermo si trova esattamente il **25 Novembre**, ovvero esattamente **una riga sotto (24.5 pixel più in basso)**.

### Risoluzione in v1.5:
1. **Correzione algoritmo griglia calendario**: se il mese inizia di domenica, la settimana della Riga 0 viene allineata al lunedì 2 Novembre, calcolando correttamente `row = 2` ($Y = 616$) per il 18 Novembre.
2. **Nuova funzione Coordinate Manuali con Conferma Utente**: l'utente può registrare la posizione esatta della data con il nuovo comando **`Ctrl+Shift+S`** (non bloccato da Windows) oppure con il pulsante timer **`⏱️ Cattura (3s)`**. L'automazione visualizza a schermo la posizione catturata e chiede conferma prima di salvarla. Quando salvata, l'automazione **segue esclusivamente tali coordinate**, bypassando qualsiasi calcolo o ricerca visiva.

---

## 🚀 Novità Versione 1.5

### 1. Pausa e Ripresa con `Ctrl+Alt+.` (Invece di terminare l'esecuzione)
- Premendo **`Ctrl+Alt+.`** l'automazione entra in stato di **PAUSA** immediata e sicura:
  - Non interrompe drasticamente il programma né perde lo stato dei download.
  - L'overlay a schermo mostra il badge lampeggiante `IN PAUSA ●` e il titolo `SCADA v1.5 — IN PAUSA`.
  - Il pulsante nell'overlay commuta automaticamente in **`Riprendi ▶`**.
  - Premendo nuovamente **`Ctrl+Alt+.`** (oppure cliccando `Riprendi ▶` sull'overlay), l'automazione riprende esattamente da dove era stata sospesa.
- Per interrompere completamente l'automazione, è disponibile il nuovo tasto rapido dedicato **`Ctrl+Alt+Q`** o il pulsante **`Stop ✕`** in rosso sull'overlay.

### 2. Selezione Coordinate Manuali con `Ctrl+Shift+S` e Finestra di Conferma
- Nel pannello grafico iniziale (GUI) è presente la sezione:
  **`COORDINATE MANUALI DATA (Ctrl+Shift+S)`**:
  1. Spuntare `Usa coordinate manuali personalizzate per la data`.
  2. Scegliere la **Data Target** (es. `18/11/2026`).
  3. Per registrare le coordinate:
     * **Opzione A (Tasto rapido)**: Spostare il cursore sopra il giorno nel calendario SCADA e premere **`Ctrl+Shift+S`** (supportato anche `Ctrl+Alt+S` come alternativa).
     * **Opzione B (Timer 3s)**: Cliccare su **`⏱️ Cattura (3s)`** ed entro 3 secondi posizionare il mouse sulla cella desiderata senza toccare la tastiera.
  4. **Finestra di Conferma Automatica**:
     * Il programma riproduce un segnale sonoro e porta in primo piano una finestra di dialogo modale che mostra:
       - La data target selezionata.
       - Le coordinate $X$ e $Y$ rilevate.
     * Chiede esplicitamente all'utente: *“Vuoi confermare e salvare queste coordinate per questa data?”*.
     * **Se confermato**: salva le coordinate nel file `date_coordinates.json` e aggiorna l'interfaccia con spunta verde.
     * **Se annullato**: non altera le coordinate esistenti.
  5. Pulsante `Elimina` per rimuovere la coordinata salvata per la data selezionata.

### 3. Salvataggio Persistente delle Coordinate (`date_coordinates.json`)
- Le coordinate confermate vengono salvate automaticamente nel file **`date_coordinates.json`** nella cartella del programma.
- All'avvio successivo o su altre sessioni per quel giorno, il software ricarica automaticamente le coordinate salvate.
- Durante l'estrazione oraria del report, quando viene elaborata quella data, il software **segue solo quelle coordinate manuali**:
  `[MANUALE] Coordinate manuali ATTIVE per 2026-11-18: Point(x=845, y=616). Clicco direttamente!`

### 4. Supporto Riga di Comando (CLI)
- Parametro CLI per impostare manualmente coordinate:
  `--manual-coords YYYY-MM-DD=X,Y` (es. `--manual-coords 2026-11-18=845,616`)

---

## ⌨️ Tasti Rapidi Globali (Hotkey)

| Combinazione | Azione | Descrizione |
| :--- | :--- | :--- |
| **`Ctrl+Alt+.`** | **Pausa / Riprendi** | Sospende l'automazione; premuto di nuovo riprende l'esecuzione |
| **`Ctrl+Shift+S`** | **Registra Coordinate Data** | Rileva le coordinate del mouse e apre la finestra di conferma |
| **`Ctrl+Alt+S`** | **Registra Coordinate (Alt)** | Alternativa a Ctrl+Shift+S per la cattura |
| **`Ctrl+Alt+Q`** | **Arresto Completo** | Interrompe ed esce definitivamente dall'automazione |

---

## 🛠️ Comandi di Esempio

```bash
# 1. Avvio standard con interfaccia grafica (GUI):
python scada_automation_v1.5.py

# 2. Intervallo di date con coordinate manuali via CLI:
python scada_automation_v1.5.py -sd 2026-11-18 -st 00 -et 23 --manual-coords 2026-11-18=845,616

# 3. Intervallo con modalità continua e coesistenza tracker attiva:
python scada_automation_v1.5.py -sd 18/11/2026 -ed 20/11/2026 -c -vb

# 4. Anteprima senza esecuzione (Dry-Run):
python scada_automation_v1.5.py -sd 2026-11-18 --dry-run
```

---

## 📦 Compilazione Executable (.exe)

Compilazione tramite `scada_automation_v1.5.spec`:

```bash
pyinstaller --noconfirm scada_automation_v1.5.spec
```

Output: `dist/scada_automation_v1.5.exe`.
