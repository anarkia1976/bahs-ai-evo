<div align="left">
  <img src="EXTRA/README-IMG/bahs_readme_banner.png" alt="BAHS - Basketball Automation Highlights Suite" width="760">
</div>

**BAHS** è una suite modulare di script Python progettata per automatizzare la produzione di video di pallacanestro (*Highlights*, *Gameday*, *Friendly Match* e formati *Custom*) a partire dai filmati sorgente inseriti nella cartella `IN/`, affiancata dall'interfaccia grafica desktop **`bahs_gui.py`** e dall'esecuzione diretta dei singoli moduli da riga di comando.

La pipeline gestisce in automatico la preparazione o l'unione dei video originali, l'identificazione interattiva dei timestamp, il taglio parallelo delle clip, la conversione verticale in formato **REEL (9:16)** con tracciamento palla e persone tramite **YOLO** (`ultralytics`) e smoothing/interpolazione dei centri, la normalizzazione parallela e fusione con dissolvenze incrociate (`xfade`/`acrossfade`) o transizioni dedicate, l'aggiunta della traccia musicale con fade-out finale e la sovraimpressione combinata di testi animati e logo in un singolo passaggio. Le logiche comuni, la gestione risorse/GPU, i percorsi, il logging e le utilità sui file sono centralizzati in **`bahs_core.py`**.

---

## 📁 Struttura visiva del progetto

```text
BAHS/
├── 📂 IN/                                 # 🔒 [PROTETTA] Video sorgente in ingresso (.mp4, .mov, .avi, .mkv, .m4v, .webm)
├── 📂 OUT/                                # ⚙️ File intermedi (video unito, timestamps.txt, clip 1080P e clip REEL)
├── 📂 FINAL/                              # 🏆 Video assemblati e output finali (fade, music, text, logo)
├── 📂 TMP/                                # 🧹 File temporanei di elaborazione e scrittura atomica (.part.mp4)
├── 📂 LOG/                                # 📜 File di log dettagliati con timestamp di esecuzione
├── 📂 MUSIC/                              # 🔒 [PROTETTA] Tracce audio/musicali di sottofondo
├── 📂 EXTRA/                              # 🔒 [PROTETTA] Risorse aggiuntive della suite (logo.*, font, gui_settings.json)
│   ├── 📂 BACKUP/                         # 💾 Backup automatico delle risorse sostituite dalla GUI (logo, font)
│   └── 📂 MODEL/                          # 🤖 Pesi del modello YOLO (es. yolo26x.pt)
│
├── 🧩 bahs_core.py                        # 🛠️ Modulo condiviso (risorse CPU/RAM/GPU, percorsi, log, nomi, timestamp)
├── 🖥️ bahs_gui.py                         # 🖥️ Interfaccia grafica desktop (pipeline, parametri, risorse, log live)
├── 🔗 02_BAHS_merge-originals-ALL.py      # 🔗 Copia o remux/concatenazione dei video originali da IN/ a OUT/
├── ⏱️ 03_BAHS_identify-timestamps-ALL.py  # ⏱️ Player interattivo OpenCV per la registrazione dei timestamp
├── ✂️ 04_BAHS_split-original-ALL.py       # ✂️ Taglio parallelo delle clip dal video unito in base ai timestamp
├── 🏀 05_BAHS_convert-clips-REEL.py       # 🏀 Tracciamento palla/persone con YOLO, interpolazione/smoothing e crop REEL 9:16
├── 🎞️ 06_BAHS_merge-clips-ALL.py          # 🎞️ Normalizzazione parallela e unione clip con transizioni, flash o no-fade
├── 🎶 07_BAHS_add-music-overlay-ALL.py    # 🎶 Mix traccia musicale di sottofondo con fade-out finale
├── 🏷️ 11_BAHS_add-text-logo-overlay-ALL.py# 🏷️ Sovraimpressione animata di testi e logo in singolo passaggio FFmpeg
├── 📄 requirements.txt                    # 📦 Dipendenze Python del progetto
└── 📄 README.md                           # 📖 Documentazione completa della suite
```

---

## 🗂️ Dettaglio delle cartelle e del modulo core

Gli script verificano e creano automaticamente tutte le cartelle necessarie all'avvio tramite `ensure_project_dirs()` in `bahs_core.py`:

