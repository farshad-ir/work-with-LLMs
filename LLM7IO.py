import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv
import os

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

API_KEY = os.getenv("LLM7IO_API_KEY")

BASE_URL = "https://api.llm7.io/v1"
MODEL = "gemma4:31b"
TIMEOUT = 180

if not API_KEY:
    raise SystemExit("ERROR: LLM7_API_TOKEN is missing from .env")

payload = {
    "model": MODEL,
    "messages": [
        {
            "role": "system",
            "content": (
                "You are a professional English to Persian translator. "
                "Translate accurately and preserve all meaning."
            )
        },
        {
            "role": "user",
            "content": (
                "Translate into Persian:\n\n"
                "Artificial intelligence is transforming financial markets.\n\n"
                "Financial markets depend on accurate information.\n\n"
                "The central bank may raise interest rates if inflation "
                "remains elevated for an extended period."
            )
        }
    ],
    "temperature": 0.2,
    "max_tokens": 4096,
    "stream": False
}

request = urllib.request.Request(
    f"{BASE_URL}/chat/completions",
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    },
    method="POST",
)

start = time.time()

try:
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        status = response.status
        data = json.loads(response.read().decode("utf-8"))

    elapsed = time.time() - start

    print("HTTP STATUS:", status)
    print("MODEL:", data.get("model"))

    choices = data.get("choices", [])
    if not choices:
        print("ERROR: No choices returned")
        raise SystemExit(1)

    choice = choices[0]
    message = choice.get("message", {})
    content = message.get("content", "")

    print("\nTRANSLATION:\n")
    print(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))

    print("\nUSAGE:")
    print(json.dumps(data.get("usage", {}), indent=2, ensure_ascii=False))

    print("\nELAPSED:", round(elapsed, 2), "seconds")
    print("FINISH REASON:", choice.get("finish_reason"))

    if status == 200 and isinstance(content, str) and content.strip():
        print("\nRESULT: SUCCESS")
    else:
        print("\nRESULT: FAILED")

except urllib.error.HTTPError as e:
    print("HTTP ERROR:", e.code)
    print(e.read().decode("utf-8", errors="replace"))

except Exception as e:
    print("ERROR:", repr(e))
    print("ELAPSED:", round(time.time() - start, 2), "seconds")

