# SCADA Auto Downloader v1.5

**Estrazione Automatica & Monitoraggio Report SCADA Tracker (Mazara 01 A2A)**

Software Python / Executable Windows per l'estrazione automatizzata dei report orari CSV dal sistema SCADA Web Client.

---

## 🔍 Analisi e Risoluzione del Layout Griglia Calendario

### Struttura reale del calendario SCADA:
Il calendario SCADA europeo/tedesco presenta colonne fisse da Lunedì a Domenica:
`Mo=0, Di=1, Mi=2, Do=3, Fr=4, Sa=5, So=6` con passo $X \approx 26.95\text{ px}$.

L'interlinea tra settimane successive ($H$) è di **$12.0\text{ px}$** (e non 24.5 px, che saltava due settimane alla volta!):
Per **Novembre 2026** (Riga 0 = 26 Ottobre, $Y = 592$):
- **Riga 0**: Lun 26 Ott – Dom 1 Nov ($Y = 592$)
- **Riga 1**: Lun 2 Nov – Dom 8 Nov ($Y = 604$)
- **Riga 2**: Lun 9 Nov – Dom 15 Nov ($Y = 616$)  $\rightarrow$  *Mer 11 Nov: $(845, 616)$, Gio 12 Nov: $(872, 616)$*
- **Riga 3**: Lun 16 Nov – Dom 22 Nov ($Y = 628$)  $\rightarrow$  **Mer 18 Nov: $(845, 628)$, Gio 19 Nov: $(872, 628)$**
- **Riga 4**: Lun 23 Nov – Dom 29 Nov ($Y = 640$)  $\rightarrow$  *Mer 25 Nov: $(845, 640)$, Gio 26 Nov: $(872, 640)$*
- **Riga 5**: Lun 30 Nov – Dom 6 Dic ($Y = 652$)

### Risoluzione in v1.5:
1. **Algoritmo Griglia Dinamico Calibrato**:
   - Per **12 Novembre** (Giovedì): `row = 2, col = 3` $\rightarrow$ $(872, 616)$
   - Per **18 Novembre** (Mercoledì): `row = 3, col = 2` $\rightarrow$ **$(845, 628)$**
   - Per **19 Novembre** (Giovedì): `row = 3, col = 3` $\rightarrow$ **$(872, 628)$**
   - Per **25 Novembre** (Mercoledì): `row = 4, col = 2` $\rightarrow$ $(845, 640)$
   - Per **26 Novembre** (Giovedì): `row = 4, col = 3` $\rightarrow$ $(872, 640)$
2. **Cattura Automatica Screenshot di Debug**: ad ogni clic di selezione data vengono salvati automaticamente gli screenshot prima e dopo il clic nella cartella `debug_screenshots/` per verificare visivamente l'evidenziazione della cella.
3. **Funzione Coordinate Manuali con Conferma Utente**: l'utente può comunque registrare coordinate ad-hoc premendo **`Ctrl+Shift+S`** (o con il timer 3s nella GUI). Il programma chiede conferma modale prima di salvarle in `date_coordinates.json`.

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
