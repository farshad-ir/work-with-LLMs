from pathlib import Path
import sys
import json
import time

# Add project root to Python import path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import httpx

from app.config import get_env_value, load_config


CATALOG_PATH = BASE_DIR / "data" / "large_catalog.json"
SUCCESS_PATH = BASE_DIR / "succ.txt"

TIMEOUT = 35.0
DELAY = 1.0
MAX_TOKENS = 8


def normalize_provider(name: str) -> str:
    name = str(name or "").strip().lower()

    aliases = {
        "nvidia_nim": "nvidia",
        "nvidia-nim": "nvidia",
        "tokenrouter": "token_router",
        "token-router": "token_router",
    }

    return aliases.get(name, name)


def load_catalog():
    if not CATALOG_PATH.exists():
        raise FileNotFoundError(CATALOG_PATH)

    with CATALOG_PATH.open("r", encoding="utf-8") as file:
        catalog = json.load(file)

    models = catalog.get("models", [])

    if not isinstance(models, list):
        raise ValueError("Invalid large_catalog.json: models must be a list.")

    return models


def build_headers(provider_config):
    auth = provider_config.get("authentication", {})
    mode = str(auth.get("mode", "bearer")).lower()

    key_name = provider_config.get("api_key_env", "API_KEY")
    api_key = get_env_value(key_name)

    headers = {"Content-Type": "application/json"}

    if mode == "none":
        return headers

    if not api_key:
        return None

    header_name = auth.get("header_name", "Authorization")

    if mode == "bearer":
        headers[header_name] = f"Bearer {api_key}"
    else:
        headers[header_name] = api_key

    return headers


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


def main():
    config = load_config()
    providers = config.get("providers", {})
    models = load_catalog()

    SUCCESS_PATH.write_text("", encoding="utf-8")

    provider_cache = {}

    for provider_name, provider_config in providers.items():
        normalized = normalize_provider(provider_name)

        if not isinstance(provider_config, dict):
            continue

        base_url = str(
            provider_config.get("base_url", "")
        ).rstrip("/")

        if not base_url:
            continue

        headers = build_headers(provider_config)

        if headers is None:
            continue

        provider_cache[normalized] = {
            "url": f"{base_url}/chat/completions",
            "headers": headers,
        }

    successful = set()

    with httpx.Client(timeout=TIMEOUT) as client:
        for model in models:

            if not isinstance(model, dict):
                continue

            provider = normalize_provider(model.get("provider"))
            model_id = str(model.get("id") or "").strip()

            if not provider or not model_id:
                continue

            provider_info = provider_cache.get(provider)

            if provider_info is None:
                continue

            model_key = str(
                model.get("key") or f"{provider}:{model_id}"
            )

            if model_key in successful:
                continue

            try:
                response = client.post(
                    provider_info["url"],
                    headers=provider_info["headers"],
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
                    continue

                try:
                    data = response.json()
                except ValueError:
                    continue

                if not extract_content(data):
                    continue

                successful.add(model_key)

                with SUCCESS_PATH.open("a", encoding="utf-8") as file:
                    file.write(f"{model_key}\n")

            except (httpx.HTTPError, ValueError, TypeError):
                continue

            finally:
                time.sleep(DELAY)


if __name__ == "__main__":
    main()

