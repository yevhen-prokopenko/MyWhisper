import json
import os
os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"
import subprocess
import warnings
import sys
import select

# Headless mode (--headless): called by other programs (Telegram bot). No menus, no rich output,
# Parakeet Ultra only, heavy Whisper libraries are not imported.
HEADLESS = "--headless" in sys.argv

try:
    import questionary
except ImportError:
    questionary = None

try:
    if HEADLESS:
        raise ImportError
    from rich.console import Console
    from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn, TimeElapsedColumn, TimeRemainingColumn
    from rich.panel import Panel
    from rich.live import Live
    from rich.spinner import Spinner
    console = Console()
except ImportError:
    console = None

# Suppress warnings
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", message="FP16 is not supported on CPU; using FP32 instead")

# FFmpeg setup
import platform
if platform.system() == "Windows":
    ffmpeg_path = r"C:\ffmpeg\bin"
    os.environ["PATH"] += os.pathsep + ffmpeg_path

if HEADLESS:
    whisper = CppModel = mlx_whisper = parakeet_mlx = None
else:
    import whisper
    try:
        from pywhispercpp.model import Model as CppModel
    except ImportError:
        print("Error: pywhispercpp is not installed.")
        CppModel = None

    try:
        import mlx_whisper
    except ImportError:
        mlx_whisper = None

    try:
        import parakeet_mlx
    except ImportError:
        parakeet_mlx = None

import ffmpeg
from pydub import AudioSegment
import glob
import time

from tqdm import tqdm
from datetime import datetime, timedelta
import argparse
import threading
import shutil

