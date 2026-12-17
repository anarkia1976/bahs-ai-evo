<div align="left">
  <img src="EXTRA/README-IMG/bahs_readme_banner.png" alt="BAHS - Basketball Automation Highlights Suite" width="760">
</div>

**BAHS** è una suite modulare di script Python progettata per automatizzare la produzione di video di pallacanestro (*Highlights*, *Gameday*, *Friendly Match*) a partire dai filmati sorgente inseriti nella cartella `IN/`, affiancata dall'interfaccia grafica desktop modulare **`bahs_gui.py`** (con moduli dedicati in `GUI/` o nella root) e dall'esecuzione diretta dei singoli script da riga di comando.

La pipeline gestisce in automatico la preparazione o l'unione dei video originali, l'identificazione interattiva dei timestamp, il taglio parallelo delle clip, la conversione verticale in formato **REEL (9:16)** con tracciamento palla e persone tramite **YOLO** (`ultralytics`) e smoothing/interpolazione dei centri, la normalizzazione parallela e fusione con transizioni **FFmpeg Xfade** (o `cycle_mix`/`basket_flash`/`no-fade`), l'aggiunta della traccia musicale con fade-out finale e la sovraimpressione combinata di **titolo, sottotitolo, sommario animati e logo** in un singolo passaggio. Le logiche comuni, la gestione risorse/GPU, i percorsi, il logging e le utilità sui file sono centralizzati in **`bahs_core.py`**.

---

## 📁 Struttura visiva del progetto

```text
BAHS/
├── 📂 IN/                                 # 🔒 [PROTETTA] Video sorgente in ingresso (.mp4, .mov, .avi, .mkv, .m4v, .webm)
├── 📂 OUT/                                # ⚙️ File intermedi (video unito, timestamps.txt, clip 1080P e clip REEL)
├── 📂 FINAL/                              # 🏆 Video assemblati e output finali (fade, music, text, logo)
├── 📂 TMP/                                # 🧹 File temporanei di elaborazione e scrittura atomica (.part.mp4, .part.txt)
├── 📂 LOG/                                # 📜 File di log dettagliati con timestamp e report Excel YOLO (.xlsx)
├── 📂 MUSIC/                              # 🔒 [PROTETTA] Tracce audio/musicali di sottofondo (.mp3, .wav, .aac, .m4a, .ogg, .flac)
├── 📂 EXTRA/                              # 🔒 [PROTETTA] Risorse della suite (logo.*, font_*, gui_settings.json, bahs_icon.ico)
│   ├── 📂 BACKUP/                         # 💾 Backup automatico delle risorse sostituite dalla GUI (logo, font)
│   ├── 📂 MODEL/                          # 🤖 Pesi dei modelli YOLO (yolo26n.pt .. yolo26x.pt)
│   └── 📂 README-IMG/                     # 🖼️ Asset grafici README e banner opzionale GUI (bahs_ui_header.png)
│
├── 🧩 bahs_core.py                        # 🛠️ Modulo condiviso (risorse CPU/RAM/GPU, percorsi, log, nomi, timestamp)
├── 🖥️ bahs_gui.py                         # 🖥️ Entry point dell'interfaccia grafica desktop (layout, tab, polling log)
├── 📂 GUI/                                # 🧩 Moduli GUI (supportati sia nella root che in GUI/)
│   ├── ⚙️ bahs_gui_settings.py            # 💾 Gestione dichiarativa e sanitizzazione di EXTRA/gui_settings.json
│   ├── 🧱 bahs_gui_widgets.py             # 🎛️ Widget custom (SystemStatsStrip, InFolderCard, LED stato, scroll container)
│   ├── 🎨 bahs_gui_assets.py              # 📦 Gestione asset EXTRA/ e MUSIC/, backup, anteprime e player ffplay
│   ├── 🖌️ bahs_gui_icons.py               # 🖼️ Registro icone supersampled Pillow (Lineare/Pieno/Basket) e banner/ico
│   ├── 🎞️ bahs_gui_preview.py             # ✨ Anteprima animata in loop delle 54 transizioni FFmpeg Xfade
│   └── 🚀 bahs_gui_runner.py              # 🧵 Esecuzione pipeline singola/multi-stage, progress, stop e pulizia cartelle
│
├── 🔗 02_BAHS_merge-originals-ALL.py      # 🔗 Copia o remux/concatenazione dei video originali da IN/ a OUT/
├── ⏱️ 03_BAHS_identify-timestamps-ALL.py  # ⏱️ Player interattivo OpenCV per la registrazione dei timestamp
├── ✂️ 04_BAHS_split-original-ALL.py       # ✂️ Taglio parallelo delle clip 1080P dal video unito in base ai timestamp
├── 🏀 05_BAHS_convert-clips-REEL.py       # 🏀 Tracciamento palla/persone con YOLO, interpolazione/smoothing e crop REEL 9:16
├── 🎞️ 06_BAHS_merge-clips-ALL.py          # 🎞️ Normalizzazione parallela e unione clip con transizioni, flash o no-fade
├── 🎶 07_BAHS_add-music-overlay-ALL.py    # 🎶 Mix traccia musicale di sottofondo con fade-out finale
├── 🏷️ 11_BAHS_add-text-logo-overlay-ALL.py# 🏷️ Sovraimpressione animata di titolo, sottotitolo, sommario e logo
├── 📄 requirements.txt                    # 📦 Dipendenze Python del progetto
└── 📄 README.md                           # 📖 Documentazione completa della suite
```

