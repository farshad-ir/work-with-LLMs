from pathlib import Path
import json
import time

import httpx

from app.config import get_env_value


# --------------------------------------------------
# Paths and settings
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent

CATALOG_PATH = BASE_DIR / "data" / "large_catalog.json"
SUCCESS_PATH = BASE_DIR / "tok.txt"

BASE_URL = "https://api.tokenrouter.com/v1"

TIMEOUT = 35.0
DELAY = 1.0
MAX_TOKENS = 8


# --------------------------------------------------
# API key
# --------------------------------------------------

API_KEY = (
    get_env_value("TOKENROUTER_API_KEY")
    or get_env_value("TOKEN_ROUTER_API_KEY")
)

if not API_KEY:
    raise SystemExit("TokenRouter API key is missing.")


# --------------------------------------------------
# Load large catalog
# --------------------------------------------------

def load_existing_model_ids():
    if not CATALOG_PATH.exists():
        raise FileNotFoundError(CATALOG_PATH)

    with CATALOG_PATH.open("r", encoding="utf-8") as file:
        catalog = json.load(file)

    models = catalog.get("models", [])

    if not isinstance(models, list):
        raise ValueError("Invalid large catalog.")

    existing = set()

    for model in models:
        if not isinstance(model, dict):
            continue

        model_id = str(model.get("id") or "").strip()

        if model_id:
            existing.add(model_id)

    return existing


# --------------------------------------------------
# Fetch TokenRouter model catalog
# --------------------------------------------------

def fetch_tokenrouter_models(client, headers):
    response = client.get(
        f"{BASE_URL}/models",
        headers=headers,
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, dict):
        raise ValueError("Invalid TokenRouter models response.")

    models = data.get("data")

    if not isinstance(models, list):
        raise ValueError("TokenRouter response has no data array.")

    model_ids = []

    for model in models:
        if not isinstance(model, dict):
            continue

        model_id = str(model.get("id") or "").strip()

        if model_id:
            model_ids.append(model_id)

    return list(dict.fromkeys(model_ids))


# --------------------------------------------------
# Extract completion content
# --------------------------------------------------

def extract_content(data):
    if not isinstance(data, dict):
        return ""

    choices = data.get("choices")

    if not isinstance(choices, list) or not choices:
        return ""

    choice = choices[0]

    if not isinstance(choice, dict):
        return ""

    message = choice.get("message")

    if not isinstance(message, dict):
        return ""

    content = message.get("content")

    if isinstance(content, str):
        return content.strip()

    if isinstance(content, list):
        parts = []

        for item in content:
            if isinstance(item, dict):
                text = item.get("text")

                if isinstance(text, str):
                    parts.append(text)

        return "".join(parts).strip()

    return ""


# --------------------------------------------------
# Test one model
# --------------------------------------------------

def test_model(client, headers, model_id):
    response = client.post(
        f"{BASE_URL}/chat/completions",
        headers=headers,
        json={
            "model": model_id,
            "messages": [
                {
                    "role": "user",
                    "content": "Reply with exactly OK",
                }
            ],
            "max_tokens": MAX_TOKENS,
            "stream": False,
        },
    )

    if not response.is_success:
        return False

    try:
        data = response.json()
    except ValueError:
        return False

    return bool(extract_content(data))


# --------------------------------------------------
# Main
# --------------------------------------------------

def main():
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }

    existing_ids = load_existing_model_ids()

    # Start with a clean output file.
    SUCCESS_PATH.write_text("", encoding="utf-8")

    with httpx.Client(timeout=TIMEOUT) as client:

        # Get current models from TokenRouter.
        all_models = fetch_tokenrouter_models(
            client,
            headers,
        )

        # Exclude models already present in large_catalog.json.
        new_models = [
            model_id
            for model_id in all_models
            if model_id not in existing_ids
        ]

        successful = set()

        for model_id in new_models:

            try:
                if test_model(client, headers, model_id):

                    if model_id not in successful:
                        successful.add(model_id)

                        with SUCCESS_PATH.open(
                            "a",
                            encoding="utf-8",
                        ) as file:
                            file.write(model_id + "\n")

            except (httpx.HTTPError, ValueError, TypeError):
                pass

            finally:
                time.sleep(DELAY)


if __name__ == "__main__":
    main()