try:
    subprocess.run(["ffmpeg", "-version"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
except FileNotFoundError:
    print("FFmpeg not found! Please ensure FFmpeg is installed and added to PATH.")

def print_step(message, style="bold blue"):
    if console:
        if not message.endswith('.'): message += '.'
        console.print(f"[{style}]▶ {message}[/ {style}]")
    else:
        if not message.endswith('.'): message += '.'
        print(message)

def is_apple_silicon():
    import platform
    return platform.system() == "Darwin" and platform.machine() == "arm64"

def get_timed_choice(title, options, default_index, timeout=10):
    """Menu with auto-select timer.

    Items are labelled [1], [2], ... Keys: digit = highlight item, UP/DOWN = move,
    Enter = confirm. ANY key (even a useless one) stops the auto-select timer.
    """
    import re
    import time
    import select
    import termios
    import tty

    selected_index = default_index
    start_time = time.time()
    user_interacted = False
    last_state = None

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)

    try:
        # Character-at-a-time mode for the duration of the menu
        tty.setcbreak(fd)
        termios.tcflush(fd, termios.TCIFLUSH)  # drop keys typed before the menu appeared

        while True:
            elapsed = time.time() - start_time
            remaining = int(max(0, timeout - elapsed))

            # Redraw screen only when state changes
            state = (selected_index, remaining, user_interacted)
            if state != last_state:
                os.system('clear')
                print(f"\n[?] {title}")
                print("-" * 45)
                for i, (label, value) in enumerate(options):
                    prefix = " > " if i == selected_index else "   "
                    suffix = " (AUTO)" if i == default_index and not user_interacted else ""
                    print(f"{prefix}[{i + 1}] {label}{suffix}")
                print("-" * 45)

                if not user_interacted:
                    print(f"Auto-select in: {remaining}s")
                    print("UP/DOWN arrows or NUMBERS - select, Enter - confirm")
                else:
                    print("MANUAL MODE (timer stopped)")
                    print("UP/DOWN arrows or NUMBERS - select, Enter - confirm")
                last_state = state

            if not user_interacted and elapsed >= timeout:
                return options[default_index][1]

            # Non-blocking input polling on the raw fd. We must read with os.read():
            # sys.stdin.read(1) buffers the rest of an escape sequence ("ESC [ A")
            # inside Python, so select() on the fd never sees it and arrow keys are lost.
            rlist, _, _ = select.select([fd], [], [], 0.1)
            if not rlist:
                continue
            data = os.read(fd, 64).decode("utf-8", errors="ignore")
            if not data:
                continue
            user_interacted = True  # any key stops the timer

            for key in re.findall(r"\x1b[\[O][0-9;]*[A-Za-z~]|\x1b|.", data, re.S):
                if key in ("\r", "\n"):
                    return options[selected_index][1]
                elif key in ("\x1b[A", "\x1bOA"):  # Up
                    selected_index = (selected_index - 1) % len(options)
                elif key in ("\x1b[B", "\x1bOB"):  # Down
                    selected_index = (selected_index + 1) % len(options)
                elif key.isdigit():
                    val = int(key) - 1
                    if 0 <= val < len(options):
                        selected_index = val

    finally:
        # Always restore normal terminal settings
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        print("\n")


def print_preview(text, limit=1000):
    if not text: return
    preview = text[:limit]
    if len(text) > limit:
        preview += "\n..."
    if console:
        console.print(Panel(preview, title="[bold yellow]Preview (First 1000 chars)[/]", border_style="green", padding=(1, 2)))
    else:
        print("\n" + "="*20 + " PREVIEW " + "="*20)
        print(preview)
        print("="*54 + "\n")

def get_unique_path(path):
    """Returns the same path without modification (file overwrite enabled)."""
    return path

def move_to_remove_folder(audio_file, rel_path=None):
    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        remove_folder = os.path.join(script_dir, "files_to_remove")
        
        if rel_path:
            # Preserve folder hierarchy
            destination = os.path.join(remove_folder, rel_path)
            dest_dir = os.path.dirname(destination)
            if not os.path.exists(dest_dir):
                os.makedirs(dest_dir)
        else:
            if not os.path.exists(remove_folder):
                os.makedirs(remove_folder)
            filename = os.path.basename(audio_file)
            destination = os.path.join(remove_folder, filename)
        
        destination = get_unique_path(destination)
        
        shutil.move(audio_file, destination)
        print_step(f"File {os.path.basename(audio_file)} moved to 'files_to_remove'", style="dim")
        return True
    except Exception as e:
        print_step(f"Error moving file {audio_file}: {e}")
        return False

def estimate_transcription_time(audio_length, model_name, engine='py'):
    # Speed factors (Audio Duration / Processing Time)
    # Calibrated based on empirical benchmarks (Apple Silicon Metal / CPU)
    
    speed_factor = 0.4 # Baseline fallback for heavy models
    
    if engine == 'parakeet':
        base_dir = os.path.dirname(os.path.abspath(__file__))
        if os.path.exists(os.path.join(base_dir, "bin", "fluidaudiocli")):
            speed_factor = 100.0 # FluidAudio on Apple Neural Engine (ANE) ~100x real-time
        else:
            speed_factor = 15.0 # Parakeet TDT on Apple Silicon MLX ~15x real-time
    elif 'large-v3-turbo' in model_name:
        if engine == 'cpp':
            # Benchmark average: ~5.9x real-time
            speed_factor = 5.9
        elif engine == 'mlx':
            speed_factor = 7.0
        else:
            # Python large-v3-turbo
            speed_factor = 4.0
    elif 'large' in model_name:
        speed_factor = 0.6 
        if engine == 'cpp':
            speed_factor *= 1.5
        elif engine == 'mlx':
            speed_factor *= 2.0 # MLX is fastest for Whisper on Apple Silicon

    estimated_seconds = audio_length / speed_factor
    return estimated_seconds

def get_audio_duration_seconds(audio_file):
    try:
        # Fast probe with ffmpeg to avoid full decode
        probe = ffmpeg.probe(audio_file)
        return float(probe['format']['duration'])
    except:
        # Fallback to loading via pydub
        try:
            audio = AudioSegment.from_file(audio_file)
            return len(audio) / 1000.0
        except:
            return 0

def format_seconds(seconds):
    """Converts seconds into HH:MM:SS format."""
    return str(timedelta(seconds=int(seconds)))


def convert_audio_if_needed(audio_file):
    file_format = audio_file.split('.')[-1].lower()
    
    # We only convert if it's a video file or container format
    if file_format in ['mp4', 'avi', 'mov', 'webm', 'mkv']:
        print_step(f"Extracting audio track from video ({file_format})")
        audio_output = f"/tmp/temp_audio_{os.getpid()}_{int(time.time())}.wav"
        try:
            ffmpeg.input(audio_file).output(audio_output, acodec='pcm_s16le', ac=1, ar='16000').run(quiet=True, overwrite_output=True)
            return audio_output, True # True means it's a temporary file
        except Exception as e:
            print_step(f"Error converting video: {e}")
            return None, False
    
    return audio_file, False

# --- Core Transcription Logic ---

def transcribe_with_cpp(model_instance, audio_path, language):
    print_step("Starting transcription (C++)...")
    segments = model_instance.transcribe(audio_path, language=language if language else 'auto')
    full_text = ""
    for seg in segments:
        full_text += seg.text
    return full_text.strip()

def transcribe_with_python(model_instance, audio_path, language):
    print_step("Starting transcription (Python)...")
    if language:
        result = model_instance.transcribe(audio_path, language=language)
    else:
        result = model_instance.transcribe(audio_path)
    return result['text'].strip()

def transcribe_with_mlx(audio_path, language):
    print_step("Starting transcription (MLX)...")
    if mlx_whisper:
        result = mlx_whisper.transcribe(
            audio_path, 
            path_or_hf_repo="mlx-community/whisper-large-v3-turbo", 
            language=language if language else None
        )
        return result['text'].strip()
    return "Error: MLX not installed"

def post_process_transcript(text):
    if not text:
        return text
    import re

    # 1. Clean English hallucinations on Slavic/accented words
    hallucination_fixes = [
        (r'(?i)No,?\s*I\s*guess\s*Абто,?\s*якщо\s*тобі\s*так\s*зручні\s*I\s*wish\s*the\s*dance,?\s*but\s*Команда\s*будет\s*тільки\s*рада,?\s*але\s*it\'?s\s*remote\s*ваканси[ия]',
         'Ремоут. Ну, звісно, якщо тобі так зручніше в Гданську, команда буде тільки рада, але це повністю ремоут вакансія'),
        (r'(?i)\bI\s*wish\s*the\s*dance\b', 'в Гданську'),
    ]
    for pattern, repl in hallucination_fixes:
        text = re.sub(pattern, repl, text)

    # 2. IT terms, frameworks, and acronyms normalization
    terms_fixes = [
        # Jira
        (r'(?i)\bjura\s*cloud\b', 'Jira Cloud'),
        (r'(?i)\bjira\s*cloud\b', 'Jira Cloud'),
        (r'(?i)\bв\s*джиру\b', 'в Jira'),
        (r'(?i)\bджир[аеуы]\b', 'Jira'),
        # Autodoc (various phonetic variants the model generates)
        (r'(?i)\bиз\s*автодо[лк][а-я]*\b', 'из автодока'),
        (r'(?i)\bиз\s*автотока\b', 'из автодока'),
        (r'(?i)\bавтодо[лк][а-я]*\b', 'Autodoc'),
        (r'(?i)\bавтоток[аеуы]?\b', 'Autodoc'),
        # B2 / B2B language level
        (r'(?i)\bде\s*ти\s*бедва[а-я]*\b', 'где-то B2'),
        (r'(?i)\bбедва\b', 'B2'),
        (r'(?i)\bб\s*два\b', 'B2'),
        (r'(?i)\bби\s*ту\s*би\b', 'B2B'),
        (r'(?i)\bb\s*два\s*b\b', 'B2B'),
        # RAG (retrieval-augmented generation)
        (r'(?i)\bраг-систем[а-я]*\b', 'RAG-систему'),
        (r'(?i)\bрак-систем[а-я]*\b', 'RAG-систему'),
        (r'(?i)\bрак\s*систем[а-я]*\b', 'RAG-систему'),
        # Testing frameworks
        (r'(?i)\bpaytest\b', 'PyTest'),
        (r'(?i)\bпайтест\b', 'PyTest'),
        # Agencies & brands
        (r'(?i)\bewt\b', 'EverT'),
        (r'(?i)\bEWT\b', 'EverT'),
        # IoT
        (r'(?i)\bайоті\b', 'IoT'),
        (r'(?i)\bайоти\b', 'IoT'),
        # Polish employment contract
        (r'(?i)\bумова\s*прац\b', 'Umowa o pracę (UoP)'),
        # CV
        (r'(?i)\bсвишку\b', 'CV-шку'),
        (r'(?i)\bсівішку\b', 'CV-шку'),
        (r'(?i)\bсівішці\b', 'CV'),
        # Management / seniority roles
        (r'(?i)\bтим\s*лид\b', 'тимлид'),
        (r'(?i)\bлит\s*менеджер\b', 'лид-менеджер'),
        # YouTube & GitHub
        (r'(?i)\bна\s*Ютуб\b', 'на YouTube'),
        (r'(?i)\bна\s*Гитхаб\b', 'на GitHub'),
        (r'(?i)\bна\s*Гітхаб\b', 'на GitHub'),
        # Gdansk variants
        (r'(?i)\bв\s*данськ[еій]*\b', 'у Гданську'),
        (r'(?i)\bв\s*данск[еу]\b', 'у Гданську'),
        (r'(?i)\bв\s*гританську\b', 'у Гданську'),
        (r'(?i)\bв\s*британську\b', 'у Гданську'),
        (r'(?i)\bв\s*данській\b', 'у Гданську'),
        # Remote (normalize capitalization)
        (r'(?i)\bremote\b', 'Remote'),
        # QA terminology
        (r'(?i)\bкює\s*тінк[а-я]*\b', 'QA-інженер'),
        (r'(?i)\bкює-тінк[а-я]*\b', 'QA-інженер'),
        (r'\bкює\b', 'QA'),
    ]
    for pattern, repl in terms_fixes:
        text = re.sub(pattern, repl, text)

    return text

def parakeet_ultra_model_dir():
    """Local Parakeet Ultra CoreML folder: $PARAKEET_ULTRA_DIR, Spokenly's copy, or FluidAudio's own cache.
    None means fluidaudiocli downloads it itself on first use."""
    models = os.path.expanduser("~/Library/Application Support/FluidAudio/Models")
    for d in (os.environ.get("PARAKEET_ULTRA_DIR"), os.path.join(models, "parakeet-ultra"),
              os.path.join(models, "parakeet-ultra-coreml")):
        if d and os.path.isdir(os.path.join(d, "Encoder.mlmodelc")):
            return d
    return None

def transcribe_with_parakeet(model_instance, audio_path, word_timestamps=False):
    """Plain text, or with word_timestamps=True a dict {text, words: [{word, start, end, confidence}], duration}."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    fluidaudio_bin = os.path.join(base_dir, "bin", "fluidaudiocli")

    if os.path.exists(fluidaudio_bin):
        print_step("Starting ultra-fast transcription (Parakeet Ultra, FluidAudio CoreML / Apple Neural Engine)...")
        temp_wav = f"/tmp/fluid_in_{os.getpid()}_{int(time.time()*1000)}.wav"
        temp_json = f"/tmp/fluid_out_{os.getpid()}_{int(time.time()*1000)}.json"
        try:
            subprocess.run([
                "ffmpeg", "-i", audio_path,
                "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                temp_wav, "-y"
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # Use standard batch mode for clean text without chunk looping/stuttering.
            # We rely on post_process_transcript regexes instead of --custom-vocab to avoid keyword bleeding.
            cmd = [fluidaudio_bin, "transcribe", temp_wav, "--output-json", temp_json, "--dual-decode-arbitration",
                   "--model-version", "ultra"]
            model_dir = parakeet_ultra_model_dir()
            if model_dir:
                cmd += ["--local-model-dir", model_dir]
            if word_timestamps:
                cmd += ["--word-timestamps"]
            if HEADLESS:
                # Relay fluidaudiocli progress as "PROGRESS <0..1>" lines on stdout for the calling program.
                # The transcript comes from the JSON, so stdout is not piped (a full pipe would block the CLI).
                proc = subprocess.Popen(cmd + ["--progress"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        text=True)
                err_tail = []
                for line in proc.stderr:
                    if line.startswith("PROGRESS "):
                        print(line.strip(), flush=True)
                    else:
                        err_tail = (err_tail + [line])[-20:]
                proc.wait()
                proc.stdout, proc.stderr = "", "".join(err_tail)
            else:
                proc = subprocess.run(cmd, capture_output=True, text=True)
            
            if os.path.exists(temp_json):
                with open(temp_json, "r", encoding="utf-8") as jf:
                    data = json.load(jf)
                    text = data.get("text", "").strip()
                    if word_timestamps:
                        words = [{"word": w["word"], "start": round(w["startTime"], 3), "end": round(w["endTime"], 3),
                                  "confidence": round(w.get("confidence", 1.0), 3)}
                                 for w in data.get("wordTimings", [])]
                        return {"text": post_process_transcript(text) if text else "", "words": words,
                                "duration": data.get("durationSeconds")}
                    if text:
                        return post_process_transcript(text)
            if proc.returncode != 0:
                raise RuntimeError(f"fluidaudiocli exit {proc.returncode}: {(proc.stderr or '').strip()[-300:]}")
            if proc.stdout and proc.stdout.strip():
                return post_process_transcript(proc.stdout.strip())
            if HEADLESS:
                return ""  # silent audio
        except Exception as e:
            if HEADLESS:
                raise
            print_step(f"CoreML ANE Warning: {e}. Falling back to MLX...")
        finally:
            if os.path.exists(temp_wav):
                try: os.remove(temp_wav)
                except: pass
            if os.path.exists(temp_json):
                try: os.remove(temp_json)
                except: pass

    if HEADLESS:
        raise RuntimeError(f"fluidaudiocli not found: {fluidaudio_bin}")
    print_step("Starting transcription (Parakeet TDT MLX)...")
    if model_instance:
        result = model_instance.transcribe(audio_path, chunk_duration=120.0)
        return post_process_transcript(result.text.strip())
    return "Error: Parakeet model not loaded"

def run_transcription_pass(audio_file, model_config, language, strict_mode, rel_path=None, output_strategy="1"):
    # model_config: {'engine': 'cpp'|'py'|'mlx'|'parakeet', 'model': obj, 'name': str, 'suffix': str}
    engine = model_config['engine']
    model_obj = model_config['model']
    model_name = model_config['name']
    suffix = model_config.get('suffix', '')

    print_step(f"--- [Processing: {model_config['desc']}] ---")

    # Audio prep
    active_audio_path, is_temp = convert_audio_if_needed(audio_file)
    if not active_audio_path:
        return False, 0

    try:
        duration = get_audio_duration_seconds(active_audio_path)
        est = estimate_transcription_time(duration, model_name, engine)
        finish_time = datetime.now() + timedelta(seconds=est)
        print_step(f"Audio: {duration/60:.2f} min. Estimate: {est/60:.2f} min (ETA {finish_time.strftime('%H:%M:%S')})")

        start_time = time.time()

        if console:
            from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn, TimeRemainingColumn
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(bar_width=40),
                TaskProgressColumn(),
                TimeRemainingColumn(),
                console=console,
                transient=True
            ) as progress:
                task = progress.add_task(f"[cyan]Transcribing ({model_name})", total=int(est))
                
                text_result = ""
                stop_timer = threading.Event()
                
                def run():
                    nonlocal text_result
                    try:
                        if engine == 'cpp':
                            text_result = transcribe_with_cpp(model_obj, active_audio_path, language)
                        elif engine == 'mlx':
                            text_result = transcribe_with_mlx(active_audio_path, language)
                        elif engine == 'parakeet':
                            text_result = transcribe_with_parakeet(model_obj, active_audio_path)
                        else:
                            text_result = transcribe_with_python(model_obj, active_audio_path, language)
                    finally:
                        stop_timer.set()
                
                t = threading.Thread(target=run)
                t.start()
                
                while not stop_timer.is_set():
                    elapsed = time.time() - start_time
                    progress.update(task, completed=min(elapsed, est-1))
                    time.sleep(0.5)
                progress.update(task, completed=est)
                t.join()
        else:
            # Fallback console timer
            stop_timer = threading.Event()
            def timer_func():
                p_len = 30
                while not stop_timer.is_set():
                    elapsed = time.time() - start_time
                    prog = min(elapsed / est, 0.99) if est > 0 else 0
                    filled = int(p_len * prog)
                    bar = '█' * filled + '-' * (p_len - filled)
                    print(f"\rProgress: {int(elapsed)} sec [{bar}]", end="", flush=True)
                    time.sleep(1)
            t = threading.Thread(target=timer_func)
            t.start()
            if engine == 'cpp':
                text_result = transcribe_with_cpp(model_obj, active_audio_path, language)
            elif engine == 'mlx':
                text_result = transcribe_with_mlx(active_audio_path, language)
            elif engine == 'parakeet':
                text_result = transcribe_with_parakeet(model_obj, active_audio_path)
            else:
                text_result = transcribe_with_python(model_obj, active_audio_path, language)
            stop_timer.set()
            t.join()
            print()

        actual_dur = (time.time() - start_time) / 60
        print_step(f"Completed in {actual_dur:.2f} min", style="bold green")

        # Save
        if not text_result:
            print_step("Empty transcription result!")
            return False, 0

        if output_strategy == "2":
            # Save adjacent to source file
            output_dir = os.path.dirname(os.path.abspath(audio_file))
        else:
            # Save into files_done
            output_dir = os.path.abspath("files_done")
            if rel_path:
                rel_dir = os.path.dirname(rel_path)
                output_dir = os.path.join(output_dir, rel_dir)
            
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
            
        base_name = os.path.basename(os.path.splitext(audio_file)[0])
        final_file_name = f"{base_name}{suffix}_transcription.txt"
        out_path = os.path.join(output_dir, final_file_name)
        out_path = get_unique_path(out_path) 

        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text_result)
        
        print_preview(text_result)
        print_step(f"Saved: {os.path.basename(out_path)}", style="bold green")
        return True, time.time() - start_time

    except Exception as e:
        print_step(f"Error in transcription pass: {e}")
        return False, 0
    finally:
        if is_temp and active_audio_path and os.path.exists(active_audio_path):
            try: os.remove(active_audio_path)
            except: pass

# --- WhisperX Logic ---

def split_segments_by_speaker(segments):
    """Split every segment at word-level speaker changes.

    WhisperX labels a whole segment by majority overlap, so a segment that contains both
    voices would be given to one of them. Words carry their own speaker, so we cut there.
    A single stray word between two chunks of the same speaker is absorbed by that speaker.
    """
    out = []
    for seg in segments:
        words = seg.get("words") or []
        if not words:
            out.append(seg)
            continue

        last = seg.get("speaker")
        labelled = []
        for w in words:
            sp = w.get("speaker") or last
            if sp:
                last = sp
            labelled.append((w, sp))

        groups = []  # [speaker, [words]]
        for w, sp in labelled:
            if groups and groups[-1][0] == sp:
                groups[-1][1].append(w)
            else:
                groups.append([sp, [w]])

        # absorb one-word flickers: A B A  ->  A A A
        i = 1
        while i < len(groups) - 1:
            if len(groups[i][1]) == 1 and groups[i - 1][0] == groups[i + 1][0]:
                groups[i - 1][1].extend(groups[i][1])
                groups[i - 1][1].extend(groups[i + 1][1])
                del groups[i:i + 2]
            else:
                i += 1

        for sp, ws in groups:
            timed = [w for w in ws if "start" in w and "end" in w]
            piece = {k: v for k, v in seg.items() if k not in ("words", "speaker", "text", "start", "end")}
            piece["start"] = timed[0]["start"] if timed else seg.get("start", 0)
            piece["end"] = timed[-1]["end"] if timed else seg.get("end", 0)
            piece["text"] = " ".join(w["word"].strip() for w in ws)
            piece["words"] = ws
            if sp:
                piece["speaker"] = sp
            out.append(piece)
    return out


def run_whisperx_pipeline(audio_file, hf_token=None, language=None, wx_mode='1', num_speakers=None):
    start_time_wx = time.time()
    print_step(f"Starting WhisperX for {os.path.basename(audio_file)}...")
    try:
        import whisperx
        from whisperx.diarize import DiarizationPipeline
        import gc
        import torch
        
        # --- Compatibility fix for PyTorch 2.6+ ---
        try:
            from omegaconf import OmegaConf, DictConfig, ListConfig
            torch.serialization.add_safe_globals([DictConfig, ListConfig])
        except Exception:
            pass

        try:
            import torch.torch_version
            torch.serialization.add_safe_globals([torch.torch_version.TorchVersion])
        except Exception:
            pass

        if hasattr(torch, 'load'):
            _orig_load = torch.load
            def _unsafe_load(*args, **kwargs):
                kwargs['weights_only'] = False 
                return _orig_load(*args, **kwargs)
            torch.load = _unsafe_load
        # ------------------------------------------

    except ImportError:
        print("\nERROR: whisperx library not found.")
        return None

    # Memory cleanup helper
    def clean_memory():
        gc.collect()
        if torch.backends.mps.is_available():
            try:
                torch.mps.empty_cache()
            except Exception:
                pass
        elif torch.cuda.is_available():
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass

    # Select optimal device and compute configuration
    if is_apple_silicon():
        asr_device = "cpu"
        compute_type = "int8"
        align_device = "cpu"
        diarize_device = "mps" if torch.backends.mps.is_available() else "cpu"
    elif torch.cuda.is_available():
        asr_device = "cuda"
        compute_type = "float16"
        align_device = "cuda"
        diarize_device = "cuda"
    else:
        asr_device = "cpu"
        compute_type = "int8"
        align_device = "cpu"
        diarize_device = "cpu"

    model_name = "large-v3-turbo"
    torch.set_num_threads(4)

    print_step(f"Parameters: ASR={model_name} ({compute_type}), Align={align_device}, Diarize={diarize_device}")
    
    # Helper to run with a timer/spinner bar
    def run_with_timer_wx(desc, func, *args, **kwargs):
        if console:
            with Progress(
                SpinnerColumn(spinner_name="dots"),
                TextColumn(f"[yellow]└─ {desc}...[/]"),
                BarColumn(bar_width=20),
                TimeElapsedColumn(),
                console=console,
                transient=True
            ) as progress:
                task = progress.add_task("", total=None) # indeterminate
                return func(*args, **kwargs)
        else:
            stop_timer = threading.Event()
            start_t = time.time()
            def timer_func():
                while not stop_timer.is_set():
                    elapsed = time.time() - start_t
                    sys.stdout.write(f"\r  └─ {desc}: {int(elapsed)}s... ")
                    sys.stdout.flush()
                    time.sleep(0.5)
            t = threading.Thread(target=timer_func)
            t.start()
            try: return func(*args, **kwargs)
            finally:
                stop_timer.set()
                t.join()
                sys.stdout.write("\r" + " " * 80 + "\r")

    try:
        # 1. Transcribe & VAD
        print_step(f"1/3 Transcription (with VAD) using {model_name} ({compute_type})...")
        model = run_with_timer_wx("Loading ASR model", lambda: whisperx.load_model(model_name, asr_device, compute_type=compute_type, language=language, threads=4))
        audio = whisperx.load_audio(audio_file)
        
        if console:
            with Progress(
                SpinnerColumn(),
                TextColumn("[bold cyan]{task.description}"),
                BarColumn(bar_width=25),
                TaskProgressColumn(),
                TimeRemainingColumn(),
                TimeElapsedColumn(),
                console=console,
                transient=False
            ) as progress:
                t_asr = progress.add_task("1/3 Transcription (ASR)", total=100)
                
                orig_merge = getattr(model.vad_model, "merge_chunks", None)
                if orig_merge:
                    def wrapped_merge(*args, **kwargs):
                        chunks = orig_merge(*args, **kwargs)
                        progress.update(t_asr, total=max(1, len(chunks)), completed=0)
                        return chunks
                    model.vad_model.merge_chunks = wrapped_merge

                orig_call = model.__call__
                def wrapped_call(inputs, *args, **kwargs):
                    gen = orig_call(inputs, *args, **kwargs)
                    for item in gen:
                        progress.advance(t_asr, 1)
                        yield item
                model.__call__ = wrapped_call

                result = model.transcribe(audio, batch_size=2)
                model.__call__ = orig_call
        else:
            result = run_with_timer_wx("VAD processing & transcription", lambda: model.transcribe(audio, batch_size=2, print_progress=True))

        del model
        clean_memory()

        # 2. Alignment
        print_step(f"2/3 Timestamp alignment (Device={align_device})...")
        model_a, metadata = run_with_timer_wx("Loading alignment model", lambda: whisperx.load_align_model(language_code=result["language"], device=align_device))
        
        segments_to_align = result.get("segments", [])
        if console and segments_to_align:
            with Progress(
                SpinnerColumn(),
                TextColumn("[bold green]{task.description}"),
                BarColumn(bar_width=25),
                TaskProgressColumn(),
                TimeRemainingColumn(),
                TimeElapsedColumn(),
                console=console,
                transient=False
            ) as progress:
                t_align = progress.add_task("2/3 Timestamp alignment", total=len(segments_to_align))
                orig_forward = model_a.forward
                def wrapped_forward(*args, **kwargs):
                    progress.advance(t_align, 1)
                    return orig_forward(*args, **kwargs)
                model_a.forward = wrapped_forward
                result = whisperx.align(segments_to_align, model_a, metadata, audio, align_device, return_char_alignments=False)
                model_a.forward = orig_forward
        else:
            result = run_with_timer_wx("Aligning timestamps", lambda: whisperx.align(result["segments"], model_a, metadata, audio, align_device, return_char_alignments=False))

        del model_a
        del metadata
        clean_memory()

        # 3. Diarization (Speakers)
        should_diarize = (wx_mode in ['1', '3']) and hf_token
        if should_diarize:
            spk_info = f"{num_speakers} speakers" if num_speakers else "auto speakers"
            print_step(f"3/3 Speaker Diarization (Device={diarize_device}, {spk_info})...")
            try:
                diarize_model = run_with_timer_wx("Loading Diarize model", lambda: DiarizationPipeline(use_auth_token=hf_token, device=diarize_device))
                try:
                    from pyannote.audio.pipelines.utils.hook import ProgressHook
                    orig_pipe_call = diarize_model.model.__call__
                    with ProgressHook() as hook:
                        def hooked_pipe_call(*args, **kwargs):
                            kwargs["hook"] = hook
                            return orig_pipe_call(*args, **kwargs)
                        diarize_model.model.__call__ = hooked_pipe_call
                        diarize_segments = diarize_model(audio, num_speakers=num_speakers)
                    diarize_model.model.__call__ = orig_pipe_call
                except Exception:
                    diarize_segments = run_with_timer_wx("Diarizing", lambda: diarize_model(audio, num_speakers=num_speakers))

                # fill_nearest: no UNKNOWN labels for segments that miss every diarization chunk
                try:
                    result = whisperx.assign_word_speakers(diarize_segments, result, fill_nearest=True)
                except TypeError:  # older whisperx without fill_nearest
                    result = whisperx.assign_word_speakers(diarize_segments, result)
                result["segments"] = split_segments_by_speaker(result["segments"])
                del diarize_model
                del diarize_segments
                clean_memory()
            except Exception as e_dia:
                print(f"  Diarization error on {diarize_device}: {e_dia}")
                clean_memory()
                print("  Note: Proceeding with timestamps only to ensure transcription is saved.")
        elif wx_mode in ['1', '3'] and not hf_token:
            print_step("Skipping diarization (no HF token found).")

        # Format output
        print_step("Formatting transcript...")
        output_lines = []
        for segment in result["segments"]:
            start = segment.get("start", 0)
            end = segment.get("end", 0)
            start_str = str(timedelta(seconds=int(start)))
            end_str = str(timedelta(seconds=int(end)))
            
            speaker = segment.get("speaker", "UNKNOWN")
            text = segment["text"].strip()
            
            if wx_mode == '1': # Time + Speaker
                line = f"[{start_str} -> {end_str}] [{speaker}]: {text}"
            elif wx_mode == '2': # Only Time
                line = f"[{start_str} -> {end_str}]: {text}"
            elif wx_mode == '3': # Only Speaker
                line = f"[{speaker}]: {text}"
            else:
                line = f"[{start_str} -> {end_str}] [{speaker}]: {text}"
                
            output_lines.append(line)
        
        total_time = time.time() - start_time_wx
        duration = get_audio_duration_seconds(audio_file)
        print_step(f"WhisperX completed ({duration/60:.2f} min in {total_time/60:.2f} min).")

        return "\n".join(output_lines), total_time

    except Exception as e:
        print(f"\nCRITICAL ERROR in WhisperX: {e}")
        return None, 0
    finally:
        clean_memory()


# --- Interactive CLI Menus ---

def get_wx_subchoice():
    title = "WHISPERX CONFIGURATION (MODE 3)"
    choices = [
        ("Timestamps + Speaker Diarization (Full)", "1"),
        ("Timestamps Only (Fast, without speaker separation)", "2"),
        ("Speakers Only (Without timestamps)", "3"),
    ]
    default_idx = 0
    return get_timed_choice(title, choices, default_idx, timeout=10)


def get_speakers_choice():
    """Number of speakers for diarization. Returns 2 or None (= auto-detect)."""
    title = "NUMBER OF SPEAKERS"
    choices = [
        ("Two speakers", "2"),
        ("Unknown number of speakers (auto-detect)", "auto"),
    ]
    choice = get_timed_choice(title, choices, 0, timeout=10)
    return 2 if choice == "2" else None


def get_user_choice():
    title = "SELECT OPERATION MODE"
    choices = [
        ("Standard: Whisper CPP + Large-v3-Turbo", "1"),
        ("Test & Benchmark: Compare all models/backends", "2"),
        ("WhisperX: Diarization & Word-level Timestamps", "3"),
        ("MLX-Whisper: Large-v3-Turbo (Apple Silicon)", "4"),
        ("NVIDIA Parakeet Ultra (25 languages): Ultra-fast (Experimental)", "5"),
    ]
    
    if is_apple_silicon():
        default_idx = 3 # Option 4 (MLX-Whisper)
    else:
        default_idx = 0 # Option 1
        
    choice = get_timed_choice(title, choices, default_idx, timeout=10)
    
    sub = None
    num_speakers = None
    if choice == "3":
        sub = get_wx_subchoice()
        if sub in ("1", "3"):  # only modes that run diarization need the speaker count
            num_speakers = get_speakers_choice()
    return choice, sub, num_speakers

def get_language_priority():
    title = "Priority Language for Recognition"
    choices = [
        ("Auto-detect (Auto)", "1"),
        ("Ukrainian (Ukrainian)", "uk"),
        ("Russian (Russian)", "ru"),
        ("English (English)", "en"),
    ]
    
    default_idx = 0 # Auto
    choice = get_timed_choice(title, choices, default_idx, timeout=10)
    return choice if choice != "1" else None

def get_output_strategy():
    title = "SELECT OUTPUT STRATEGY"
    choices = [
        ("Standard: Save to 'files_done' + Move original to 'files_to_remove'", "1"),
        ("Adjacent: Save transcript next to media file + Keep original in place", "2"),
    ]
    default_idx = 0
    return get_timed_choice(title, choices, default_idx, timeout=10)

def main():
    choice, sub_choice, num_speakers = get_user_choice()
    
    # Args parsing for language only
    parser = argparse.ArgumentParser()
    parser.add_argument("--language_pr", type=str, default=None)
    parser.add_argument("--language_only", type=str, default=None)
    args, unknown = parser.parse_known_args()

    # Language setup
    lang_map = {"-ukr": "uk", "-rus": "ru", "-eng": "en", "-pln": "pl"}
    language = None
    strict = False
    if args.language_pr:
        language = lang_map.get(args.language_pr)
    elif args.language_only:
        language = lang_map.get(args.language_only)
        strict = True

    if language is None:
        language = get_language_priority()
    
    # Output Strategy Choice
    output_strategy = get_output_strategy()

    # Find files (Recursive)
    input_dir = "MyWhisper_to_process"
    
    # Check if subfolders exist in input directory
    preserve_hierarchy = False
    if os.path.exists(input_dir):
        for root, dirs, filenames in os.walk(input_dir):
            if root != input_dir: # Inside a subfolder
                preserve_hierarchy = True
                break
    
    if preserve_hierarchy:
        print_step("Folder hierarchy detected. Subfolder structure will be preserved.", style="bold cyan")

    valid_exts = ('.mp3', '.m4a', '.wav', '.ogg', '.opus', '.mp4', '.mov', '.avi', '.webm', '.qta', '.aac', '.flac', '.mkv')
    files_info = [] # Stores (abs_path, rel_path)
    if os.path.exists(input_dir):
        for root, dirs, filenames in os.walk(input_dir):
            for filename in filenames:
                if filename.lower().endswith(valid_exts):
                    abs_path = os.path.join(root, filename)
                    rel_path = os.path.relpath(abs_path, input_dir)
                    files_info.append((abs_path, rel_path))
    
    files_info = sorted(files_info, key=lambda x: x[1]) # Sort by relative path
    
    if not files_info:
        print(f"No supported media files found in '{input_dir}' or its subfolders.")
        return

    print(f"\nFiles found: {len(files_info)}")
    total_duration_sec = 0
    for f_abs, f_rel in files_info: 
        dur = get_audio_duration_seconds(f_abs)
        total_duration_sec += dur
        name = f_rel if preserve_hierarchy else os.path.basename(f_abs)
        print(f" - {name} [{format_seconds(dur)}]")
    
    if files_info:
        print(f"\nTOTAL DURATION: {format_seconds(total_duration_sec)}")

    # Load HF token
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    hf_token = None
    if os.path.exists(env_path):
        with open(env_path, "r") as f:
            for line in f:
                if line.startswith("HF_TOKEN="):
                    hf_token = line.split("=", 1)[1].strip()
                    break

    # Prepare Configurations
    configs = []
    try:
        if choice == "1":
            print_step("\nInitializing Whisper C++ (large-v3-turbo)...")
            cpp_model = CppModel('large-v3-turbo', n_threads=6, print_realtime=False, print_progress=False)
            configs.append({'engine': 'cpp', 'model': cpp_model, 'name': 'large-v3-turbo', 'desc': 'CPP-Turbo (Standard)', 'suffix': ''})
            
        elif choice == "2":
            print_step("\nLoading models for BENCHMARK...")
            print_step("Loading CPP large-v3-turbo...")
            cpp_model = CppModel('large-v3-turbo', n_threads=6, print_realtime=False, print_progress=False)
            configs.append({'engine': 'cpp', 'model': cpp_model, 'name': 'large-v3-turbo', 'desc': '2.1 CPP-Turbo', 'suffix': '_cpp_turbo'})
            
            print_step("Loading Python large-v3-turbo...")
            py_turbo = whisper.load_model("large-v3-turbo") 
            configs.append({'engine': 'py', 'model': py_turbo, 'name': 'large-v3-turbo', 'desc': '2.2 PY-Turbo', 'suffix': '_py_turbo'})
            
            print_step("Loading Python large-v2...")
            py_v2 = whisper.load_model("large-v2")
            configs.append({'engine': 'py', 'model': py_v2, 'name': 'large-v2', 'desc': '2.3 PY-V2', 'suffix': '_py_v2'})

            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.4 WX-Full', 'suffix': '_wx_full', 'wx_mode': '1'})
            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.5 WX-Time', 'suffix': '_wx_time', 'wx_mode': '2'})
            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.6 WX-Speaker', 'suffix': '_wx_speaker', 'wx_mode': '3'})

            if mlx_whisper:
                configs.append({'engine': 'mlx', 'model': None, 'name': 'large-v3-turbo', 'desc': '2.7 MLX-Turbo', 'suffix': '_mlx_turbo'})
            
            if parakeet_mlx:
                print_step("Loading NVIDIA Parakeet TDT 0.6B V3 (MLX)...")
                parakeet_model = parakeet_mlx.from_pretrained('mlx-community/parakeet-tdt-0.6b-v3')
                configs.append({'engine': 'parakeet', 'model': parakeet_model, 'name': 'parakeet-tdt-0.6b-v3', 'desc': '2.8 Parakeet-MLX', 'suffix': '_parakeet'})
            
            if not hf_token:
                print("\nWARNING: HF Token not found in .env. Diarization will be skipped during benchmark.")

        elif choice == "3":
             print_step("\nWhisperX mode selected.")
             configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': 'WhisperX Pipeline', 'suffix': '_whisperx', 'wx_mode': sub_choice, 'num_speakers': num_speakers})

        elif choice == "4":
            if mlx_whisper:
                print_step("\nInitializing MLX-Whisper (large-v3-turbo)...")
                configs.append({'engine': 'mlx', 'model': None, 'name': 'large-v3-turbo', 'desc': 'MLX-Turbo', 'suffix': ''})
            else:
                print("\nERROR: mlx-whisper is not installed.")
                return

        elif choice == "5":
            base_dir = os.path.dirname(os.path.abspath(__file__))
            fluidaudio_bin = os.path.join(base_dir, "bin", "fluidaudiocli")
            if os.path.exists(fluidaudio_bin):
                print_step("\nInitializing NVIDIA Parakeet Ultra (Apple Neural Engine / CoreML)...")
                configs.append({'engine': 'parakeet', 'model': None, 'name': 'parakeet-ultra', 'desc': 'Parakeet Ultra (CoreML ANE)', 'suffix': ''})
            elif parakeet_mlx:
                print_step("\nfluidaudiocli not found: falling back to NVIDIA Parakeet TDT 0.6B V3 (MLX)...")
                parakeet_model = parakeet_mlx.from_pretrained('mlx-community/parakeet-tdt-0.6b-v3')
                configs.append({'engine': 'parakeet', 'model': parakeet_model, 'name': 'parakeet-tdt-0.6b-v3', 'desc': 'Parakeet TDT (MLX)', 'suffix': ''})
            else:
                print("\nERROR: Neither fluidaudio nor parakeet-mlx is available.")
                return

    except Exception as e:
        print(f"\nCRITICAL: Error loading models: {e}")
        return

    all_stats = []

    # Process Loop
    if console:
        console.print("\n" + "="*50)
        console.print("[bold white]STARTING TRANSCRIPTION[/]", style="blue")
        console.print("="*50 + "\n")

        with Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(bar_width=None),
            TaskProgressColumn(),
            TextColumn("({task.completed}/{task.total})"),
            TimeElapsedColumn(),
            console=console
        ) as global_progress:
            global_task = global_progress.add_task("OVERALL PROGRESS", total=len(files_info))
            
            for audio_file, rel_path in files_info:
                fname = os.path.basename(audio_file)
                display_name = rel_path if preserve_hierarchy else fname
                global_progress.update(global_task, description=f"Processing: [bold cyan]{display_name[:30]}...[/]")
                
                console.print(Panel(f"[bold white]File {global_progress.tasks[0].completed + 1} of {len(files_info)}[/]\n[cyan]{display_name}[/]", title="Current Task", border_style="blue"))
                
                file_success = True
                file_stats = []
                total_configs = len(configs)
                
                if output_strategy == "2":
                    output_dir = os.path.dirname(os.path.abspath(audio_file))
                    base_name = os.path.basename(os.path.splitext(audio_file)[0])
                    all_exist = True
                    for config in configs:
                        suffix = config.get('suffix', '')
                        if config['engine'] == 'wx':
                            target_suffix = suffix if suffix else '_whisperx'
                            target_file = os.path.join(output_dir, f"{base_name}{target_suffix}.txt")
                        else:
                            target_file = os.path.join(output_dir, f"{base_name}{suffix}_transcription.txt")
                        
                        if not os.path.exists(target_file):
                            all_exist = False
                            break
                            
                    if all_exist:
                        console.print(f"[bold yellow]Skip:[/] Transcript for [cyan]{fname}[/] already exists.")
                        global_progress.advance(global_task)
                        continue
                
                for idx, config in enumerate(configs, 1):
                    if total_configs > 1:
                        console.print(f"  [bold yellow]Stage {idx}/{total_configs}: {config['desc']}[/]")
                    
                    if config['engine'] == 'wx':
                        mode_to_use = config.get('wx_mode', '1')
                        wx_text, elapsed = run_whisperx_pipeline(audio_file, hf_token=hf_token, language=language, wx_mode=mode_to_use, num_speakers=config.get('num_speakers'))
                        if wx_text:
                            if output_strategy == "2":
                                output_dir = os.path.dirname(os.path.abspath(audio_file))
                            else:
                                output_dir = os.path.abspath("files_done")
                                if preserve_hierarchy:
                                    rel_dir = os.path.dirname(rel_path)
                                    output_dir = os.path.join(output_dir, rel_dir)
                            
                            if not os.path.exists(output_dir): os.makedirs(output_dir)
                            base = os.path.basename(os.path.splitext(audio_file)[0])
                            suffix = config.get('suffix', '_whisperx')
                            out_path = get_unique_path(os.path.join(output_dir, f"{base}{suffix}.txt"))
                            with open(out_path, "w", encoding="utf-8") as f: f.write(wx_text)
                            print_preview(wx_text)
                            print_step(f"Saved: {os.path.basename(out_path)}", style="bold green")
                            file_stats.append((config['desc'], elapsed))
                        else: file_success = False
                    else:
                        ok, elapsed = run_transcription_pass(
                            audio_file, config, language, strict, 
                            rel_path=rel_path if preserve_hierarchy else None,
                            output_strategy=output_strategy
                        )
                        if ok: file_stats.append((config['desc'], elapsed))
                        else: file_success = False
                
                all_stats.append((fname, file_stats))
                if file_success and output_strategy == "1":
                    move_to_remove_folder(audio_file, rel_path=rel_path if preserve_hierarchy else None)
                global_progress.advance(global_task)

    # --- FINAL SUMMARY FOR CHOICE 2 ---
    if choice == "2" and all_stats:
        if console:
            from rich.table import Table
            for fname, stats in all_stats:
                console.print(f"\n[bold cyan]File:[/] [white]{fname}[/]")
                file_table = Table(show_header=True, header_style="bold magenta")
                file_table.add_column("Configuration", style="cyan", width=25)
                file_table.add_column("Time (sec)", justify="right")
                file_table.add_column("Time (min)", justify="right")
                
                for desc, duration in stats:
                    file_table.add_row(desc, f"{duration:.1f}", f"{duration/60:.2f}")
                console.print(file_table)
        else:
            print("\n" + "="*60)
            print("FINAL BENCHMARK REPORT (PROCESSING TIME):")
            print("="*60)
            for fname, stats in all_stats:
                print(f"\nFile: {fname}")
                print("-" * 40)
                for desc, duration in stats:
                    print(f" {desc:<25} : {duration:>6.1f} sec ({duration/60:>5.2f} min)")
            print("="*60)

    # --- FINAL CLEANUP OF INPUT DIR ---
    try:
        if output_strategy == "1" and os.path.exists(input_dir):
            print_step("Cleaning up input directory from residual files and empty subfolders...", style="cyan")
            for item in os.listdir(input_dir):
                item_path = os.path.join(input_dir, item)
                try:
                    if os.path.isfile(item_path) or os.path.islink(item_path):
                        os.unlink(item_path)
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                except: pass
            print_step("Input folder completely cleaned", style="bold green")
    except: pass

    print("\nAll tasks completed successfully.")

def headless_main():
    """Non-interactive run for other programs: one audio/video file in, plain-text transcript out.
    Exit code 0 = transcript written (may be empty for silent audio), 1 = failure (message on stderr).
    Touches no project folders, so it runs in parallel with an interactive session."""
    parser = argparse.ArgumentParser(description="MyWhisper headless: Parakeet Ultra, auto language")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--input", required=True, help="audio or video file")
    parser.add_argument("--output", required=True, help="where to write the .txt transcript")
    parser.add_argument("--json", action="store_true",
                        help="write JSON with word timestamps {text, words, duration} instead of plain text")
    args = parser.parse_args()
    try:
        result = transcribe_with_parakeet(None, args.input, word_timestamps=args.json)
        if args.json and not isinstance(result, dict):  # silent audio
            result = {"text": result, "words": [], "duration": get_audio_duration_seconds(args.input)}
        tmp = args.output + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            if args.json:
                json.dump(result, f, ensure_ascii=False, indent=1)
            else:
                f.write(result)
        os.replace(tmp, args.output)
        return 0
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    if HEADLESS:
        sys.exit(headless_main())
    main()
