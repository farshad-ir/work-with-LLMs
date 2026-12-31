from __future__ import annotations


import json
import re
import time
import threading

import httpx

from app.config import get_env_value, load_config

from app.model_rotation import (
    select_next_model,
    record_request_result,
    add_model_to_fisher_pool,
    get_fisher_pool_size,
)
from app.ultra_models import (
    ULTRA_INTERFACE,
    ULTRA_TRANSPORT_PROVIDER,
    is_ultra_model,
    normalize_ultra_model_id,
)
from app.gateway_logging import log_gateway_event

FISHER_CONSUMER_ID = "fisher"
FISHER_MAX_TIMEOUT_RETRIES = 5


def _normalize_provider(name: str) -> str:
    name = str(name).strip().lower()

    aliases = {
        "nvidia_nim": "nvidia",
        "nvidia-nim": "nvidia",
        "tokenrouter": "token_router",
        "token-router": "token_router",
    }

    return aliases.get(name, name)


def _get_model_connection(model: dict) -> tuple[str, str, str, str]:
    model_key = str(model.get("key", ""))
    interface, separator, model_id = model_key.partition(":")

    if not separator or not interface or not model_id:
        raise ValueError(f"Invalid model key: {model_key}")

    if interface == ULTRA_INTERFACE:
        model_id = normalize_ultra_model_id(model_id)

        if not is_ultra_model(model_id):
            raise ValueError(f"Invalid Ultra model: {model_id}")

        provider_name = ULTRA_TRANSPORT_PROVIDER
    else:
        provider_name = interface

    provider_name = _normalize_provider(provider_name)

    config = load_config()
    providers = config.get("providers", {})

    provider = next(
        (
            value
            for name, value in providers.items()
            if _normalize_provider(name) == provider_name
        ),
        {},
    )

    base_url = str(provider.get("base_url", "")).rstrip("/")
    key_name = provider.get("api_key_env", "")
    api_key = get_env_value(key_name) if key_name else ""

    if (
        provider.get("enabled") is not True
        or not base_url
        or not api_key
    ):
        raise RuntimeError(
            f"Provider '{provider_name}' is disabled or not configured."
        )

    return model_key, model_id, base_url, api_key


def _extract_translation(
    answer: str,
    expected_part_id: int,
) -> str:

    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Empty model response.")

    status_matches = re.findall(
        r"(?m)^TRANSLATION_STATUS:\s*([A-Z_]+)\s*$",
        answer,
    )

    if not status_matches or status_matches[-1] != "TRANSLATED_OK":
        raise ValueError("Invalid translation status.")

    json_text = re.sub(
        r"(?m)^[ \t]*TRANSLATION_STATUS:\s*[A-Z_]+[ \t]*$",
        "",
        answer,
    ).strip()

    try:
        data = json.loads(json_text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("Invalid translation JSON.") from exc

    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("Expected exactly one translated segment.")

    item = data[0]

    if not isinstance(item, dict):
        raise ValueError("Invalid translation item.")

    part_id = item.get("id")
    translation = item.get("translation")

    if (
        not isinstance(part_id, int)
        or isinstance(part_id, bool)
        or part_id != expected_part_id
    ):
        raise ValueError("Translation part ID mismatch.")

    if not isinstance(translation, str) or not translation.strip():
        raise ValueError("Empty translation.")

    return translation.strip()



def _send_request(
    model_id: str,
    base_url: str,
    api_key: str,
    prompt: str,
    timeout_seconds: float = 180.0,
) -> str:

    response = httpx.post(
        f"{base_url}/chat/completions",
        json={
            "model": model_id,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                }
            ],
            "stream": False,
        },
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        timeout=httpx.Timeout(
            timeout_seconds,
            connect=min(15.0, timeout_seconds),
        ),
    )

    if response.status_code >= 400:
        raise RuntimeError(
            f"Provider HTTP {response.status_code}: "
            f"{response.text[:500]}"
        )

    payload = response.json()
    choices = payload.get("choices")

    if (
        not isinstance(choices, list)
        or not choices
        or not isinstance(choices[0], dict)
    ):
        raise ValueError("Invalid Chat Completions response.")

    message = choices[0].get("message")

    if not isinstance(message, dict):
        raise ValueError("Provider response has no message.")

    answer = message.get("content")

    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Provider returned empty content.")

    return answer


