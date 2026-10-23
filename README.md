# MyWhisper

An automated, interactive, multi-engine speech-to-text transcription tool optimized for Apple Silicon (macOS) and Windows. It streamlines transcribing audio and video files using multiple state-of-the-art OpenAI Whisper backends and custom features like speaker diarization (identification).

---

## 🚀 Key Features

*   **Interactive Engine Selection:**
    *   Choose between 5 specialized transcription modes.
    *   Includes a **timed auto-selection system** (defaults to Apple Silicon MLX Whisper on macOS or standard Whisper C++ on other systems if no input is received within 10 seconds).
*   **Multiple Backends Supported:**
    *   **NVIDIA Parakeet Ultra:** Moondream's post-trained Parakeet TDT 0.6B V3 (25 languages, CC-BY-4.0) on the Apple Neural Engine via `fluidaudiocli` (FluidAudio v0.17.7, CoreML). Falls back to Parakeet TDT 0.6B V3 on MLX (`parakeet-mlx`) when the CLI is missing.
    *   **MLX Whisper (`mlx-whisper`):** Optimized for maximum execution speed on Apple Silicon GPU (`whisper-large-v3-turbo`).
    *   **Whisper C++ (`pywhispercpp`):** High-speed multi-threaded CPU execution with `large-v3-turbo`.
    *   **Vanilla Python Whisper:** Standard OpenAI Whisper PyTorch implementation.
    *   **WhisperX:** Advanced pipeline with Voice Activity Detection (VAD), word-level alignment, and **Speaker Diarization** (speaker labeling).
*   **Broad Format Support & Audio Extraction:**
    *   Directly supports audio files (`.mp3`, `.m4a`, `.wav`, `.ogg`, `.opus`, `.qta` Apple Voice Memos, `.aac`, `.flac`).
    *   Automatically extracts audio tracks from video files (`.mp4`, `.mov`, `.avi`, `.webm`, `.mkv`) using `ffmpeg` before transcribing.
*   **Custom Save & Move Strategies:**
    *   **Standard Mode:** Output transcripts are saved in `files_done/` (preserving subfolder structure if applicable), and original files are moved to `files_to_remove/` to keep your workspace clean.
    *   **Adjacent Mode:** Save text files directly alongside the source media files without moving the originals, with automatic skipping if a transcription already exists.
*   **Smart Post-Processing & Vocabulary Correction:**
    *   Normalizes technical terms, frameworks, and acronyms (Jira, PyTest, B2B, RAG, IoT, AWS, QA, etc.).
    *   Corrects common speech-to-text acoustic artifacts and phonetic confusion on multilingual / Slavic speech.
*   **Rich CLI Visuals:**
    *   Terminal dashboard with real-time ETA progress bars, file previews, and processing metrics powered by `rich`.

---

## 📁 Project Directory Structure

```text
MyWhisper/
├── MyWhisper_to_process/   # Put your audio or video files here for transcription
├── files_done/             # Finished transcription (.txt) files will appear here
├── files_to_remove/        # Original processed files are moved here in Standard mode
├── bin/                    # Pre-compiled binaries (FluidAudio CoreML ANE CLI)
├── custom_vocab.txt        # Vocabulary terms for ASR bias and normalization
├── run_whisper.command     # One-click macOS script to set up venv & run the app
├── Whisper Transcriber.app # macOS desktop application wrapper
├── whisper_v19_corrected_timer_60_percent_rem_file.py  # Main Python transcription script
├── requirements.txt        # Python library dependencies
└── .env                    # Environment configuration (stores HF_TOKEN for WhisperX)
```

---

## ⚙️ Prerequisites

1.  **Python:** Python 3.9 or higher (Python 3.10 / 3.11 recommended).
2.  **FFmpeg:** Required for audio extraction and format conversion.
    *   *macOS:* Install via Homebrew:
        ```bash
        brew install ffmpeg
        ```
    *   *Windows:* Download from the official website and make sure it is added to system `PATH` (or placed in `C:\ffmpeg\bin`).

