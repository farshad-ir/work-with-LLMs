
import time
from openai import OpenAI, APIStatusError, APIConnectionError
from app.config import get_env_value

API_KEY = get_env_value("NVIDIA_NIM_API_KEY")

if not API_KEY:
    raise RuntimeError("NVIDIA_NIM_API_KEY not found in .env")

MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=API_KEY,
    timeout=60.0,
    max_retries=0,
)

messages = [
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
]

print("Provider: NVIDIA Direct")
print("Model:", MODEL)
print("Sending request...")

start = time.time()

try:
    response = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=1,
        max_tokens=4096,
        stream=False,
    )

    print("\n--- MODEL RESPONSE ---\n")

    if response.choices:
        print(response.choices[0].message.content)

        print("\n--- USAGE ---")
        print(response.usage)

        print("\nSUCCESS")
    else:
        print("ERROR: Empty choices")
        print(response)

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