def _record_result(
    model_key: str,
    input_chars: int,
    success: bool,
    output_chars: int = 0,
    error_type: str | None = None,
    error_message: str | None = None,
    ends_model_test: bool = False,
) -> None:

    record_request_result(
        model_key=model_key,
        input_chars=input_chars,
        output_chars=output_chars,
        success=success,
        ends_model_test=ends_model_test,
        error_type=error_type,
        error_message=error_message,
        consumer_id=FISHER_CONSUMER_ID,
    )



def translate_fisher_segment(
    segment: dict,
    glossary: dict | None,
    storage_queue,
    prompt_builder,
    stop_event: threading.Event | None = None,
    batch_id: str = "fisher",
    batch_label: str = "Fisher",
) -> bool:

    part_id = int(segment["part_id"])
    source_text = str(segment["source_text"])

    if not source_text.strip():
        raise ValueError("Fisher source segment is empty.")

    prompt = prompt_builder(
        [segment],
        glossary=glossary,
    )

    input_chars = len(prompt)

    speed_test_prompt = (
        "Hi! Could you help me translate something?"
    )

    segment_saved = False
    
    while True:

        if stop_event is not None and stop_event.is_set():
            print("[FISHER] Stop signal received.")
            return segment_saved
        
        # Wait while the Fisher pool is full.
        if get_fisher_pool_size() >= 3:
            time.sleep(2)
            continue
    
        model = select_next_model(FISHER_CONSUMER_ID)

        if model is None:
            time.sleep(2)
            continue

        model_key = str(model["key"])
        model_added_to_pool = False
        try:
            (
                _,
                model_id,
                base_url,
                api_key,
            ) = _get_model_connection(model)

            # Phase 1: Test response speed.
            started_at = time.monotonic()

            speed_answer = _send_request(
                model_id=model_id,
                base_url=base_url,
                api_key=api_key,
                prompt=speed_test_prompt,
                timeout_seconds=20.0,
            )

            response_time = time.monotonic() - started_at

            if response_time >= 20.0:
                raise TimeoutError(
                    f"Speed test exceeded 20 seconds: "
                    f"{response_time:.2f}s"
                )

            print(
                "[FISHER] Fast response accepted "
                f"model={model_key} "
                f"time={response_time:.2f}s"
            )

            # Phase 2: Send the real translation.
            answer = _send_request(
                model_id=model_id,
                base_url=base_url,
                api_key=api_key,
                prompt=prompt,
            )

            translated_text = _extract_translation(
                answer,
                expected_part_id=part_id,
            )

            _record_result(
                model_key=model_key,
                input_chars=input_chars,
                output_chars=len(answer),
                success=True,
            )

            if not add_model_to_fisher_pool(
                model_key=model_key,
                consumer_id=FISHER_CONSUMER_ID,
            ):
                raise RuntimeError(
                    f"Could not add model to Fisher pool: {model_key}"
                )

            model_added_to_pool = True
            

            log_gateway_event(
                event="ARRIVED",
                consumer="fisher",
                source="pool",
                model=model_key,
            )
            
            if not segment_saved:
                storage_queue.put({
                    "type": "save",
                    "batch_id": batch_id,
                    "batch_label": batch_label,
                    "bot_id": FISHER_CONSUMER_ID,
                    "model_key": model_key,
                    "translations": [
                        (part_id, translated_text)
                    ],
                })
            
                segment_saved = True
            
            print(
                "[FISHER] Model accepted into pool "
                f"part={part_id} model={model_key} "
                f"pool_size={get_fisher_pool_size()}"
            )
            
            continue

        except Exception as exc:
            if model_added_to_pool:
                print(
                    "[FISHER] Model is already in pool; "
                    "post-pool error will not mark it as failed. "
                    f"model={model_key} error={exc}"
                )
                continue
            error_type = (
                "Slow"
                if isinstance(exc, (httpx.TimeoutException, TimeoutError))
                else (
                    "Format"
                    if isinstance(exc, ValueError)
                    else "Other"
                )
            )

            print(
                "[FISHER] Model rejected "
                f"model={model_key} "
                f"error={error_type}: {exc}"
            )

            _record_result(
                model_key=model_key,
                input_chars=input_chars,
                success=False,
                error_type=error_type,
                error_message=str(exc)[:500],
                ends_model_test=True,
            )


def start_fisher_service(
    segment: dict,
    glossary: dict | None,
    storage_queue,
    prompt_builder,
    stop_event: threading.Event | None = None,
) -> threading.Thread:

    worker = threading.Thread(
        target=translate_fisher_segment,
        args=(
            segment,
            glossary,
            storage_queue,
            prompt_builder,
            stop_event,
        ),
        name="translation-fisher",
        daemon=False,
    )

    worker.start()
    return worker
