import json
import time
import os
import threading
from app.gateway_logging import log_model_usage

import httpx

from app.config import get_env_value, load_config




from app.model_rotation import (
    select_next_model,
    record_request_result,
    _load_catalog,
    _load_state,
    _save_catalog,
    _save_state,
    _find_model,
    _ROTATION_LOCK,
    _initialize_model_fields,
)

from app.ultra_models import (
    ULTRA_INTERFACE,
    ULTRA_TRANSPORT_PROVIDER,
    is_ultra_model,
    normalize_ultra_model_id,
)



GATEWAY_LOG_ENABLED = True

FIXED_BOT_MODELS = {
    "bot1": "agnes:agnes-2.5-flash",
    "bot2": "nvidia:qwen/qwen4-35b-a3b",
    "bot3": "ultra:nvidia/nemotron-3.5-super-vl-120b-a12b",
    "bot4": "openrouter:nvidia/nemotron-3.5-super-vl:free",
    "bot5": "token_router:deepseek/deepseek-v4.1-flash-1214-free",
    "bot6": "llm7io:gemma4:31b",
}


_FIXED_BOT_MODELS_LOCK = threading.Lock()

def start_translation_bots() -> int:

    with _FIXED_BOT_MODELS_LOCK, _ROTATION_LOCK:
        catalog = _load_catalog()
        state = _load_state()

        current_models = state["current_model_by_consumer"]

        selected_models = {}

        # Validate all fixed models before changing assignments.
        for bot_id, model_key in FIXED_BOT_MODELS.items():
            model = _find_model(catalog, model_key)

            if model is None:
                raise RuntimeError(
                    f"Model {model_key} for {bot_id} "
                    "was not found in large_catalog.json."
                )

            selected_models[bot_id] = model

        target_model_keys = set(FIXED_BOT_MODELS.values())
        models_to_release = set()

        # Remove fixed target models from Fisher Pool.
        # These models must belong exclusively to their fixed bots.
        fisher_pool = state.setdefault("fisher_pool", [])

        state["fisher_pool"] = [
            model_key
            for model_key in fisher_pool
            if model_key not in target_model_keys
        ]

        # First pass:
        # Release previous assignments and remove displaced owners.
        for consumer_id, assigned_model in list(
            current_models.items()
        ):
            if not assigned_model:
                continue

            desired_model = FIXED_BOT_MODELS.get(consumer_id)

            # This consumer already owns its configured fixed model.
            if desired_model == assigned_model:
                continue

            # Release:
            # 1. Previous models of fixed bots.
            # 2. Fixed target models currently owned by other consumers.
            if (
                consumer_id in FIXED_BOT_MODELS
                or assigned_model in target_model_keys
            ):
                current_models[consumer_id] = None

                # A target model is not returned to untested:
                # it will immediately be assigned to its fixed bot.
                if assigned_model not in target_model_keys:
                    models_to_release.add(assigned_model)

        # Do not release a model if another consumer still owns it.
        still_owned = {
            model_key
            for model_key in current_models.values()
            if model_key
        }

        models_to_release -= still_owned

        # Return released models to the ordinary rotation.
        for model_key in models_to_release:
            model = _find_model(catalog, model_key)

            if model is None:
                continue

            _initialize_model_fields(model)
            model["test_status"] = "untested"
            model["failure_at"] = None

        # Second pass:
        # Assign the six fixed models to their configured bots.
        available_bots = []

        for bot_id, model_key in FIXED_BOT_MODELS.items():
            model = selected_models[bot_id]

            _initialize_model_fields(model)

            model["test_status"] = "in_progress"
            model["failure_at"] = None

            current_models[bot_id] = model_key
            available_bots.append(bot_id)

        # Save the catalog and ownership state together
        # while holding the rotation lock.
        _save_catalog(catalog)
        _save_state(state)

        time.sleep(1)

        return len(available_bots)




def _get_fixed_bot_model(consumer_id: str) -> dict:


    if consumer_id not in FIXED_BOT_MODELS:
        raise ValueError(
            f"No fixed model configured for {consumer_id}"
        )


    model_key = FIXED_BOT_MODELS[consumer_id]
    interface, separator, model_id = model_key.partition(":")

    if not separator or not interface or not model_id:
        raise ValueError(
            f"Invalid fixed model key: {model_key}"
        )

    if interface == ULTRA_INTERFACE:
        model_id = normalize_ultra_model_id(model_id)

        if not is_ultra_model(model_id):
            raise ValueError(
                f"Model is not registered as Ultra: {model_id}"
            )

        provider_name = ULTRA_TRANSPORT_PROVIDER
    else:
        provider_name = interface

    return {
        "key": model_key,
        "provider": provider_name,
        "id": model_id,
    }