---

## 🛠️ Installation & Setup

### macOS (One-click launch)
Double-click `run_whisper.command` or run it from the terminal:
```bash
./run_whisper.command
```
This script will automatically:
1. Create a Python virtual environment (`myenv`) if it doesn't exist.
2. Upgrade pip and install all required dependencies from `requirements.txt`.
3. Start the main transcription interface.

*(Alternatively, launch `Whisper Transcriber.app` directly from Finder)*

### Manual Setup (macOS / Linux / Windows)
1. Set up a virtual environment:
   ```bash
   python3 -m venv myenv
   source myenv/bin/activate  # On Windows: myenv\Scripts\activate
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the application:
   ```bash
   python whisper_v19_corrected_timer_60_percent_rem_file.py
   ```

---

## 🎙️ WhisperX Diarization Setup (Optional)

To use WhisperX (Mode 3) for speaker identification:
1. Accept the user agreements for PyAnnote models on Hugging Face:
   *   [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
   *   [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0)
2. Create a Hugging Face User Access Token (Read permission).
3. Create a `.env` file in the root directory (or copy from `.env.example`) and add your token:
   ```env
   HF_TOKEN=hf_your_actual_token_here
   ```

---

## 📝 Usage & Interactive Menus

When launching the application, you will be prompted with interactive countdown menus:

### 1. Select Operation Mode
*   `[1]` **Standard:** Whisper CPP + Large-v3-Turbo (Fast CPU inference).
*   `[2]` **Test & Benchmark:** Runs transcription across all backends/models side-by-side with execution time comparison table.
*   `[3]` **WhisperX:** Diarization & Word-level Timestamps (Full diarization, Timestamps only, or Speakers only).
*   `[4]` **MLX-Whisper:** Whisper Large-v3-Turbo optimized for Apple Silicon GPU (Default on macOS).
*   `[5]` **NVIDIA Parakeet Ultra (Experimental):** Ultra-fast, 25 languages, CoreML Apple Neural Engine. Model folder: `$PARAKEET_ULTRA_DIR`, else `~/Library/Application Support/FluidAudio/Models/parakeet-ultra` (shared with Spokenly), else `parakeet-ultra-coreml` (FluidAudio downloads it on first use).

*   **WhisperX sub-menus:** after choosing Mode `[3]` you pick the output format (full / timestamps only / speakers only). For the two formats with speaker labels a further menu asks for the **number of speakers**: `[1]` **Two speakers** (default) or `[2]` **Unknown number** (auto-detect). Fixing the count to two prevents spurious extra speakers.

**Keyboard:** items are numbered `[1]`, `[2]`, ... Press a digit or use the **UP/DOWN arrows** to move the highlight and **Enter** to confirm. Pressing *any* key stops the 10-second auto-select timer.

### 2. Select Language Priority
*   `[1]` **Auto-detect (Auto)**
*   `[uk]` **Ukrainian**
*   `[ru]` **Russian**
*   `[en]` **English**

### 3. Select Output Strategy
*   `[1]` **Standard:** Saves transcripts to `files_done/` (preserving subfolder structure) and moves processed originals to `files_to_remove/`.
*   `[2]` **Adjacent:** Saves transcripts directly next to the original media files and keeps source files in place. Skips processing if transcript already exists.

---

## 🤖 Headless mode (for other programs)

```bash
myenv/bin/python whisper_v19_corrected_timer_60_percent_rem_file.py --headless --input voice.ogg --output voice.txt
```

*   No menus or windows; Parakeet Ultra with automatic language detection; audio or video input.
*   Exit code `0` means the transcript was written (it is empty for silent audio). Exit code `1` means it failed, with the reason on stderr.
*   Does not touch `MyWhisper_to_process/`, `files_done/` or `files_to_remove/`, and its temporary files are unique per process, so it can run alongside an interactive session.
*   Used by the Telegram bot in `~/Projects/audi_to_tg`.
