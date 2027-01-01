
import os
import json
import time
from openai import OpenAI

from app.config import get_env_value

API_KEY = get_env_value("AGNES_API_KEY")

if not API_KEY:
    raise RuntimeError("AGNES_API_KEY not found")

BASE_URL = "https://apihub.agnes-ai.com/v1"
MODEL = "agnes-2.5-flash"

client = OpenAI(
    api_key=API_KEY,
    base_url=BASE_URL,
    timeout=60.0,
    max_retries=0,
)

messages = [
    {
        "role": "system",
        "content": (
            "You are a professional English to Persian translator. "
            "Translate accurately, preserve technical terminology "
            "and the original meaning. Return only the translation."
        )
    },
    {
        "role": "user",
        "content": """Translate into Persian:

Artificial intelligence is transforming financial markets.

Accurate translation requires preserving technical terminology
and the original meaning of each sentence.

The central bank may increase interest rates if inflation
remains above its target for an extended period."""
    }
]

print("Testing Agnes 2.5 Flash...")
print("Base URL:", BASE_URL)
print("Model:", MODEL)

start = time.time()

try:
    response = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        stream=False,
    )

    print("\nHTTP STATUS: 200")
    print("\nTRANSLATION:")
    print(response.choices[0].message.content)

    print("\nUSAGE:")
    if response.usage:
        print(response.usage.model_dump_json(indent=2))
    else:
        print("Usage not returned")

    print("\nFINISH REASON:", response.choices[0].finish_reason)
    print("ELAPSED:", round(time.time() - start, 2), "seconds")

except Exception as e:
    print("\nERROR:", repr(e))
    print("ELAPSED:", round(time.time() - start, 2), "seconds")

