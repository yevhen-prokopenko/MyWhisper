# MyWhisper

An automated, interactive, multi-engine speech-to-text transcription tool optimized for Apple Silicon (macOS) and Windows. It streamlines transcribing audio and video files using multiple state-of-the-art OpenAI Whisper backends and custom features like speaker diarization (identification).

---

## 🚀 Key Features

*   **Interactive Engine Selection:**
    *   Choose between 4 specialized transcription modes.
    *   Includes a **timed auto-selection system** (defaults to Apple Silicon MLX if on macOS, or standard Whisper C++ otherwise if no input is received within 10 seconds).
*   **Multiple Backends Supported:**
    *   **Whisper C++ (`pywhispercpp`):** Extremely fast CPU execution. Uses the `large-v3-turbo` model by default.
    *   **Vanilla Python Whisper:** Standard Hugging Face pipeline implementation.
    *   **MLX Whisper (`mlx-whisper`):** Optimized for maximum execution speed on Apple Silicon (M-series Macs).
    *   **WhisperX:** Advanced pipeline with Voice Activity Detection (VAD), word-level alignment, and **Speaker Diarization** (speaker labeling).
*   **Broad Format Support & Audio Extraction:**
    *   Directly supports audio files (`.mp3`, `.m4a`, `.wav`, `.ogg`, `.opus`, `.qta` Apple Voice Memos, `.aac`, `.flac`).
    *   Automatically extracts audio tracks from video files (`.mp4`, `.mov`, `.avi`, `.webm`, `.mkv`) using `ffmpeg` before transcribing.
*   **Custom Save & Move Strategies:**
    *   **Standard Mode:** Output transcripts are saved in `files_done/` (preserving subfolder structure if applicable), and original files are moved to `files_to_remove/` to keep your workspace clean.
    *   **Adjacent Mode:** Save text files directly alongside the source media files without moving the originals.
*   **Language Auto-Detection & Selection:**
    *   Prompts for or auto-detects English, Ukrainian, Russian, and others.
*   **Rich CLI Visuals:**
    *   Includes a beautiful terminal dashboard with real-time ETA progress bars, file previews, and processing metrics powered by `rich`.

---

## 📁 Project Directory Structure

```text
MyWhisper/
├── MyWhisper_to_process/   # Put your audio or video files here for transcription
├── files_done/             # Finished transcription (.txt) files will appear here
├── files_to_remove/        # Original processed files are moved here to clean workspace
├── run_whisper.command     # One-click macOS script to set up venv & run the app
├── whisper_v19_corrected_timer_60_percent_rem_file.py  # Main Python transcription script
├── requirements.txt        # Python library dependencies
└── .env                    # Environment file (used to store HF_TOKEN for WhisperX)
```

---

## ⚙️ Prerequisites

1.  **Python:** Python 3.9 or higher.
2.  **FFmpeg:** Required for audio processing and video extraction.
    *   *macOS:* Install via Homebrew: `brew install ffmpeg`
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

### Manual Setup (All Platforms)
1. Set up a virtual environment:
   ```bash
   python -m venv myenv
   source myenv/bin/activate  # On Windows use: myenv\Scripts\activate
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
2. Create a Hugging Face User Access Token (Read).
3. Create a `.env` file in the root directory and add your token:
   ```env
   HF_TOKEN=your_token_here
   ```

---

## 📝 Usage Modes

1.  **Standard Mode (Whisper C++):** Quick and lightweight transcription using `large-v3-turbo` model.
2.  **Test-comparison Mode:** Runs transcription over 7 different engine/model variations and outputs a side-by-side time/speed comparison report.
3.  **WhisperX Mode:** Adds word-level timestamps and speaker roles (e.g. `[SPEAKER_00]: hello`).
4.  **MLX-Whisper Mode:** Apple Silicon optimized speed transcribing.