def _get_model_from_key(model_key: str) -> dict:
    interface, separator, model_id = str(model_key).partition(":")

    if not separator or not interface or not model_id:
        raise ValueError(f"Invalid model key: {model_key}")

    if interface == ULTRA_INTERFACE:
        model_id = normalize_ultra_model_id(model_id)

        if not is_ultra_model(model_id):
            raise ValueError(
                f"Model is not registered as Ultra: {model_id}"
            )

        provider_name = ULTRA_TRANSPORT_PROVIDER
    else:
        provider_name = interface

    return {
        "key": model_key,
        "provider": provider_name,
        "id": model_id,
    }
    
def _gateway_log(message: str) -> None:
    if GATEWAY_LOG_ENABLED:
        print(message)






def _normalize_provider_name(name: str) -> str:
    name = str(name).strip().lower()

    aliases = {
        "nvidia_nim": "nvidia",
        "nvidia-nim": "nvidia",
        "tokenrouter": "token_router",
        "token-router": "token_router",
    }

    return aliases.get(name, name)



def _classify_mt5_error(exc: Exception) -> str:
    message = str(exc)

    # Preserve exact provider HTTP status codes.
    if message.startswith("Provider HTTP "):
        status_text = message.partition("Provider HTTP ")[2].partition(":")[0]
        try:
            status_code = int(status_text)
            if 400 <= status_code <= 599:
                return str(status_code)
        except (TypeError, ValueError):
            pass

    # Timeout.
    if isinstance(exc, httpx.TimeoutException):
        return "TiOut"

    # Temporary connection / network / proxy interruptions only.
    if isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.ReadError,
            httpx.WriteError,
            httpx.RemoteProtocolError,
            httpx.ProxyError,
        ),
    ):
        return "WebErr"

    # Provider configuration.
    if "disabled or not configured" in message:
        return "Config"

    # Model rejected by MT5.
    if "MT5_REJECTED_MODEL" in message:
        return "Model"

    # Invalid JSON returned by the provider.
    if isinstance(exc, json.JSONDecodeError):
        return "BadJSN"

    if "MT5_INVALID_TRANSLATION_JSON" in message:
        return "BADJSN"

    # Invalid response structure or part identifiers.
    if any(
        marker in message
        for marker in (
            "MT5_INVALID_TRANSLATION_FORMAT",
            "MT5_MISSING_PART_IDS",
            "MT5_PART_IDS_MISMATCH",
            "Invalid Chat Completions response",
            "Provider response has no message",
            "Provider response content is not text",
        )
    ):
        return "Format"

    return "Other"


def _record_result(
    model_key: str,
    input_chars: int,
    success: bool,
    output_chars: int = 0,
    error_type: str | None = None,
    error_message: str | None = None,
    consumer_id: str = "mt5",
    ends_model_test: bool = False,
) -> None:

    try:
        result = record_request_result(
            model_key=model_key,
            input_chars=input_chars,
            output_chars=output_chars,
            success=success,
            ends_model_test=ends_model_test,
            error_type=error_type,
            error_message=error_message,
            consumer_id=consumer_id,
        )

        provider_name, separator, model_name = (
            str(result["model_key"]).partition(":")
        )

        if not separator:
            model_name = str(result["model_key"])
            provider_name = ""

        # First, write the ordinary usage/error log line.
        value = (
            result["lifetime_chars"]
            if success
            else error_type or "MT5_ERR"
        )

        log_model_usage(
            consumer=consumer_id,
            model=model_name,
            provider=provider_name,
            value=value,
        )

        # Then, if this request finished the model test,
        # write its final status transition to the same log.
        if result.get("test_finished"):
            status_codes = {
                "untested": "U",
                "confirmed": "C",
                "failed": "F",
            }

            status_from = status_codes.get(
                result.get("status_from"),
                "?",
            )

            status_to = status_codes.get(
                result.get("status_to"),
                "?",
            )

            status_reason = result.get("status_reason") or "LOW"

            status_event = (
                f"{status_from}>{status_to} {status_reason}"
            )

            log_model_usage(
                consumer=consumer_id,
                model=model_name,
                provider=provider_name,
                value="",
                status_event=status_event,
            )

        _gateway_log(
            "[ROTATION] "
            f"model={result['model_key']} "
            f"success={result['success']} "
            f"chars={result['lifetime_chars']} "
            f"status={result['test_status']}"
        )

    except (RuntimeError, ValueError, OSError) as exc:
        _gateway_log(
            f"[ROTATION] Could not record result: {exc}"
        )


