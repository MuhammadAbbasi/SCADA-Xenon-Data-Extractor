# SCADA Auto Downloader v1.4

**Estrazione Automatica & Monitoraggio Report SCADA Tracker (Mazara 01 A2A)**

Software Python / Executable Windows per l'estrazione automatizzata dei report orari CSV dal sistema SCADA Web Client.

---

## 🚀 Novità Versione 1.4 (Tracker Suite Background Coexistence)

1. **Opzione GUI di Coesistenza Codice Tracker (Checkbox di default attiva)**:
   - Nuova casella di controllo nella finestra grafica Tkinter:
     `☑ Codice estrazione dati tracker in esecuzione (pausa oraria :25 - :40)`
   - Selezionata di default all'avvio.

2. **Finestra di Pausa Oraria Automatica (HH:25 fino a HH:40)**:
   - Poiché il codice di estrazione/elaborazione dati dei tracker (`TRACKER_SUITE`) si avvia ogni ora alle **HH:30**, lo SCADA Auto Downloader sospende qualsiasi operazione SCADA tra **HH:25** e **HH:40**.
   - Garantisce la completa assenza di conflitti: niente click concorrenti sullo schermo, niente interferenze sulle finestre e nessun conflitto di scrittura/lock sui file CSV di rete.
   - Alle **HH:40:00**, lo SCADA Auto Downloader riprende automaticamente le estrazioni programmate o il monitoraggio continuo.

3. **Integrazione con Overlay & Notifiche in Tempo Reale**:
   - Durante la finestra di pausa, l'overlay a schermo mostra il badge giallo `ATTESA ●` e la fase `PAUSA TRACKER` con il conto alla rovescia in secondi fino alle HH:40.
   - Possibilità per l'operatore di interrompere l'attesa con `Ctrl+Alt+.` o di forzare il passaggio immediato al passo successivo premendo il pulsante `Avanti >>`.

4. **Supporto Riga di Comando (CLI)**:
   - Nuovi argomenti CLI:
     - `--tracker-running` (default: attivo)
     - `--no-tracker-running` (per disattivare la pausa e scaricare ininterrottamente)

---

## 🛠️ Comandi di Esempio

```bash
# 1. Avvio standard con interfaccia grafica (GUI con checkbox coesistenza attiva di default):
python scada_automation_v1.4.py

# 2. Intervallo di date con monitoraggio continuo e coesistenza tracker attiva:
python scada_automation_v1.4.py -sd 01/08/2026 -ed 14/09/2026 -c -vb

# 3. Download intensivo rapido disattivando la pausa oraria (quando il tracker non è in esecuzione):
python scada_automation_v1.4.py -sd 2026-08-16 -vb --no-tracker-running

# 4. Anteprima senza esecuzione (Dry-Run):
python scada_automation_v1.4.py -sd 2026-08-16 -vb --dry-run
```

---

## 📦 Compilazione Executable (.exe)

Compilato con PyInstaller tramite `scada_automation_v1.4.spec`:

```bash
pyinstaller --noconfirm scada_automation_v1.4.spec
```

Output: `dist/scada_automation_v1.4.exe`.

