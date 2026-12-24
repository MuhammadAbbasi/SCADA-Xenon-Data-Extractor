# 00 Mazara Tools Launcher

Pannello unico per avviare con 1 click tutti gli strumenti di `08 - Software - Tools`.

- **Trova da solo gli exe** nella sua cartella (se stesso escluso); nome, descrizione e categoria da `apps.json`.
- **Logo di ogni applicazione** estratto dall'exe (cache in `%LOCALAPPDATA%\Mazara_Tools_Launcher\icons`).
- **Stato**: Pronto / In esecuzione (pulsanti Mostra e Stop) / Bloccato; versione e data dell'exe, badge NUOVO.
- **Ricerca e categorie**.
- **Protezione SCADA**: gli strumenti con `"resource": "scada"` non possono girare insieme, né mentre il lock SCADA condiviso (`scada_lock.py`, usato da Tracker Sync e Auto Downloader) è occupato. Eccezione: `"coexists_with_tracker": true` (06 Auto Downloader).
- Una sola istanza alla volta.

## apps.json

Creato al primo avvio nella cartella degli strumenti; "Modifica apps.json" lo apre. Ogni voce:

```json
{"pattern": "01 SCADA_Dati_Extractor*", "name": "SCADA Dati Extractor",
 "description": "Estrazione dati SCADA ogni 15 minuti", "category": "SCADA",
 "resource": "scada", "coexists_with_tracker": false, "hidden": false}
```

Facoltativi: `icon`, `color`, `logo`. Un nuovo strumento SCADA va aggiunto qui con `"resource": "scada"`.

## Compilazione

```
python -m PyInstaller --noconfirm --clean tools_launcher.spec
```

Copiare `dist\00 Mazara Tools Launcher.exe` in `08 - Software - Tools` (la versione precedente in `.old\`).
