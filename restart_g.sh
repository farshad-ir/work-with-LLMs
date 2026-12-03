
#!/bin/bash

APP_DIR="/home/yhkcinki/apps/work-with-LLMs"
UVICORN="$APP_DIR/.venv311/bin/uvicorn"
PID_FILE="$APP_DIR/logs/uvicorn.pid"
LOG_FILE="$APP_DIR/logs/uvicorn.log"

mkdir -p "$APP_DIR/logs"
cd "$APP_DIR" || exit 1

echo "Stopping Gateway..."

# Find the actual Uvicorn process belonging to this project.
PIDS=$(pgrep -f "^$APP_DIR/.venv311/bin/python $UVICORN app.main:app --host 127.0.0.1 --port 8088$" || true)

if [ -n "$PIDS" ]; then
    echo "Found Gateway PID(s): $PIDS"

    kill $PIDS

    for i in {1..15}; do
        ALIVE=""
        for PID in $PIDS; do
            kill -0 "$PID" 2>/dev/null && ALIVE="$ALIVE $PID"
        done

        [ -z "$ALIVE" ] && break
        sleep 1
    done

    if [ -n "$ALIVE" ]; then
        echo "Gateway did not stop. Sending SIGKILL..."
        kill -9 $ALIVE
        sleep 1
    fi

    for PID in $PIDS; do
        if kill -0 "$PID" 2>/dev/null; then
            echo "ERROR: Old Gateway PID $PID is still alive."
            exit 1
        fi
    done
fi

rm -f "$PID_FILE"

echo "Starting Gateway..."

if [[ "${UVICORN_LOG_ENABLED:-false}" =~ ^(1|true|yes|on)$ ]]; then
    UVICORN_OUTPUT="$LOG_FILE"
else
    UVICORN_OUTPUT="/dev/null"
fi

nohup "$UVICORN" app.main:app \
    --host 127.0.0.1 \
    --port 8088 \
    >> "$UVICORN_OUTPUT" 2>&1 </dev/null &

NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"

echo "Waiting for Gateway..."

for i in {1..15}; do
    if ! kill -0 "$NEW_PID" 2>/dev/null; then
        echo "Gateway process exited."
        echo "Check $LOG_FILE"
        exit 1
    fi

    if curl -fsS --max-time 2 http://127.0.0.1:8088/health >/dev/null; then
        echo "Gateway restarted successfully. PID=$NEW_PID"
        exit 0
    fi

    sleep 1
done

echo "Gateway restart failed. Check $LOG_FILE"
exit 1

