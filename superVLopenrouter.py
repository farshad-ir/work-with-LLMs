

import time
from openai import OpenAI, APIStatusError, APIConnectionError
from app.config import get_env_value
API_KEY = get_env_value("OPENROUTER_API_KEY")

if not API_KEY:
    raise RuntimeError("OPENROUTER_API_KEY not found in .env")

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=API_KEY,
    timeout=60.0,
    max_retries=0,
)

MODEL = "nvidia/nemotron-3.5-super-vl:free"
extra_body={
    "provider": {
        "order": ["deepinfra", "fireworks", "baseten", "kt"],
        "allow_fallbacks": False
    }
}
messages = [
    {
        "role": "system",
        "content": (
            "You are a translation engine. "
            "Translate the user's English text into Persian. "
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
]

print("Provider: OpenRouter")
print("Model:", MODEL)
print("Sending request...")

start = time.time()

try:
    response = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        stream=False,
    )

    elapsed = time.time() - start

    print("\n--- MODEL RESPONSE ---\n")

    if response.choices:
        print(response.choices[0].message.content)
        print("\n--- USAGE ---")
        print(response.usage)
        print("\nSUCCESS")
    else:
        print("ERROR: Empty choices")
        print(response)

    print("Elapsed:", round(elapsed, 2), "seconds")

except APIStatusError as e:
    print("\nHTTP STATUS:", e.status_code)
    print("ERROR BODY:", e.body)

except APIConnectionError as e:
    print("\nCONNECTION ERROR:", str(e))

except Exception as e:
    print("\nERROR TYPE:", type(e).__name__)
    print("ERROR:", str(e))

finally:
    print("\nTotal elapsed:", round(time.time() - start, 2), "seconds")