---

## 🗂️ Dettaglio delle cartelle e del modulo core

Gli script verificano e creano automaticamente tutte le cartelle necessarie all'avvio tramite `ensure_project_dirs()` in `bahs_core.py`:

* 🧩 **`bahs_core.py`**: modulo centrale importato da tutti gli script della suite. Raccoglie costanti condivise (`REQUIRED_DIRS`, estensioni video/audio/font/logo/modelli, `NO_MUSIC_TYPES`, formati ammessi e colori ANSI), rilevamento risorse hardware (`compute_system_resources`) e GPU/encoder (`detect_gpu_and_encoder`), verifica strumenti `ffmpeg`/`ffprobe`, normalizzazione di slug/formati/nomi di step e clip REEL, inizializzazione dei logger di step (`setup_step_logger`), parsing/formattazione tempi, gestione file timestamp e pulizia sicura dei file temporanei (`cleanup_temp_paths`).
* 📥 **`IN/`** *(protetta dalla pulizia)*: contiene i video originali della partita da elaborare.
* ⚙️ **`OUT/`**: ospita i file intermedi generati dalla pipeline, tra cui il video originale unito (`{TIPO}_{FORMATO}_merged_orig.mp4`), i file dei timestamp (`{TIPO}_{FORMATO}_timestamps.txt` e il file sincronizzato `timestamps.txt`) e le singole clip ritagliate (`{TIPO}_1080P_clip_XX_...mp4` e `{TIPO}_REEL_clip_XX_...mp4`).
* 🏆 **`FINAL/`**: raccoglie i video assemblati delle varie fasi fino al render definitivo con testo e logo (`*text_logo.mp4`), scritti in modo atomico tramite `.part.mp4` e `os.replace()`.
* 🧹 **`TMP/`**: cartella di appoggio per file temporanei di elaborazione, liste di concatenazione, font copiati in sessione e file parziali `.part.mp4` / `.part.txt` (ripulita automaticamente al termine degli step, allo stop o alla chiusura della GUI).
* 📜 **`LOG/`**: salva un file `.log` per ogni esecuzione e gli eventuali report Excel (`.xlsx`) generati dallo step `05` con l'opzione `--verbose` attiva.
* 🎵 **`MUSIC/`** *(protetta dalla pulizia)*: contiene i brani musicali utilizzati per l'overlay audio (`.mp3`, `.wav`, `.m4a`, `.aac`, `.flac`, `.ogg`).
* 🧰 **`EXTRA/`** *(protetta dalla pulizia)*: contiene `gui_settings.json`, icona finestra opzionale (`bahs_icon.ico`), logo (`logo.*`), font specifici (`font_title.*`, `font_sub_title.*`, `font_summary.*` con fallback `font.ttf`), la sottocartella **`EXTRA/BACKUP/`** (backup automatico delle risorse sostituite dalla GUI), **`EXTRA/MODEL/`** (pesi YOLO) ed **`EXTRA/README-IMG/`** (banner README e banner opzionale GUI `bahs_ui_header.png`).

