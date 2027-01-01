
import os
import json
import urllib.request
import urllib.error
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(".env"))

API_KEY = os.getenv("NVIDIA_NIM_API_KEY")

if not API_KEY:
    raise RuntimeError("NVIDIA_NIM_API_KEY در فایل .env پیدا نشد")

URL = "https://integrate.api.nvidia.com/v1/chat/completions"

payload = {
    "model": "qwen/qwen4-35b-a3b",
    "messages": [
        {
            "role": "system",
            "content": (
                "You are a professional English-to-Persian translation engine. "
                "Translate the text accurately. "
                "Return only the Persian translation."
            )
        },
        {
            "role": "user",
            "content": (
                "Artificial intelligence is changing the world.\n\n"
                "Financial markets depend on accurate information.\n\n"
                "The central bank may increase interest rates "
                "if inflation remains high."
            )
        }
    ],
    "max_tokens": 4096,
    "stream": False,
    "temperature": 0.5,
    "top_p": 1,
    "chat_template_kwargs": {
        "enable_thinking": False
    }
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

print("Testing NVIDIA Qwen API...")

try:
    with urllib.request.urlopen(req, timeout=180) as response:
        raw = response.read().decode("utf-8")
        print("\nHTTP STATUS:", response.status)

except urllib.error.HTTPError as e:
    print("\nHTTP STATUS:", e.code)
    print("ERROR RESPONSE:")
    print(e.read().decode("utf-8", errors="replace"))
    raise SystemExit(1)

except urllib.error.URLError as e:
    print("\nCONNECTION ERROR:", e.reason)
    raise SystemExit(1)

data = json.loads(raw)

print("\nFULL RESPONSE:")
print(json.dumps(data, ensure_ascii=False, indent=2))

choices = data.get("choices", [])
if not choices:
    raise RuntimeError("NVIDIA returned no choices")

message = choices[0].get("message", {})

print("\n========== MODEL ANSWER ==========")
print(message.get("content"))

print("\n========== REASONING ==========")
print(message.get("reasoning_content"))

print("\n========== USAGE ==========")
print(json.dumps(data.get("usage"), ensure_ascii=False, indent=2))

