"""Tiny HTTP service so the Laravel app can ask the model about a message.

Only the Python standard library + the trained model; no web framework needed.

    python serve.py                       # listens on http://127.0.0.1:8001

    POST /classify   {"text": "..."}      -> {"label": "scam", "score": 0.93, "probabilities": {...}, "reasons": [...]}
    GET  /health                          -> {"status": "ok", "model": "..."}
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from predict import load_model, predict

HOST = os.environ.get("SPAM_AI_HOST", "127.0.0.1")
PORT = int(os.environ.get("SPAM_AI_PORT", "8001"))
BUNDLE = load_model()
MAX_CHARS = 5000


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok", "model": BUNDLE["model_name"],
                             "trained_at": BUNDLE["trained_at"]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/classify":
            return self._send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            text = str(data.get("text", ""))[:MAX_CHARS]
        except (ValueError, json.JSONDecodeError):
            return self._send(400, {"error": "send JSON like {\"text\": \"...\"}"})
        if not text.strip():
            return self._send(422, {"error": "text is empty"})
        self._send(200, predict(text, BUNDLE))

    def log_message(self, fmt, *args):  # keep the console quiet
        pass


if __name__ == "__main__":
    print(f"Spam AI ({BUNDLE['model_name']}) listening on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