---

## 🧩 Architettura modulare della GUI

La GUI è costruita con `ttkbootstrap` (tema `darkly`, con fallback a `tkinter.ttk`) e `Pillow`, suddivisa in moduli indipendenti (caricati sia dalla root del progetto sia da `GUI/`):

* **`bahs_gui.py`**: entry point dell'applicazione (`BahsGuiApp`). Gestisce inizializzazione finestra, dark titlebar su Windows, `AppUserModelID`, rendering del banner/header, schede (*Pipeline & Step*, *Parametri Avanzati*, *Risorse Personalizzate*), barra azioni inferiore, log live con polling periodico e monitoraggio della cartella `IN/`.
* **`bahs_gui_settings.py`**: definizione dichiarativa (`build_setting_specs`) e gestione di lettura/scrittura/sanitizzazione di `EXTRA/gui_settings.json` (`SettingsManager`), incluso il supporto a chiavi legacy per le dimensioni font e il salvataggio della geometria/stato finestra.
* **`bahs_gui_widgets.py`**: componenti grafici riutilizzabili: contenitori scrollabili (`build_scrollable_container`), `SystemStatsStrip` (4 card per CPU, RAM disponibile con barra dinamica, Worker attivi e Preset), `InFolderCard` (stato e pulsanti *Carica Video in IN...*, *Pulisci IN/*, *Aggiorna*), intestazioni step/guide parametri e `StatusLedController` (LED di stato animato con conteggio step).
* **`bahs_gui_assets.py`**: classe `AssetsManager` per la scansione e installazione di logo, font dedicati (`font_title`, `font_sub_title`, `font_summary`), colore linea di separazione e tracce in `MUSIC/`, con backup automatico in `EXTRA/BACKUP/`, generazione anteprime grafiche e ascolto audio integrato tramite `ffplay` (o player di sistema su Windows).
* **`bahs_gui_icons.py`**: registro icone supersampled disegnate con Pillow (`IconRegistry`) negli stili **`Lineare`**, **`Pieno`** e **`Basket`**, caricamento di `EXTRA/bahs_icon.ico` e `EXTRA/README-IMG/bahs_ui_header.png`, icona pallone procedurale e anteprime font.
* **`bahs_gui_preview.py`**: elenco delle transizioni supportate (`WIKI_XFADE_CHOICES` + `cycle_mix` e `basket_flash`, 54 totali) e widget `TransitionPreviewBox` che mostra un'anteprima animata in loop dell'effetto selezionato (con opzione flash).
* **`bahs_gui_runner.py`**: classe `PipelineRunner` per gestione file in `IN/`, pulizia cartelle di lavoro (`TMP/`, `OUT/`, `FINAL/`, `LOG/`) sia totale sia preservando i file timestamp (`Pulisci Cartelle (but not timestamps)`), pulizia log (`Pulisci Logs`), esecuzione singoli step, **Pipeline Singola** e **Pipeline Completa multi-stage** (*Highlights 1080p -> Highlights Reel -> Gameday*), lettura `[PROGRESS] X%` e interruzione sicura dell'albero processi FFmpeg/Python.

---

## 🎬 Moduli della pipeline

* 🔗 **`02_BAHS_merge-originals-ALL.py`**: copia direttamente un singolo `.mp4` da `IN/` (copia buffered), oppure esegue il remux o la concatenazione (`-c copy` con `+faststart`) in `OUT/{TIPO}_{FORMATO}_merged_orig.mp4`, riportando il progresso reale tramite `-progress pipe:1`.
* ⏱️ **`03_BAHS_identify-timestamps-ALL.py`**: player interattivo OpenCV a schermo intero per segnare i timestamp durante gli *Highlights*:
  * `[SPAZIO]` registra timestamp
  * `[P]` pausa / riprendi
  * `[F / R]` ±5 secondi
  * `[G / T]` ±5 minuti
  * `[Q]` salva ed esci
  Sincronizza `OUT/timestamps.txt` con scrittura atomica (`.part.txt` → `os.replace()`), ancora l'avanzamento al tempo reale (default `1.0x`, selezionabili `2.0x` e `4.0x`) e ottimizza seek/redraw.
* ✂️ **`04_BAHS_split-original-ALL.py`**: legge i timestamp validi dal file dedicato in `OUT/` o da `OUT/timestamps.txt`, filtra quelli oltre la durata del video e taglia in parallelo (`ThreadPoolExecutor`) le clip `1080P` (`libx264`, `-crf 18`, `yuv420p`, `aac` `192k`) con margini `--before` e `--after` (default `3.0s` ciascuno) e scrittura atomica tramite `TMP/`.
* 🏀 **`05_BAHS_convert-clips-REEL.py`**: converte le clip in formato verticale **REEL (`1080x1920`, 9:16)** usando **YOLO** (`ultralytics`, modelli selezionabili `yolo26n.pt` .. `yolo26x.pt` in `EXTRA/MODEL/`, con download automatico se assenti). Colma i buchi fino a `--gap-frames`, applica lo smoothing esponenziale `--alpha`, supporta `--imgsz`, `--device` (`auto | cuda | cpu`) e `--verbose` (report Excel `.xlsx` in `LOG/`), renderizzando con `libx264`, `h264_nvenc` o `h264_amf`.
* 🎞️ **`06_BAHS_merge-clips-ALL.py`**: normalizza le clip in parallelo a `30 fps`, `yuv420p` e audio stereo `48000 Hz` (generando una traccia silenziosa `anullsrc` se priva di audio, con fade-in/fade-out e flash bianco opzionale) e le unisce in `FINAL/` tramite `xfade` / `acrossfade` (54 transizioni disponibili inclusi `cycle_mix` e `basket_flash`), oppure in concatenazione diretta `-c copy` con `--no-fade`.
* 🎶 **`07_BAHS_add-music-overlay-ALL.py`**: mixa la traccia musicale di sottofondo da `MUSIC/` con l'audio originale applicando il fade-out finale e mantenendo il flusso video in copia (`-c:v copy`). Saltato automaticamente per tipologie in `NO_MUSIC_TYPES` (`GAMEDAY`, `FRIENDLY MATCH`).
* 🏷️ **`11_BAHS_add-text-logo-overlay-ALL.py`**: applica in un **singolo passaggio FFmpeg** la sovraimpressione animata di **titolo**, **linea di separazione** (`--line-color`, default `#00FF66`), **sottotitolo**, **sommario** (`--sommario`) e **logo** (`logo.*` in `EXTRA/`), per la durata `--duration` (default `15.0s`). Supporta effetti indipendenti (`a_blocchi` / *A blocchi stile Canva* di default, `fade`, `fade_slide_left`, `slide_left`, `slide_right`, `slide_up`, `slide_down`, `fade_slide_up`, `static`), font dedicati (`font_title`, `font_sub_title`, `font_summary` con fallback `font.ttf`) e dimensioni font separate per **`1080P`** (`Auto`: `80/64/44`) e **`REEL`** (`Auto`: `80/54/38`).

---

## 🔄 Flussi di esecuzione della pipeline

| Modalità selezionata | Formato | Sequenza degli step eseguiti |
| :--- | :---: | :--- |
| 🏆 **HIGHLIGHTS** | `1080P` | `02` Merge → `03` Timestamps *(saltato se già validi)* → `04` Split → `06` Merge Clips → `07` Music → `11` Text + Logo |
| 📱 **HIGHLIGHTS** | `REEL` | `02` Merge → `03` Timestamps *(saltato se già validi)* → `04` Split → **`05` Convert REEL (YOLO)** → `06` Merge Clips → `07` Music → `11` Text + Logo |
| 🏟️ **GAMEDAY / FRIENDLY MATCH** | `1080P` | `02` Merge → `11` Text + Logo *(senza musica)* |
| 🚀 **Pipeline Completa (GUI)** | Multi-stage | `HIGHLIGHTS 1080P` → `HIGHLIGHTS REEL` → `GAMEDAY 1080P` |

---

## 🛠️ Guida all'utilizzo

### 1️⃣ Avvio tramite Interfaccia Grafica (`bahs_gui.py`)
```bash
python bahs_gui.py
```
Dalla GUI puoi selezionare la cartella base, scegliere lo stile icone (`Lineare`, `Pieno`, `Basket`), caricare i video in `IN/`, gestire logo, font (`font_title`, `font_sub_title`, `font_summary`), colore linea e musica dalla scheda **Risorse Personalizzate**, configurare i parametri nella scheda **Parametri Avanzati** (incluse anteprima transizioni Xfade e dimensioni font separate `1080P`/`REEL`) e avviare uno step singolo, la **Pipeline Singola** o la **Pipeline Completa**.

### 2️⃣ Esecuzione manuale dei singoli script da CLI

* 🔗 **Unione o preparazione originali**:
  ```bash
  python 02_BAHS_merge-originals-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P --auto
  ```
* ⏱️ **Identificazione timestamp**:
  ```bash
  python 03_BAHS_identify-timestamps-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P --speed 1.0
  ```
* ✂️ **Taglio clip da timestamp**:
  ```bash
  python 04_BAHS_split-original-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P --before 3.0 --after 3.0 --auto
  ```
* 🏀 **Conversione clip in REEL con tracciamento YOLO**:
  ```bash
  python 05_BAHS_convert-clips-REEL.py --base-dir . --tipo HIGHLIGHTS --model yolo26n.pt --device auto --conf 0.18 --alpha 0.04 --gap-frames 90 --imgsz 640 --auto
  ```
* 🎞️ **Unione clip con transizioni**:
  ```bash
  python 06_BAHS_merge-clips-ALL.py --base-dir . --tipo HIGHLIGHTS --formato REEL --transition fade --auto
  ```
  *(Supporta tutte le transizioni FFmpeg Xfade, `cycle_mix`, `basket_flash`, `--flash` e `--no-fade`.)*
* 🎶 **Aggiunta musica con fade-out finale**:
  ```bash
  python 07_BAHS_add-music-overlay-ALL.py --base-dir . --tipo HIGHLIGHTS --formato REEL --auto
  ```
* 🏷️ **Sovraimpressione testo e logo in singolo passaggio**:
  ```bash
  python 11_BAHS_add-text-logo-overlay-ALL.py --base-dir . --tipo HIGHLIGHTS --sottotitolo "CAMPIONATO - TEAM vs TEAM" --sommario "" --formato REEL --duration 15.0 --line-color "#00FF66" --title-effect a_blocchi --subtitle-effect a_blocchi --summary-effect a_blocchi --auto
  ```

---

## ⚙️ Requisiti di sistema

* 🐍 **Python 3.10+** con le librerie installate tramite `pip install -r requirements.txt` (`opencv-python`, `numpy`, `tqdm`, `ultralytics`, `torch`, `psutil`, `Pillow`, `ttkbootstrap`).
* 🎥 **FFmpeg & FFprobe** installati e configurati nella variabile d'ambiente `PATH` (con eventuale supporto encoder hardware `h264_nvenc` / `h264_amf` e `ffplay` per l'anteprima audio dalla GUI).