* 🧩 **`bahs_core.py`**: modulo centrale importato da tutti gli script della suite. Raccoglie costanti condivise (`REQUIRED_DIRS`, estensioni video/audio/font/logo/modelli, `NO_MUSIC_TYPES`, formati ammessi e colori ANSI), rilevamento risorse hardware (`compute_system_resources`) e GPU/encoder (`detect_gpu_and_encoder`), verifica strumenti `ffmpeg`/`ffprobe`, normalizzazione di slug/formati/nomi di step e clip REEL (`build_effect_slug`, `build_stage_name`, `extract_stage_effect`, `find_stage_candidates`, `build_reel_clip_name`), inizializzazione dei logger di step (`setup_step_logger`), parsing/formattazione tempi, gestione file timestamp e pulizia sicura dei file temporanei (`cleanup_temp_paths`).
* 📥 **`IN/`** *(protetta dalla pulizia)*: contiene i video originali della partita da elaborare.
* ⚙️ **`OUT/`**: ospita i file intermedi generati dalla pipeline, tra cui il video originale unito (`{TIPO}_{FORMATO}_merged_orig.mp4`), i file dei timestamp (`{TIPO}_{FORMATO}_timestamps.txt` e il file sincronizzato `timestamps.txt`) e le singole clip ritagliate (`{TIPO}_{FORMATO}_clip_XX_...mp4` e `{TIPO}_REEL_clip_XX_...mp4`).
* 🏆 **`FINAL/`**: raccoglie i video assemblati delle varie fasi fino al render definitivo con testo e logo (`*text_logo.mp4`), scritti in modo atomico tramite `.part.mp4` e `os.replace()`.
* 🧹 **`TMP/`**: cartella di appoggio per file temporanei di elaborazione, liste di concatenazione, font copiati in sessione e file parziali `.part.mp4` (ripulita automaticamente al termine degli step o all'interruzione dalla GUI).
* 📜 **`LOG/`**: salva un file `.log` per ogni esecuzione con informazioni su risorse hardware (CPU/RAM/GPU), parametri, statistiche YOLO ed eventuali errori.
* 🎵 **`MUSIC/`** *(protetta dalla pulizia)*: contiene i brani musicali utilizzati per l'overlay audio (`.mp3`, `.wav`, `.m4a`, `.aac`, `.flac`, `.ogg`).
* 🧰 **`EXTRA/`** *(protetta dalla pulizia)*: contiene risorse extra (`font_title.ttf`, `font_sub_title.ttf` o `font.ttf` e file immagine `logo.*`), la sottocartella **`EXTRA/BACKUP/`** (usata dalla GUI per conservare i file sostituiti) e la sottocartella **`EXTRA/MODEL/`** (creata quando `include_model_dir=True`), dove viene caricato o scaricato il modello YOLO utilizzato per il tracking.

---

## 🧩 Scopo dei singoli script e dell'interfaccia grafica

### 🧩 Modulo condiviso
* **`bahs_core.py`**: fornisce l'infrastruttura comune a tutta la suite, evitando duplicazioni tra i vari moduli (gestione console ANSI e disabilitazione QuickEdit su Windows, stima RAM/CPU/worker/preset, rilevamento dispositivi CUDA e encoder `h264_nvenc` / `h264_amf` / `libx264`, creazione cartelle, logging per singolo step, lettura/sincronizzazione timestamp e rimozione file temporanei).

### 🖥️ Interfaccia grafica desktop
* **`bahs_gui.py`**: interfaccia grafica basata su `ttkbootstrap` (con fallback `tkinter` standard), `Pillow` e `tkinter-icons` (`MaterialIcon` di default, con fallback `Pillow`) per gestire il progetto e la pipeline senza riga di comando. Include:
  * selezione della cartella base, inizializzazione cartelle, anteprima del logo in `EXTRA/`, caricamento/pulizia video in `IN/` e pulizia delle cartelle di lavoro (`TMP/`, `OUT/`, `FINAL/`, `LOG/`);
  * salvataggio e ripristino automatico delle impostazioni e della geometria finestra in `EXTRA/gui_settings.json`;
  * esecuzione completa o del singolo step (con avvio automatico di `04` — ed eventualmente `03` se mancano i timestamp — quando si lancia lo step `05` senza clip `1080P` già presenti) con indicatore di stato animato, avanzamento step e console di output live;
  * scheda **Parametri Avanzati** (`03`, `04`, `05`, `06`, `11`) e scheda **Risorse Personalizzate** per installare logo (con backup in `EXTRA/BACKUP/`), font titolo/sottotitolo, colore della linea di separazione e musica (con anteprima audio tramite `ffplay` quando disponibile).

### 🎬 Moduli della pipeline
* 🔗 **`02_BAHS_merge-originals-ALL.py`**: copia direttamente un singolo `.mp4` da `IN/`, oppure esegue il remux o la concatenazione (`-c copy` con `+faststart`) in `OUT/{TIPO}_{FORMATO}_merged_orig.mp4`.
* ⏱️ **`03_BAHS_identify-timestamps-ALL.py`**: player interattivo OpenCV per segnare i timestamp durante gli *Highlights* (`[SPAZIO]` per registrare, `[P]` pausa, `[F/R]` ±5s, `[Q]` salva ed esci). Sincronizza `OUT/timestamps.txt` quando necessario, ancora l'avanzamento al tempo reale per mantenere fluida la riproduzione (default `1.0x`, selezionabili `2x` e `4x`) e riduce l'overhead di disegno e progresso.
* ✂️ **`04_BAHS_split-original-ALL.py`**: legge i timestamp validi dal file dedicato in `OUT/` o da `OUT/timestamps.txt`, filtra quelli oltre la durata del video e taglia in parallelo (`ThreadPoolExecutor`) le clip `1080P` usando `libx264` (`-crf 18`, `yuv420p`) e `aac` (`192k`) con margini `--before` e `--after` (default `3.0s` ciascuno) e scrittura atomica tramite file temporaneo in `TMP/`.
* 🏀 **`05_BAHS_convert-clips-REEL.py`**: converte le clip in formato verticale **REEL (`1080x1920`, 9:16)** usando **YOLO** (`ultralytics`, default `--model yolo26x.pt` in `EXTRA/MODEL/`, con download automatico e fallback `yolo11x.pt` salvo `--no-download`) per rilevare la palla (`classe 32`) e, in assenza di palla, usare il baricentro pesato per area delle persone (`classe 0`) come fallback. Colma i buchi fino a `--gap-frames` (default `60`) con interpolazione lineare, applica lo smoothing esponenziale `--alpha` (default `0.10`), calcola il crop `9:16` e renderizza le clip con `libx264` (`-crf 18`), `h264_nvenc` o `h264_amf` con scrittura atomica in `OUT/`.
* 🎞️ **`06_BAHS_merge-clips-ALL.py`**: normalizza le clip in parallelo a `30 fps`, `yuv420p` e audio stereo `48000 Hz` (generando una traccia silenziosa `anullsrc` se la clip sorgente è priva di audio, con fade-in/fade-out di `0.5s` agli estremi e flash bianco opzionale di `0.12s` a fine clip) e le unisce in `FINAL/` tramite `xfade` / `acrossfade` (`0.5s` standard o `0.18s` con flash) per le transizioni supportate (inclusi `cycle_mix` e `basket_flash`), oppure in concatenazione diretta `-c copy` con `--no-fade`. Il nome del file include lo slug dell'effetto (`build_effect_slug`).
* 🎶 **`07_BAHS_add-music-overlay-ALL.py`**: mixa la traccia musicale di sottofondo (`MUSIC_VOLUME = 0.6`, in loop con `-stream_loop -1` e `-shortest`) con l'audio originale (`ORIGINAL_AUDIO_VOLUME = 0.4`, o sola musica se il video sorgente non ha audio), applicando il **fade-out finale** (`MUSIC_FADE_OUT_SEC = 1.0s`, limitato al `45%` della durata su video molto brevi) e mantenendo il flusso video in copia (`-c:v copy`). Viene saltato automaticamente per tipologie in `NO_MUSIC_TYPES` (`GAMEDAY`, `FRIENDLY MATCH`).
* 🏷️ **`11_BAHS_add-text-logo-overlay-ALL.py`**: applica in un **singolo passaggio FFmpeg** la sovraimpressione animata di prima riga, linea di separazione (`#00FF66` di default, personalizzabile con `--line-color` e calcolata dinamicamente sulla larghezza del testo con `Pillow` quando disponibile) e seconda riga (`--duration`, default `15.0s`) con effetti configurabili per titolo (`--title-effect`, default `fade`) e sottotitolo (`--subtitle-effect`, default `fade_slide_left`), supportando font dedicati `font_title.*` e `font_sub_title.*` (con fallback su `font.ttf` o altri font in `EXTRA/`) insieme al logo (`logo.*` in `EXTRA/`), adattando layout, dimensioni e margini al formato `1080P` (`1920x1080`) o `REEL` (`1080x1920`).

---

## 🔄 Flussi di esecuzione della pipeline

| Modalità selezionata | Formato | Sequenza degli step eseguiti |
| :--- | :---: | :--- |
| 🏆 **HIGHLIGHTS** | `1080P` | `02` Merge → `03` Timestamps *(saltato se esistono già timestamp validi)* → `04` Split → `06` Merge Clips → `07` Music *(con fade-out finale)* → `11` Text + Logo |
| 📱 **HIGHLIGHTS** | `REEL` | `02` Merge → `03` Timestamps *(saltato se esistono già timestamp validi)* → `04` Split → **`05` Convert REEL (YOLO)** → `06` Merge Clips → `07` Music *(con fade-out finale)* → `11` Text + Logo |
| 🏟️ **GAMEDAY / FRIENDLY MATCH** | `1080P` | `02` Merge → `11` Text + Logo *(senza musica)* |
| ✨ **CUSTOM** | `1080P` | `02` Merge → `07` Music *(con fade-out finale)* → `11` Text + Logo |

---

## 🛠️ Guida all'utilizzo

### 1️⃣ Avvio tramite Interfaccia Grafica (`bahs_gui.py`)
1. Assicurati di aver installato le dipendenze (incluso `tkinter-icons[material]`).
2. Avvia la GUI da terminale:
   ```bash
   python bahs_gui.py
   ```
3. Imposta la cartella base, carica i video in `IN/`, inserisci eventuali brani in `MUSIC/` e risorse in `EXTRA/` (oppure gestiscili direttamente dalla scheda **Risorse Personalizzate**), regola i parametri nella scheda **Parametri Avanzati** se necessario e avvia la pipeline completa o un singolo step.

### 2️⃣ Esecuzione manuale dei singoli script da CLI
Ogni modulo può essere avviato anche singolarmente da riga di comando:

* 🔗 **Unione o preparazione originali**:
  ```bash
  python 02_BAHS_merge-originals-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P --auto
  ```
* ⏱️ **Identificazione timestamp**:
  ```bash
  python 03_BAHS_identify-timestamps-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P
  ```
* ✂️ **Taglio clip da timestamp**:
  ```bash
  python 04_BAHS_split-original-ALL.py --base-dir . --tipo HIGHLIGHTS --formato 1080P --before 3.0 --after 3.0 --auto
  ```
* 🏀 **Conversione clip in REEL con tracciamento YOLO**:
  ```bash
  python 05_BAHS_convert-clips-REEL.py --base-dir . --tipo HIGHLIGHTS --formato REEL --model yolo26x.pt --device auto --conf 0.40 --alpha 0.10 --gap-frames 60 --imgsz 1280
  ```
* 🎞️ **Unione clip con transizioni**:
  ```bash
  python 06_BAHS_merge-clips-ALL.py --base-dir . --tipo HIGHLIGHTS --formato REEL --transition fade --auto
  ```
  *(Puoi passare `--transition cycle_mix` o `--transition basket_flash`, aggiungere `--flash` su qualsiasi transizione oppure `--no-fade` per concatenare le clip normalizzate senza dissolvenze incrociate.)*
* 🎶 **Aggiunta musica con fade-out finale**:
  ```bash
  python 07_BAHS_add-music-overlay-ALL.py --base-dir . --tipo HIGHLIGHTS --formato REEL --auto
  ```
* 🏷️ **Sovraimpressione testo e logo in singolo passaggio**:
  ```bash
  python 11_BAHS_add-text-logo-overlay-ALL.py --base-dir . --tipo HIGHLIGHTS --sottotitolo "CAMPIONATO - TEAM vs TEAM" --formato REEL --duration 15.0 --line-color "#00FF66" --title-effect fade --subtitle-effect fade_slide_left --auto
  ```

---

## ⚙️ Requisiti di sistema

* 🐍 **Python 3.10+** con le librerie installate tramite `pip install -r requirements.txt` (`opencv-python`, `numpy`, `tqdm`, `ultralytics`, `torch`, `psutil`, `Pillow`, `ttkbootstrap`, `tkinter-icons[material]`).
* 🎥 **FFmpeg & FFprobe** installati e configurati nella variabile d'ambiente `PATH` (con eventuale supporto encoder hardware `h264_nvenc` / `h264_amf` e GPU CUDA per `ultralytics`).