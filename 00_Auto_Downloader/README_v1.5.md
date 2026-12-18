# SCADA Auto Downloader v1.5

**Estrazione Automatica & Monitoraggio Report SCADA Tracker (Mazara 01 A2A)**

Software Python / Executable Windows per l'estrazione automatizzata dei report orari CSV dal sistema SCADA Web Client.

---

## 📖 Lettura del Calendario a Schermo (`calendar_reader.py`)

zenon disegna il calendario da sé (nessun controllo Windows/UI Automation da interrogare), quindi il programma **legge il layout dallo schermo** a ogni selezione invece di usare coordinate fisse:

- barra blu `Wo Mo Di Mi Do Fr Sa So` → centri esatti delle colonne
- numeri di settimana blu nella colonna `Wo` → centri esatti delle righe
- giorni neri = mese corrente, grigi = altri mesi, riquadro nero = selezionato

Da questo trova il giorno 1, **verifica che mese/anno mostrati siano corretti** (numero di giorni + giorno della settimana dell'1), clicca la cella giusta e **conferma che sia evidenziata**. Se il mese è sbagliato ripete la selezione mese/anno; se la data non risulta selezionata annulla l'ora (nessun download errato) e il ciclo esegue il retry automatico. Se il calendario non viene riconosciuto affatto, usa la griglia fissa come prima.

Non serve più calibrare le coordinate dei giorni (le coordinate manuali restano disponibili e hanno priorità se attivate). Per disattivare: `USE_LAYOUT_READER = False`.

Verifica senza click (con il calendario aperto): `python calendar_reader.py 2026-11-27` → stampa la griglia letta e salva `calendar_reader_check.png`.

---

## ⚡ Velocità

- **Attesa caricamento dati intelligente**: invece di 90 s fissi, il programma osserva l'area principale SCADA e prosegue quando i dati sono comparsi e lo schermo è fermo da 5 s (minimo 5 s, massimo `DELAY_LOAD_DATA`). Il pannello di stato e piccole icone lampeggianti vengono ignorati. Disattivabile con `SMART_LOAD_WAIT = False`; soglie in `LOAD_*`.
- **Fine salvataggio**: file ≥ 480 MB, fermo da 3 s e non più bloccato da SCADA (prima 15 s); pausa dopo il salvataggio 2 s (prima 7 s).
- **Data già selezionata**: se il calendario mostra già il giorno giusto evidenziato (ore consecutive dello stesso giorno), i passi mese/anno/giorno vengono saltati.

---

## 🔍 Analisi e Risoluzione del Layout Griglia Calendario

### Struttura reale del calendario SCADA (Misurata direttamente dagli screenshot live):
Il calendario SCADA europeo presenta colonne fisse da Lunedì a Domenica:
`Mo=0, Di=1, Mi=2, Do=3, Fr=4, Sa=5, So=6` con passo colonna fisso $\Delta X = \mathbf{26.0\text{ px}}$.
Le righe settimanali hanno un'interlinea fissa $\Delta Y = \mathbf{20.0\text{ px/riga}}$ (con Riga 0 centrata a $Y = 567$).

Coordinate esatte dei centri cella per **Novembre 2026**:
- **Riga 0**: Lun 26 Ott – Dom 1 Nov ($Y = 567$)
- **Riga 1**: Lun 2 Nov – Dom 8 Nov ($Y = 587$)
- **Riga 2**: Lun 9 Nov – Dom 15 Nov ($Y = 607$)  $\rightarrow$  *Gio 12 Nov: $(872, 607)$, Ven 13 Nov: $(898, 607)$*
- **Riga 3**: Lun 16 Nov – Dom 22 Nov ($Y = 627$)  $\rightarrow$  **Mer 18 Nov: $(846, 627)$, Gio 19 Nov: $(872, 627)$, Ven 20 Nov: $(898, 627)$**
- **Riga 4**: Lun 23 Nov – Dom 29 Nov ($Y = 647$)  $\rightarrow$  *Mer 25 Nov: $(846, 647)$, Gio 26 Nov: $(872, 647)$*
- **Riga 5**: Lun 30 Nov – Dom 6 Dic ($Y = 667$)

### Risoluzione e Verifiche in v1.5:
1. **Algoritmo Griglia Dinamico Standard**:
   `X = 794 + col * 26.0`
   `Y = 567 + row * 20.0`
   - **18 Novembre** (Mercoledì): `row = 3, col = 2` $\rightarrow$ **$(846, 627)$**
   - **19 Novembre** (Giovedì): `row = 3, col = 3` $\rightarrow$ **$(872, 627)$** *(Verificato a schermo: file `19_11_2026_*.csv` scaricati con successo)*
   - **20 Novembre** (Venerdì): `row = 3, col = 4` $\rightarrow$ **$(898, 627)$** *(invece di $(898, 607)$ che selezionava il 13)*
2. **Correzione Verifica Colore (Step 11)**:
   In SCADA Web Client, una data selezionata inverte il background in blu scuro/nero (luminosità media < 130). Il precedente messaggio ingannevole `"Detected: Black text (unselected)"` interpretava erroneamente il background scuro come testo non selezionato. Ora rileva correttamente lo stato di selezione.
3. **Screenshot di Debug**: ogni ciclo salva gli screenshot in `debug_screenshots/` prima e dopo il click.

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

### 5. Tool Interattivo di Calibrazione Dedicato (`calibrate_scada.py`)
È disponibile uno script interattivo guidato per calibrare comodamente giorni e pulsanti senza dover avviare l'intero ciclo SCADA:
```bash
# Avvio con menu interattivo:
python calibrate_scada.py

# Scorciatoie dirette:
python calibrate_scada.py --days      # Calibra tutti i giorni del mese o un intervallo
python calibrate_scada.py --buttons   # Calibra tutti i pulsanti dell'interfaccia SCADA
python calibrate_scada.py --analyze   # Esegue la regressione lineare e ottimizza la formula della griglia
```
- Mostra un banner HUD compatto in primo piano mentre l'utente posiziona il cursore sopra la casella o pulsante.
- Premendo **`SPAZIO`** o **`INVIO`** (o `C` per timer 3s) la coordinata viene registrata e confrontata con la formula teorica.
- I pulsanti calibrati vengono salvati in `button_coordinates.json`, che `scada_automation_v1.5.py` carica automaticamente all'avvio.

---

## ⌨️ Tasti Rapidi Globali (Hotkey)

| Combinazione | Azione | Descrizione |
| :--- | :--- | :--- |
| **`Ctrl+Alt+.`** | **Pausa / Riprendi** | Sospende l'automazione; premuto di nuovo riprende l'esecuzione |
| **`Ctrl+Shift+S`** | **Registra Coordinate Data** | Rileva le coordinate del mouse e apre la finestra di conferma |
| **`Ctrl+Alt+S`** | **Registra Coordinate (Alt)** | Alternativa a Ctrl+Shift+S per la cattura |
| **`Ctrl+Alt+Q`** | **Arresto Completo** | Interrompe ed esce definitivamente dall'automazione |
| **`Ctrl+Alt+O`** | **Porta in Primo Piano** | Riporta il pannello di stato overlay in primo piano in alto a sinistra |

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
