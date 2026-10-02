#!/bin/bash

# Determine script directory (project root)
PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Path to virtual environment
VENV_DIR="$PROJECT_DIR/myenv"

# Path to Python script
PYTHON_SCRIPT="$PROJECT_DIR/whisper_v19_corrected_timer_60_percent_rem_file.py"

# Navigate to project directory
cd "$PROJECT_DIR" || {
    echo "Error: Failed to change directory to $PROJECT_DIR"
    read -p "Press Enter to exit..."
    exit 1
}

# Check for virtual environment
if [ ! -d "$VENV_DIR" ]; then
    echo "========================================"
    echo "FIRST RUN SETUP"
    echo "========================================"
    echo "Virtual environment not found. Creating..."
    python3 -m venv "$VENV_DIR"
    
    # Activate
    source "$VENV_DIR/bin/activate"
    
    echo "Installing dependencies (this may take a few minutes)..."
    pip install --upgrade pip
    
    if [ -f "$PROJECT_DIR/requirements.txt" ]; then
        pip install -r "$PROJECT_DIR/requirements.txt"
    else
        echo "WARNING: requirements.txt not found! Installing default packages..."
        pip install openai-whisper pywhispercpp ffmpeg-python pydub tqdm omegaconf git+https://github.com/m-bain/whisperx.git
    fi
    
    echo "========================================"
    echo "Setup complete! Starting..."
    echo "========================================"
else
    # Activate existing venv
    echo "Activating virtual environment..."
    source "$VENV_DIR/bin/activate" || {
        echo "Error: Failed to activate virtual environment at $VENV_DIR"
        read -p "Press Enter to exit..."
        exit 1
    }
fi

# Export PyTorch Metal (MPS) configuration to prevent artificial memory caps
export PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.0

# Run Python transcription script
echo "Starting transcription script..."
echo "========================================"
"$VENV_DIR/bin/python" "$PYTHON_SCRIPT"

# Save exit code
EXIT_CODE=$?

# Print completion status
echo "========================================"
if [ $EXIT_CODE -eq 0 ]; then
    echo "Script finished successfully!"
else
    echo "Script finished with error (exit code: $EXIT_CODE)"
fi

# Deactivate virtual environment
deactivate

# Keep terminal open
echo ""
read -p "Press Enter to close terminal..."