def consult_mt5(
    inquiry: dict,
    select_result: dict | None = None,
    consumer_id: str = "mt5",
    model_key: str | None = None,
) -> dict:

    question = inquiry["question"].strip()

    prompt = question

    if select_result is not None:
        data_text = json.dumps(
            select_result,
            ensure_ascii=False,
            separators=(",", ":"),
        )

        prompt = (
            f"{question}\n\n"
            "SQLite data:\n"
            f"{data_text}"
        )

    input_chars = len(prompt)
    transient_failures_by_model: dict[str, int] = {}
    requested_model_key = model_key
    
    while True:
        
        
        
        if requested_model_key is not None:
            selected_model = _get_model_from_key(
                requested_model_key
            )
        
        elif consumer_id in FIXED_BOT_MODELS:
            raise ValueError(
                f"{consumer_id}: model_key must be provided by caller."
            )
        
        else:
            selected_model = select_next_model(consumer_id)
        

        if selected_model is None:
            time.sleep(1)
            continue

        provider_name = _normalize_provider_name(
            selected_model.get("provider", "")
        )

        model_id = str(selected_model.get("id", ""))

        active_model_key = str(
            selected_model.get("key")
            or f"{provider_name}:{model_id}"
        )
        
        
        try:
            if active_model_key == "nvidia:nvidia/nemotron-3.5-content-safety":
                raise ValueError(
                    "MT5_REJECTED_MODEL: Model is not suitable for MT5."
                )

            config = load_config()
            providers = config.get("providers", {})

            provider = next(
                (
                    value
                    for name, value in providers.items()
                    if _normalize_provider_name(name) == provider_name
                ),
                {},
            )

            base_url = str(provider.get("base_url", "")).rstrip("/")

            key_name = provider.get("api_key_env", "")
            api_key = get_env_value(key_name) if key_name else ""

            if (
                not provider.get("enabled", False)
                or not base_url
                or not api_key
                or not model_id
            ):
                raise ValueError(
                    f"Provider '{provider_name}' "
                    "is disabled or not configured."
                )

            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }

            messages = inquiry.get("messages")

            if not isinstance(messages, list) or not messages:
                messages = [{"role": "user", "content": prompt}]

            request_body = {
                "model": model_id,
                "messages": messages,
                "stream": False,
            }

            response = httpx.post(
                f"{base_url}/chat/completions",
                json=request_body,
                headers=headers,
                timeout=httpx.Timeout(180.0, connect=15.0),
            )

            if response.status_code >= 400:
                raise RuntimeError(
                    f"Provider HTTP {response.status_code}: "
                    f"{response.text[:500]}"
                )

            provider_payload = response.json()
            choices = provider_payload.get("choices")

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
                raise ValueError("Provider response content is not text.")


            output_chars = len(answer)
            finish_reason = choices[0].get("finish_reason")
            usage = provider_payload.get("usage")

            _record_result(
                model_key=active_model_key,
                input_chars=input_chars,
                success=True,
                output_chars=output_chars,
                consumer_id=consumer_id,
            )

            transient_failures_by_model.pop(active_model_key, None)

            return {
                "success": True,
                "model_key": active_model_key,
                "answer": answer,
                "finish_reason": finish_reason,
                "usage": usage,
            }

        except Exception as exc:
            error_type = _classify_mt5_error(exc)
            is_transient = error_type in {"TiOut", "WebErr"}

            if is_transient:
                transient_failures_by_model[active_model_key] = (
                    transient_failures_by_model.get(active_model_key, 0) + 1
                )
                transient_attempt = transient_failures_by_model[active_model_key]
            else:
                transient_attempt = 1

            ends_model_test = (
                not is_transient or transient_attempt >= 3
            )

            _gateway_log(
                "[ROTATION] "
                f"model={active_model_key} "
                f"error={error_type} "
                f"transient_attempt={transient_attempt} "
                f"success=False "
                f"ends_model_test={ends_model_test}"
            )

            _record_result(
                model_key=active_model_key,
                input_chars=input_chars,
                success=False,
                error_type=error_type,
                error_message=str(exc)[:500],
                consumer_id=consumer_id,
                ends_model_test=ends_model_test,
            )

            if consumer_id in FIXED_BOT_MODELS:
                if not is_transient or transient_attempt >= 3:
                    raise RuntimeError(
                        f"Translation bot request failed "
                        f"({error_type}): {exc}"
                    ) from exc

            time.sleep(1)


