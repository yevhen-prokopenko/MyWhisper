#!/bin/bash

# Determine project root path relative to this script (Contents/MacOS/ -> ProjectRoot)
DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$DIR/../../.." && pwd)"

# Create temporary command script for execution
TEMP_SCRIPT=$(mktemp /tmp/whisper_launcher.XXXXXX.command)

cat > "$TEMP_SCRIPT" << EOFSCRIPT
#!/bin/bash
cd "$PROJECT_ROOT"
source "myenv/bin/activate"
echo "Starting Whisper Transcriber..."
echo "========================================"
"$PROJECT_ROOT/myenv/bin/python" "whisper_v19_corrected_timer_60_percent_rem_file.py"
EXIT_CODE=\$?
echo "========================================"
if [ \$EXIT_CODE -eq 0 ]; then
    echo "Script finished successfully!"
else
    echo "Script finished with error (exit code: \$EXIT_CODE)"
fi
deactivate
echo ""
read -p "Press Enter to close terminal..."
rm -f "\$0"  # Self-remove temporary script upon completion
EOFSCRIPT

chmod +x "$TEMP_SCRIPT"

# Open temporary command in macOS Terminal
open -a Terminal.app "$TEMP_SCRIPT"
