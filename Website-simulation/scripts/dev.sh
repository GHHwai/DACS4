#!/usr/bin/env bash
# Starts the web app (:8000) and the real-time gateway (:9501) together.
# PHP's built-in server defaults to 2 MB uploads, so raise the limits to match config/chat.php (20 MB/file, 5 files).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { cp .env.example .env; php artisan key:generate; }
[ -f database/database.sqlite ] || touch database/database.sqlite
php artisan migrate --force

ROUTER="$PWD/vendor/laravel/framework/src/Illuminate/Foundation/resources/server.php"
trap 'kill 0' EXIT INT TERM

# AI spam/scam detector (Python, ../spam-ai) on :8001. Chat works without it (messages are just left
# unscanned), so a missing Python or scikit-learn only prints a warning. Skip it with SPAM_AI=0.
AI_DIR="$PWD/../spam-ai"
if [ "${SPAM_AI:-1}" = "1" ] && [ -d "$AI_DIR" ]; then
    PY="$(command -v python3 || command -v python || true)"
    if [ -z "$PY" ] || ! "$PY" -c "import sklearn, pandas, joblib" 2>/dev/null; then
        echo "WARNING: Python with scikit-learn/pandas/joblib not found; starting WITHOUT the AI detector."
        echo "         Install it with: pip install -r ../spam-ai/requirements.txt"
    else
        if [ ! -f "$AI_DIR/models/spam_model.joblib" ]; then
            echo "Training the spam model (first run only)..."
            (cd "$AI_DIR" && "$PY" train.py >/dev/null) || echo "WARNING: training failed; AI detector not started."
        fi
        if [ -f "$AI_DIR/models/spam_model.joblib" ]; then
            (cd "$AI_DIR" && SPAM_AI_PORT="${SPAM_AI_PORT:-8001}" "$PY" serve.py) &
        fi
    fi
fi

(cd public && php -d upload_max_filesize=25M -d post_max_size=110M -S "${WEB_HOST:-127.0.0.1}:${WEB_PORT:-8000}" "$ROUTER") &
php artisan chat:serve &
wait
