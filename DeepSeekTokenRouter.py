
import os
import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(".env"))

API_KEY = os.getenv("TOKENROUTER_API_KEY")

if not API_KEY:
    raise RuntimeError("TOKENROUTER_API_KEY در فایل .env پیدا نشد")

URL = "https://api.tokenrouter.com/v1/chat/completions"

payload = {
    "model": "deepseek/deepseek-v4.1-flash-1214-free",
    "messages": [
        {
            "role": "system",
            "content": (
                "You are a professional English-to-Persian translation engine. "
                "Translate accurately and naturally. "
                "Preserve technical terminology and original meaning. "
                "Return only the Persian translation."
            )
        },
        {
            "role": "user",
            "content": (
                "Artificial intelligence is transforming financial markets.\n\n"
                "Financial markets depend on accurate information.\n\n"
                "The central bank may increase interest rates "
                "if inflation remains elevated for an extended period."
            )
        }
    ],
    "max_tokens": 4096,
    "stream": False
}

req = urllib.request.Request(
    URL,
    data=json.dumps(payload).encode("utf-8"),
    headers={
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    },
    method="POST",
)

print("Testing TokenRouter DeepSeek V4.1 Flash...")

start_time = time.perf_counter()

try:
    with urllib.request.urlopen(req, timeout=180) as response:
        raw = response.read().decode("utf-8")
        elapsed = time.perf_counter() - start_time

        print("\nHTTP STATUS:", response.status)

except urllib.error.HTTPError as e:
    elapsed = time.perf_counter() - start_time
    print("\nHTTP STATUS:", e.code)
    print("ERROR RESPONSE:")
    print(e.read().decode("utf-8", errors="replace"))
    print("\nELAPSED:", round(elapsed, 2), "seconds")
    raise SystemExit(1)

except urllib.error.URLError as e:
    elapsed = time.perf_counter() - start_time
    print("\nCONNECTION ERROR:", e.reason)
    print("ELAPSED:", round(elapsed, 2), "seconds")
    raise SystemExit(1)

except TimeoutError as e:
    elapsed = time.perf_counter() - start_time
    print("\nTIMEOUT ERROR:", str(e))
    print("ELAPSED:", round(elapsed, 2), "seconds")
    raise SystemExit(1)

data = json.loads(raw)

print("\nFULL RESPONSE:")
print(json.dumps(data, ensure_ascii=False, indent=2))

if "error" in data:
    print("\nAPI ERROR:")
    print(json.dumps(data["error"], ensure_ascii=False, indent=2))
    raise SystemExit(1)

choices = data.get("choices", [])

if not choices:
    raise RuntimeError("TokenRouter returned no choices")

message = choices[0].get("message", {})

print("\n========== MODEL ANSWER ==========")
print(message.get("content"))

print("\n========== REASONING ==========")
print(message.get("reasoning_content"))

print("\n========== USAGE ==========")
print(json.dumps(data.get("usage"), ensure_ascii=False, indent=2))

print("\n========== FINISH REASON ==========")
print(choices[0].get("finish_reason"))

print("\n========== ELAPSED ==========")
print(round(elapsed, 2), "seconds")
