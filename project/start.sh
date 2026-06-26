#!/bin/bash
# Quat Master - Start all services
# Usage: ./start.sh [backend|frontend|all]

set -e

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-all}"

start_backend() {
    echo "[Backend] Starting FastAPI on port 8000..."
    cd "$ROOT_DIR/backend"
    source venv/bin/activate
    export QUAT_DISABLE_SCHEDULER_CATCHUP="${QUAT_DISABLE_SCHEDULER_CATCHUP:-1}"
    echo "[Backend] Scheduler startup catch-up disabled: $QUAT_DISABLE_SCHEDULER_CATCHUP"
    uvicorn app.main:app --reload --port 8000 --host 0.0.0.0 &
    BACKEND_PID=$!
    echo "[Backend] PID: $BACKEND_PID"
}

start_frontend() {
    echo "[Frontend] Starting Next.js on port 3000..."
    cd "$ROOT_DIR/frontend"
    npm run dev &
    FRONTEND_PID=$!
    echo "[Frontend] PID: $FRONTEND_PID"
}

case $MODE in
    backend)
        start_backend
        wait $BACKEND_PID
        ;;
    frontend)
        start_frontend
        wait $FRONTEND_PID
        ;;
    all)
        start_backend
        start_frontend
        echo ""
        echo "=================================="
        echo "  Quat Master is running!"
        echo "  Backend:  http://localhost:8000"
        echo "  Frontend: http://localhost:3000"
        echo "  API Docs: http://localhost:8000/docs"
        echo "=================================="
        echo ""
        echo "Press Ctrl+C to stop all services."
        trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null; exit" INT
        wait
        ;;
    *)
        echo "Usage: $0 [backend|frontend|all]"
        exit 1
        ;;
esac
