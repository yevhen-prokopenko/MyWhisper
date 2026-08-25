import os
import subprocess
import warnings
import sys
import select
try:
    import questionary
except ImportError:
    questionary = None

try:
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

import whisper
try:
    from pywhispercpp.model import Model as CppModel
except ImportError:
    print("Ошибка: pywhispercpp не установлен.")
    CppModel = None

import ffmpeg
from pydub import AudioSegment
import glob
import time
try:
    import mlx_whisper
except ImportError:
    mlx_whisper = None

try:
    import sherpa_onnx
except ImportError:
    sherpa_onnx = None
from tqdm import tqdm
from datetime import datetime, timedelta
import argparse
import threading
import shutil

try:
    subprocess.run(["ffmpeg", "-version"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
except FileNotFoundError:
    print("FFmpeg не найден! Убедись, что путь указан верно.")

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
    import time
    import sys
    import select
    import os
    import termios
    import tty
    
    selected_index = default_index
    start_time = time.time()
    user_interacted = False
    last_state = None
    
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    
    try:
        # Переводим терминал в режим захвата клавиш ОДИН РАЗ на все время выбора
        tty.setcbreak(fd)
        
        while True:
            elapsed = time.time() - start_time
            remaining = int(max(0, timeout - elapsed))
            
            # Перерисовываем экран только при изменениях
            state = (selected_index, remaining, user_interacted)
            if state != last_state:
                os.system('clear')
                print(f"\n[?] {title}")
                print("-" * 45)
                for i, (label, value) in enumerate(options):
                    prefix = " > " if i == selected_index else "   "
                    suffix = " (АВТОМАТИЧЕСКИ)" if i == default_index and not user_interacted else ""
                    print(f"{prefix}{label}{suffix}")
                print("-" * 45)
                
                if not user_interacted:
                    print(f"Автовыбор через: {remaining}с")
                    print("Стрелки ВВЕРХ/ВНИЗ или ЦИФРЫ - выбор, Enter - подтвердить")
                else:
                    print("РУЧНОЙ РЕЖИМ (таймер остановлен)")
                    print("Нажмите Enter для подтверждения выбора")
                last_state = state

            if not user_interacted and elapsed >= timeout:
                return options[default_index][1]

            # Ожидание ввода без блокировки
            rlist, _, _ = select.select([sys.stdin], [], [], 0.1)
            if rlist:
                user_interacted = True
                char = sys.stdin.read(1)
                
                if char in ['\r', '\n']:
                    return options[selected_index][1]
                
                elif char == '\x1b': # Начало escape-последовательности (стрелки)
                    # Читаем следующие символы (обычно [A или [B)
                    r2, _, _ = select.select([sys.stdin], [], [], 0.05)
                    if r2:
                        seq = sys.stdin.read(2)
                        if seq in ['[A', 'OA']: # Вверх
                            selected_index = (selected_index - 1) % len(options)
                        elif seq in ['[B', 'OB']: # Вниз
                            selected_index = (selected_index + 1) % len(options)
                
                elif char.isdigit():
                    val = int(char) - 1
                    if 0 <= val < len(options):
                        selected_index = val
            
    finally:
        # ОБЯЗАТЕЛЬНО возвращаем терминал в нормальный режим
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        print("\n")

def print_preview(text, limit=1000):
    if not text: return
    preview = text[:limit]
    if len(text) > limit:
        preview += "\n..."
    if console:
        console.print(Panel(preview, title="[bold yellow]Предпросмотр (первые 1000 симв.)[/]", border_style="green", padding=(1, 2)))
    else:
        print("\n" + "="*20 + " ПРЕДПРОСМОТР " + "="*20)
        print(preview)
        print("="*54 + "\n")

def get_unique_path(path):
    """Добавляет _01, _02 и т.д., если файл уже существует."""
    if not os.path.exists(path):
        return path
    
    base, ext = os.path.splitext(path)
    counter = 1
    while True:
        new_path = f"{base}_{counter:02d}{ext}"
        if not os.path.exists(new_path):
            return new_path
        counter += 1

def move_to_remove_folder(audio_file, rel_path=None):
    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        remove_folder = os.path.join(script_dir, "files_to_remove")
        
        if rel_path:
            # Используем относительный путь для сохранения структуры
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
        print_step(f"Файл {os.path.basename(audio_file)} перемещен в 'files_to_remove'", style="dim")
        return True
    except Exception as e:
        print_step(f"Ошибка при перемещении файла {audio_file}: {e}")
        return False

def estimate_transcription_time(audio_length, model_name, engine='py'):
    # Факторы скорости (Audio Duration / Processing Time)
    # Скорректировано на основе реальных тестов пользователя (M1 Metal)
    
    speed_factor = 0.4 # Базовый fallback для тяжелых моделей
    
    if 'large-v3-turbo' in model_name:
        if engine == 'cpp':
            # Среднее по 5 файлам: ~5.9x от реального времени
            speed_factor = 5.9
        else:
            # Python версия large-v3-turbo (предположительно медленнее CPP)
            speed_factor = 4.0
    elif 'large' in model_name:
        speed_factor = 0.6 
        if engine == 'cpp':
            speed_factor *= 1.5
        elif engine == 'mlx':
            speed_factor *= 2.0 # MLX usually fastest on Apple Silicon
    
    if engine == 'parakeet':
        # Parakeet TDT is extremely fast, ~10x to 15x real time
        speed_factor = 12.0

    estimated_seconds = audio_length / speed_factor
    return estimated_seconds

def get_audio_duration_seconds(audio_file):
    try:
        # Try quick probe with ffmpeg first to avoid full decode
        probe = ffmpeg.probe(audio_file)
        return float(probe['format']['duration'])
    except:
        # Fallback to loading via pydub (slower)
        try:
            audio = AudioSegment.from_file(audio_file)
            return len(audio) / 1000.0
        except:
            return 0

def format_seconds(seconds):
    """Преобразует секунды в формат ЧЧ:ММ:СС"""
    return str(timedelta(seconds=int(seconds)))


def convert_audio_if_needed(audio_file):
    file_format = audio_file.split('.')[-1].lower()
    temp_wav = None
    
    # Direct support check (whisper ffmpeg usually handles these, but let's stick to safe wav for consistency if needed)
    # Actually, both engines handle mp3/m4a/wav fine via ffmpeg backend.
    # We only convert if it's a video file or problematic format.
    
    if file_format in ['mp4', 'avi', 'mov', 'webm', 'mkv']:
        print_step(f"Извлечение аудио из видео {file_format}")
        audio_output = f"/tmp/temp_audio_{os.getpid()}_{int(time.time())}.wav"
        try:
            ffmpeg.input(audio_file).output(audio_output, acodec='pcm_s16le', ac=1, ar='16000').run(quiet=True, overwrite_output=True)
            return audio_output, True # True means it's a temp file
        except Exception as e:
            print_step(f"Error converting video: {e}")
            return None, False
    
    return audio_file, False

# --- Core Transcription Logic ---

def transcribe_with_cpp(model_instance, audio_path, language):
    # CppModel logic
    # pywhispercpp transcribe returns segments
    print_step(f"Запуск транскрипции (C++)...")
    segments = model_instance.transcribe(audio_path, language=language if language else 'auto')
    # segments is a list of Segment objects usually, or text. 
    # Library specific: pywhispercpp usually returns segments list.
    full_text = ""
    for seg in segments:
        full_text += seg.text
    return full_text.strip()

def transcribe_with_python(model_instance, audio_path, language):
    print_step(f"Запуск транскрипции (Python)...")
    if language:
        result = model_instance.transcribe(audio_path, language=language)
    else:
        result = model_instance.transcribe(audio_path)
    return result['text'].strip()

def transcribe_with_mlx(audio_path, language):
    print_step(f"Запуск транскрипции (MLX)...")
    if mlx_whisper:
        result = mlx_whisper.transcribe(
            audio_path, 
            path_or_hf_repo="mlx-community/whisper-large-v3-turbo", 
            language=language if language else None
        )
        return result['text'].strip()
    return "Error: MLX not installed"

def transcribe_with_parakeet(model_config, audio_path):
    print_step(f"Запуск транскрипции (NVIDIA Parakeet TDT)...")
    
    recognizer = model_config['model']
    
    # Load audio
    import wave
    import numpy as np
    
    # We need 16kHz mono PCM for sherpa-onnx
    # We can use ffmpeg to convert on the fly if needed, but run_transcription_pass 
    # already calls convert_audio_if_needed which outputs 16kHz mono WAV if it was a video.
    # However, for pure audio files it might not have converted.
    # Let's ensure it's 16kHz mono.
    
    temp_wav = f"/tmp/parakeet_input_{os.getpid()}.wav"
    try:
        subprocess.run([
            "ffmpeg", "-i", audio_path, 
            "-ar", "16000", "-ac", "1", "-f", "wav", 
            temp_wav, "-y"
        ], check=True, capture_output=True)
        
        with wave.open(temp_wav, "rb") as f:
            assert f.getnchannels() == 1
            assert f.getsampwidth() == 2
            assert f.getframerate() == 16000
            samples = f.readframes(f.getnframes())
            samples = np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768.0
            
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        recognizer.decode_stream(stream)
        
        return stream.result.text.strip()
    finally:
        if os.path.exists(temp_wav):
            os.remove(temp_wav)

def run_transcription_pass(audio_file, model_config, language, strict_mode, rel_path=None, output_strategy="1"):
    # model_config: {'engine': 'cpp'|'py', 'model': obj, 'name': str, 'suffix': str}
    engine = model_config['engine']
    model_obj = model_config['model']
    model_name = model_config['name']
    suffix = model_config.get('suffix', '')

    print_step(f"--- [Обработка: {model_config['desc']}] ---")

    # Audio prep
    active_audio_path, is_temp = convert_audio_if_needed(audio_file)
    if not active_audio_path:
        return False, 0

    try:
        duration = get_audio_duration_seconds(active_audio_path)
        est = estimate_transcription_time(duration, model_name, engine)
        finish_time = datetime.now() + timedelta(seconds=est)
        print_step(f"Аудио: {duration/60:.2f} мин. Оценка: {est/60:.2f} мин (до {finish_time.strftime('%H:%M:%S')})")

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
                task = progress.add_task(f"[cyan]Транскрипция ({model_name})", total=int(est))
                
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
                            text_result = transcribe_with_parakeet(model_config, active_audio_path)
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
            # Fallback old timer if no Rich
            stop_timer = threading.Event()
            def timer_func():
                p_len = 30
                while not stop_timer.is_set():
                    elapsed = time.time() - start_time
                    prog = min(elapsed / est, 0.99) if est > 0 else 0
                    filled = int(p_len * prog)
                    bar = '█' * filled + '-' * (p_len - filled)
                    print(f"\rПроцесс: {int(elapsed)} сек [{bar}]", end="", flush=True)
                    time.sleep(1)
            t = threading.Thread(target=timer_func)
            t.start()
            if engine == 'cpp':
                text_result = transcribe_with_cpp(model_obj, active_audio_path, language)
            elif engine == 'mlx':
                text_result = transcribe_with_mlx(active_audio_path, language)
            elif engine == 'parakeet':
                text_result = transcribe_with_parakeet(model_config, active_audio_path)
            else:
                text_result = transcribe_with_python(model_obj, active_audio_path, language)
            stop_timer.set()
            t.join()
            print()

        actual_dur = (time.time() - start_time) / 60
        print_step(f"Готово за {actual_dur:.2f} мин", style="bold green")

        # Save
        if not text_result:
            print_step("Пустой результат транскрипции!")
            return False, 0

        if output_strategy == "2":
            # Рядом с файлом
            output_dir = os.path.dirname(os.path.abspath(audio_file))
        else:
            # В files_done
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
        print_step(f"Сохранено: {os.path.basename(out_path)}", style="bold green")
        return True, time.time() - start_time

    except Exception as e:
        print_step(f"Ошибка в проходе: {e}")
        return False, 0
    finally:
        if is_temp and active_audio_path and os.path.exists(active_audio_path):
            try: os.remove(active_audio_path)
            except: pass

# --- WhisperX Logic (New) ---

def run_whisperx_pipeline(audio_file, hf_token=None, language=None, wx_mode='1'):
    start_time_wx = time.time()
    print_step(f"Запуск WhisperX для {os.path.basename(audio_file)}...")
    try:
        import whisperx
        import gc
        import torch
        
        # --- FIX FOR PYTORCH 2.6+ ---
        try:
            from omegaconf import OmegaConf, DictConfig, ListConfig
            torch.serialization.add_safe_globals([DictConfig, ListConfig])
        except:
            pass

        if hasattr(torch, 'load'):
            _orig_load = torch.load
            def _unsafe_load(*args, **kwargs):
                # Force weights_only=False to support older checkpoints
                kwargs['weights_only'] = False 
                return _orig_load(*args, **kwargs)
            torch.load = _unsafe_load
        # ----------------------------

    except ImportError:
        print("\nОШИБКА: Библиотека whisperx не найдена.")
        return None

    device = "cpu"
    compute_type = "float32" 

    print_step(f"Параметры: Device={device}, Type={compute_type}")
    
    # Helper to run with a timer/spinner bar (Rich version)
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
            # Old fallback
            stop_timer = threading.Event()
            start_t = time.time()
            def timer_func():
                while not stop_timer.is_set():
                    elapsed = time.time() - start_t
                    sys.stdout.write(f"\r  └─ {desc}: {int(elapsed)}с... ")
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
        print_step("1/3 Транскрипция (с VAD)...")
        model = run_with_timer_wx("Транскрипция", lambda: whisperx.load_model("large-v2", device, compute_type=compute_type, language=language))
        audio = whisperx.load_audio(audio_file)
        result = run_with_timer_wx("Обработка VAD", lambda: model.transcribe(audio, batch_size=4))
        del model
        gc.collect()

        # 2. Alignment (Выравнивание)
        print_step("2/3 Выравнивание таймкодов...")
        model_a, metadata = run_with_timer_wx("Загрузка Alignment", lambda: whisperx.load_align_model(language_code=result["language"], device=device))
        result = run_with_timer_wx("Выравнивание", lambda: whisperx.align(result["segments"], model_a, metadata, audio, device, return_char_alignments=False))
        del model_a
        gc.collect()

        # 3. Diarization (Спикеры)
        should_diarize = (wx_mode in ['1', '3']) and hf_token
        if should_diarize:
            print_step("3/3 Диаризация (Спикеры)...")
            try:
                diarize_model = run_with_timer_wx("Загрузка Diarize", lambda: whisperx.DiarizationPipeline(use_auth_token=hf_token, device=device))
                diarize_segments = run_with_timer_wx("Диаризация", lambda: diarize_model(audio))
                result = whisperx.assign_word_speakers(diarize_segments, result)
                del diarize_model
                gc.collect()
            except Exception as e_dia:
                print(f"  Ошибка диаризации: {e_dia}")
        elif wx_mode in ['1', '3'] and not hf_token:
            print_step("Пропуск диаризации (нет HF токена).")

        # Форматирование результата
        print_step("Форматирование текста...")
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
        print_step(f"WhisperX завершен ({duration/60:.2f} мин за {total_time/60:.2f} мин).")

        return "\n".join(output_lines), total_time

    except Exception as e:
        print(f"\nCRITICAL ERROR in WhisperX: {e}")
        return None, 0


# --- Startup Logic ---

def get_wx_subchoice():
    title = "НАСТРОЙКА WHISPERX (РЕЖИМ 3)"
    choices = [
        ("Время + Спикеры (Максимум)", "1"),
        ("Только Время (Быстро, без разделения на роли)", "2"),
        ("Только Спикеры (Без таймкодов)", "3"),
    ]
    default_idx = 0
    return get_timed_choice(title, choices, default_idx, timeout=10)


def get_user_choice():
    title = "ВЫБОР РЕЖИМА РАБОТЫ"
    choices = [
        ("Стандарт: Whisper CPP + Large-v3-Turbo", "1"),
        ("Тест-сравнение: 7 моделей/этапов", "2"),
        ("WhisperX: Диаризация и точные тайминги", "3"),
        ("MLX-Whisper: Максимальная скорость (Apple Silicon)", "4"),
        ("NVIDIA Parakeet TDT: Сверхбыстрая транскрипция (New)", "5"),
    ]
    
    if is_apple_silicon():
        default_idx = 4 # Вариант 5 (Parakeet) - changed from 4
    else:
        default_idx = 0 # Вариант 1
        
    choice = get_timed_choice(title, choices, default_idx, timeout=10)
    
    sub = None
    if choice == "3":
        sub = get_wx_subchoice()
    return choice, sub

def get_language_priority():
    title = "Приоритетный язык для распознавания"
    choices = [
        ("Автоопределение (Auto)", "1"),
        ("Украинский (Ukrainian)", "uk"),
        ("Русский (Russian)", "ru"),
        ("Английский (English)", "en"),
    ]
    
    default_idx = 0 # Авто
    choice = get_timed_choice(title, choices, default_idx, timeout=10)
    return choice if choice != "1" else None

def get_output_strategy():
    title = "ВЫБОР СТРАТЕГИИ СОХРАНЕНИЯ"
    choices = [
        ("Стандарт: В 'files_done' + Переместить оригинал", "1"),
        ("Рядом: Текст рядом с видео + НЕ перемещать оригинал", "2"),
    ]
    default_idx = 0
    return get_timed_choice(title, choices, default_idx, timeout=10)

def main():
    choice, sub_choice = get_user_choice()
    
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
    
    # NEW Choice: Output Strategy
    output_strategy = get_output_strategy()

    # Find files (Recursive)
    input_dir = "MyWhisper_to_process"
    
    # ПРОВЕРКА: Есть ли подпапки во входящей директории?
    preserve_hierarchy = False
    if os.path.exists(input_dir):
        for root, dirs, filenames in os.walk(input_dir):
            if root != input_dir: # Если мы внутри подкаталога
                preserve_hierarchy = True
                break
    
    if preserve_hierarchy:
        print_step("Обнаружена структура папок. Сохранение иерархии включено.", style="bold cyan")

    valid_exts = ('.mp3', '.m4a', '.wav', '.ogg', '.opus', '.mp4', '.mov', '.avi', '.webm', '.qta', '.aac', '.flac', '.mkv')
    files_info = [] # Храним (abs_path, rel_path)
    if os.path.exists(input_dir):
        for root, dirs, filenames in os.walk(input_dir):
            for filename in filenames:
                if filename.lower().endswith(valid_exts):
                    abs_path = os.path.join(root, filename)
                    rel_path = os.path.relpath(abs_path, input_dir)
                    files_info.append((abs_path, rel_path))
    
    files_info = sorted(files_info, key=lambda x: x[1]) # Сортировка по относительному пути
    
    if not files_info:
        print(f"Файлы не найдены в папке {input_dir} и её подпапках.")
        return

    print(f"\nНайдено файлов: {len(files_info)}")
    total_duration_sec = 0
    for f_abs, f_rel in files_info: 
        dur = get_audio_duration_seconds(f_abs)
        total_duration_sec += dur
        name = f_rel if preserve_hierarchy else os.path.basename(f_abs)
        print(f" - {name} [{format_seconds(dur)}]")
    
    if files_info:
        print(f"\nОБЩАЯ ПРОДОЛЖИТЕЛЬНОСТЬ: {format_seconds(total_duration_sec)}")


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
            print_step("\nИнициализация Whisper C++ (large-v3-turbo)...")
            cpp_model = CppModel('large-v3-turbo', n_threads=6, print_realtime=False, print_progress=False)
            configs.append({'engine': 'cpp', 'model': cpp_model, 'name': 'large-v3-turbo', 'desc': 'CPP-Turbo (Standard)', 'suffix': ''})
            
        elif choice == "2":
            print_step("\nЗагрузка моделей для ТЕСТА (6 этапов)...")
            print_step("1/6 Loading CPP large-v3-turbo...")
            cpp_model = CppModel('large-v3-turbo', n_threads=6, print_realtime=False, print_progress=False)
            configs.append({'engine': 'cpp', 'model': cpp_model, 'name': 'large-v3-turbo', 'desc': '2.1 CPP-Turbo', 'suffix': '_cpp_turbo'})
            
            print_step("2/6 Loading Python large-v3-turbo...")
            py_turbo = whisper.load_model("large-v3-turbo") 
            configs.append({'engine': 'py', 'model': py_turbo, 'name': 'large-v3-turbo', 'desc': '2.2 PY-Turbo', 'suffix': '_py_turbo'})
            
            print_step("3/6 Loading Python large-v2...")
            py_v2 = whisper.load_model("large-v2")
            configs.append({'engine': 'py', 'model': py_v2, 'name': 'large-v2', 'desc': '2.3 PY-V2', 'suffix': '_py_v2'})

            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.4 WX-Full', 'suffix': '_wx_full', 'wx_mode': '1'})
            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.5 WX-Time', 'suffix': '_wx_time', 'wx_mode': '2'})
            configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': '2.6 WX-Speaker', 'suffix': '_wx_speaker', 'wx_mode': '3'})

            if mlx_whisper:
                configs.append({'engine': 'mlx', 'model': None, 'name': 'large-v3-turbo', 'desc': '2.7 MLX-Turbo', 'suffix': '_mlx_turbo'})
            
            if sherpa_onnx:
                # We need to initialize the recognizer for the test mode too
                # But to keep it simple, we'll just add a placeholder and init it later if needed 
                # or just use the same logic as choice 5.
                # Let's just add it if it's already downloaded.
                model_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "parakeet-tdt-0.6b-v3")
                if os.path.exists(os.path.join(model_dir, "encoder.onnx")):
                    recognizer = sherpa_onnx.OfflineRecognizer(
                        tokens=os.path.join(model_dir, "tokens.txt"),
                        nemo_transducer=sherpa_onnx.OfflineNemoTransducerModelConfig(
                            encoder=os.path.join(model_dir, "encoder.onnx"),
                            decoder=os.path.join(model_dir, "decoder.onnx"),
                            joiner=os.path.join(model_dir, "joiner.onnx"),
                        ),
                        num_threads=6,
                        sample_rate=16000,
                        feature_dim=80,
                        model_type="nemo_transducer"
                    )
                    configs.append({'engine': 'parakeet', 'model': recognizer, 'name': 'parakeet-tdt-v3', 'desc': '2.8 Parakeet', 'suffix': '_parakeet'})
            
            if not hf_token:
                print("\nВНИМАНИЕ: HF Token не найден. Диаризация в тестах будет пропущена.")

        elif choice == "3":
             print_step("\nРежим WhisperX выбран.")
             configs.append({'engine': 'wx', 'model': None, 'name': 'whisperx', 'desc': 'WhisperX Pipeline', 'suffix': '_whisperx', 'wx_mode': sub_choice})

        elif choice == "4":
            if mlx_whisper:
                print_step("\nИнициализация MLX-Whisper (large-v3-turbo)...")
                configs.append({'engine': 'mlx', 'model': None, 'name': 'large-v3-turbo', 'desc': 'MLX-Turbo', 'suffix': ''})
            else:
                print("\nОШИБКА: mlx-whisper не установлен.")
                return
        
        elif choice == "5":
            if not sherpa_onnx:
                print("\nОШИБКА: sherpa-onnx не установлен. Установите: pip install sherpa-onnx")
                return
            
            print_step("\nИнициализация NVIDIA Parakeet TDT 0.6B V3...")
            model_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "parakeet-tdt-0.6b-v3")
            
            if not os.path.exists(model_dir):
                print_step(f"Модель не найдена в {model_dir}. Начинаю загрузку...")
                os.makedirs(model_dir, exist_ok=True)
                # Using the standard ONNX files for Parakeet TDT
                urls = {
                    "encoder.onnx": "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3/resolve/main/encoder.onnx",
                    "decoder.onnx": "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3/resolve/main/decoder.onnx",
                    "joiner.onnx": "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3/resolve/main/joiner.onnx",
                    "tokens.txt": "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3/resolve/main/tokens.txt"
                }
                import urllib.request
                for name, url in urls.items():
                    path = os.path.join(model_dir, name)
                    if not os.path.exists(path):
                        print_step(f"Загрузка {name}...")
                        urllib.request.urlretrieve(url, path)
            
            recognizer = sherpa_onnx.OfflineRecognizer(
                tokens=os.path.join(model_dir, "tokens.txt"),
                nemo_transducer=sherpa_onnx.OfflineNemoTransducerModelConfig(
                    encoder=os.path.join(model_dir, "encoder.onnx"),
                    decoder=os.path.join(model_dir, "decoder.onnx"),
                    joiner=os.path.join(model_dir, "joiner.onnx"),
                ),
                num_threads=6,
                sample_rate=16000,
                feature_dim=80,
                model_type="nemo_transducer"
            )
            configs.append({
                'engine': 'parakeet', 
                'model': recognizer, 
                'name': 'parakeet-tdt-v3', 
                'desc': 'NVIDIA Parakeet TDT', 
                'suffix': ''
            })

    except Exception as e:
        print(f"\nCRITICAL: Ошибка при загрузке моделей: {e}")
        return

    all_stats = []

    # Process Loop
    if console:
        console.print("\n" + "="*50)
        console.print("[bold white]НАЧАЛО ОБРАБОТКИ[/]", style="blue")
        console.print("="*50 + "\n")

        with Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(bar_width=None),
            TaskProgressColumn(),
            TextColumn("({task.completed}/{task.total})"),
            TimeElapsedColumn(),
            console=console
        ) as global_progress:
            global_task = global_progress.add_task("ОБЩИЙ ПРОГРЕСС", total=len(files_info))
            
            for audio_file, rel_path in files_info:
                fname = os.path.basename(audio_file)
                display_name = rel_path if preserve_hierarchy else fname
                global_progress.update(global_task, description=f"Обработка: [bold cyan]{display_name[:30]}...[/]")
                
                console.print(Panel(f"[bold white]Файл {global_progress.tasks[0].completed + 1} из {len(files_info)}[/]\n[cyan]{display_name}[/]", title="Текущая задача", border_style="blue"))
                
                file_success = True
                file_stats = []
                total_configs = len(configs)
                
                for idx, config in enumerate(configs, 1):
                    if total_configs > 1:
                        console.print(f"  [bold yellow]Этап {idx}/{total_configs}: {config['desc']}[/]")
                    
                    if config['engine'] == 'wx':
                        mode_to_use = config.get('wx_mode', '1')
                        wx_text, elapsed = run_whisperx_pipeline(audio_file, hf_token=hf_token, language=language, wx_mode=mode_to_use)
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
                            print_step(f"Сохранено: {os.path.basename(out_path)}", style="bold green")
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
                console.print(f"\n[bold cyan]Файл:[/] [white]{fname}[/]")
                file_table = Table(show_header=True, header_style="bold magenta")
                file_table.add_column("Конфигурация", style="cyan", width=25)
                file_table.add_column("Время (сек)", justify="right")
                file_table.add_column("Время (мин)", justify="right")
                
                for desc, duration in stats:
                    file_table.add_row(desc, f"{duration:.1f}", f"{duration/60:.2f}")
                console.print(file_table)
        else:
            print("\n" + "="*60)
            print("ИТОГОВЫЙ ОТЧЕТ СРАВНЕНИЯ (ВРЕМЯ РАБОТЫ):")
            print("="*60)
            for fname, stats in all_stats:
                print(f"\nФайл: {fname}")
                print("-" * 40)
                for desc, duration in stats:
                    print(f" {desc:<25} : {duration:>6.1f} сек ({duration/60:>5.2f} мин)")
            print("="*60)

    # --- FINAL CLEANUP OF INPUT DIR ---
    try:
        if output_strategy == "1" and os.path.exists(input_dir):
            print_step("Очистка входящей папки от остатков и пустых подпапок...", style="cyan")
            for item in os.listdir(input_dir):
                item_path = os.path.join(input_dir, item)
                try:
                    if os.path.isfile(item_path) or os.path.islink(item_path):
                        os.unlink(item_path)
                    elif os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                except: pass
            print_step("Входящая папка полностью очищена", style="bold green")
    except: pass

    print("\nВсе задачи выполнены.")

    print("\nВсе задачи выполнены.")

if __name__ == "__main__":
    main()
