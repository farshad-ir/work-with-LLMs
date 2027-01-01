from __future__ import annotations
import os
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from functools import wraps
from threading import RLock
from app.config import load_config


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

CATALOG_PATH = DATA_DIR / "large_catalog.json"
ROTATION_STATE_PATH = DATA_DIR / "rotation_state.json"

# Kept for backward compatibility but no longer authoritative.
PROVIDER_ORDER = [
    "openrouter",
    "nvidia",
    "token_router",
]

ROTATION_GROUP_ORDER = [
    "openrouter",
    "nvidia",
    "token_router",
    "confirmed_models",
]

DEFAULT_TEST_INPUT_CHAR_LIMIT = 5_750_000
CONFIRMED_MODEL_ENTRY_CHARS = 2_000
CONFIRMED_MODEL_CHAR_LIMIT = 5_750_000


_ROTATION_LOCK = RLock()


def _rotation_locked(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with _ROTATION_LOCK:
            return func(*args, **kwargs)

    return wrapper

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default

    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temporary_path = path.with_suffix(path.suffix + ".tmp")

    with temporary_path.open("w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")

    temporary_path.replace(path)


def _load_catalog() -> dict[str, Any]:
    catalog = _read_json(CATALOG_PATH, {"models": []})

    if not isinstance(catalog, dict):
        catalog = {"models": []}

    if not isinstance(catalog.get("models"), list):
        catalog["models"] = []

    return catalog


def _save_catalog(catalog: dict[str, Any]) -> None:
    _write_json(CATALOG_PATH, catalog)


def _load_state() -> dict[str, Any]:
    state = _read_json(
        ROTATION_STATE_PATH,
        {
            "next_provider_index": 0,
            "finished": False,
            "test_input_char_limit": DEFAULT_TEST_INPUT_CHAR_LIMIT,
        },
    )

    if not isinstance(state, dict):
        state = {}

    state.setdefault("next_rotation_group_index", 0)
    state.setdefault("next_rotation_group", None)

    state.setdefault("current_model_by_consumer", {})
    state.setdefault("confirmed_model_by_consumer", {})
    state.setdefault("confirmed_model_index_by_consumer", {})

    state.setdefault("fisher_pool", [])

    
    state.setdefault("next_provider_index", 0)
    state.setdefault("finished", False)
    state.setdefault(
        "test_input_char_limit",
        DEFAULT_TEST_INPUT_CHAR_LIMIT,
    )
    state.setdefault("round_number", 1)
    state.setdefault("round_total", 0)
    state.setdefault("round_completed", 0)

    return state


def _save_state(state: dict[str, Any]) -> None:
    _write_json(ROTATION_STATE_PATH, state)

@_rotation_locked
def get_fisher_pool_size() -> int:
    """Return the current Fisher pool size safely."""

    state = _load_state()
    pool = state.get("fisher_pool", [])

    if not isinstance(pool, list):
        return 0

    return len(pool)
    
@_rotation_locked
def add_model_to_fisher_pool(
    model_key: str,
    consumer_id: str = "fisher",
) -> bool:
    """Atomically release a validated Fisher model into the pool."""

    catalog = _load_catalog()
    state = _load_state()

    pool = state.setdefault("fisher_pool", [])

    if not isinstance(pool, list):
        pool = []
        state["fisher_pool"] = pool

    if model_key in pool:
        return True

    if len(pool) >= 3:
        return False

    if state["current_model_by_consumer"].get(consumer_id) != model_key:
        return False

    model = _find_model(catalog, model_key)

    if model is None:
        return False

    _initialize_model_fields(model)

    if model.get("test_status") not in {
        "in_progress",
        "confirmed_in_progress",
    }:
        return False

    model["test_status"] = "fisher_pool"
    model["failure_at"] = None

    pool.append(model_key)
    state["current_model_by_consumer"][consumer_id] = None

    _save_catalog(catalog)
    _save_state(state)

    return True


@_rotation_locked
def transfer_fisher_model_to_bot(
    bot_id: str,
) -> dict[str, Any] | None:
    """Atomically transfer one pooled model to a destination bot."""

    if not str(bot_id).startswith("bot"):
        raise ValueError("Invalid destination bot ID.")

    catalog = _load_catalog()
    state = _load_state()

    pool = state.setdefault("fisher_pool", [])

    if not isinstance(pool, list) or not pool:
        return None

    if len(pool) > 3:
        raise RuntimeError("Fisher pool exceeds its maximum capacity.")

    current_models = state["current_model_by_consumer"]

    if current_models.get(bot_id):
        return None

    model_key = pool[0]
    model = _find_model(catalog, model_key)

    if model is None:
        raise RuntimeError(
            f"Fisher pool model not found: {model_key}"
        )

    _initialize_model_fields(model)

    if model.get("test_status") != "fisher_pool":
        raise RuntimeError(
            f"Invalid Fisher pool status: {model_key}"
        )

    pool.pop(0)

    model["test_status"] = "in_progress"
    model["last_tested_at"] = _now()
    model["failure_at"] = None

    current_models[bot_id] = model_key
    state["finished"] = False

    _save_catalog(catalog)
    _save_state(state)

    return model
    
def _get_dynamic_provider_order() -> list[str]:
    """Return the ordered list of enabled providers from config.json.

    Providers are iterated in their configuration order, filtered by
    enabled == True, normalized via _provider_key(), and deduplicated.
    """
    config = load_config()
    providers = config.get("providers", {})
    ordered: list[str] = []
    seen: set[str] = set()

    for name, provider_config in providers.items():
        if not isinstance(provider_config, dict):
            continue
        if provider_config.get("enabled") is not True:
            continue
        normalized = _provider_key(name)
        if normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(normalized)

    return ordered


def _get_rotation_groups() -> list[str]:
    """Build the complete rotation group list dynamically.

    Order: enabled providers in config order, then confirmed_models.
    """
    providers = _get_dynamic_provider_order()
    return providers + ["confirmed_models"]


def _get_group_code(group: str) -> str:
    """Safe group code lookup for logging.

    Returns the static GROUP_CODE for known groups, a deterministic
    generic code for unknown providers, and CFM for confirmed_models.
    """
    if group == "confirmed_models":
        return "CFM"
    if group in GROUP_CODE:
        return GROUP_CODE[group]
    # Deterministic generic code from first 3 letters (uppercase).
    return group[:3].upper()


# ------------------------------------------------------------------
# Rotation event logger
# ------------------------------------------------------------------

GROUP_CODE = {
    "openrouter": "OPR",
    "nvidia": "NVD",
    "token_router": "TKR",
    "confirmed_models": "CFM",
}


def _log_event(event_code: str, group_code: str, detail: str) -> None:
    """Append one rotation event without affecting selection."""

    if os.getenv("ROTATION_LOG_ENABLED", "false").lower() not in (
        "1", "true", "yes", "on"
    ):
        return

    try:
        log_path = DATA_DIR / "rotation.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%H:%M:%S")
        line = (
            f"{timestamp} | {event_code} | "
            f"{group_code} | {detail}\n"
        )

        with log_path.open("a", encoding="utf-8") as file:
            file.write(line)

    except Exception:
        pass


def _provider_key(provider: str) -> str:
    aliases = {
        "nvidia_nim": "nvidia",
        "nvidia-nim": "nvidia",
        "tokenrouter": "token_router",
        "token-router": "token_router",
    }

    normalized = provider.strip().lower()
    return aliases.get(normalized, normalized)


def _model_key(model: dict[str, Any]) -> str:
    existing_key = model.get("key")

    if existing_key:
        return str(existing_key)

    provider = _provider_key(str(model.get("provider", "")))
    model_id = str(model.get("id", ""))

    return f"{provider}:{model_id}"


def _initialize_model_fields(model: dict[str, Any]) -> None:
    model.setdefault("lifetime_chars", None)
    model.setdefault("successful_requests", 0)
    model.setdefault("failed_requests", 0)
    model.setdefault("output_chars", 0)
    model.setdefault("test_status", "untested")
    model.setdefault("last_tested_at", None)
    model.setdefault("last_error_type", None)
    model.setdefault("last_error_message", None)
    model.setdefault("failure_at", None)



def _find_model(
    catalog: dict[str, Any],
    model_key: str,
) -> dict[str, Any] | None:
    for model in catalog["models"]:
        if _model_key(model) == model_key:
            return model

    return None


def _confirmed_models(catalog):
    confirmed = []

    for model in catalog["models"]:
        _initialize_model_fields(model)

        if model.get("test_status") == "confirmed":
            confirmed.append(model)

    return confirmed


def _provider_has_untested_model(
    catalog: dict[str, Any],
    provider: str,
) -> bool:
    provider = _provider_key(provider)

    for model in catalog["models"]:
        _initialize_model_fields(model)

        if _provider_key(str(model.get("provider", ""))) != provider:
            continue

        if model.get("test_status") == "untested":
            return True

    return False

def _apply_nvidia_confirmed_fallback(
    catalog: dict[str, Any],
) -> int:
    """Mark NVIDIA models as confirmed when none is confirmed."""

    nvidia_models = [
        model
        for model in catalog["models"]
        if _provider_key(str(model.get("provider", ""))) == "nvidia"
    ]

    if any(
        model.get("test_status") == "confirmed"
        for model in nvidia_models
    ):
        return 0

    updated = 0

    for model in nvidia_models:
        if model.get("test_status") in {
            "in_progress",
            "confirmed_in_progress",
        }:
            continue

        model["test_status"] = "confirmed"
        model["failure_at"] = None
        updated += 1

    return updated




def _select_confirmed_model(
    catalog: dict[str, Any],
    state: dict[str, Any],
    consumer_id: str,
) -> dict[str, Any] | None:
    """
    Start the next confirmed-model turn for a specific consumer.
    """
    confirmed = _confirmed_models(catalog)

    confirmed_keys = state["confirmed_model_by_consumer"]
    confirmed_indexes = state["confirmed_model_index_by_consumer"]
    current_models = state["current_model_by_consumer"]

    if not confirmed:
        confirmed_keys[consumer_id] = None
        confirmed_indexes[consumer_id] = 0
        _save_catalog(catalog)
        _save_state(state)
        return None

    previous_key = confirmed_keys.get(consumer_id)
    previous_index = int(confirmed_indexes.get(consumer_id) or 0)

    start_index = previous_index % len(confirmed)

    if previous_key:
        matching_index = next(
            (
                index
                for index, model in enumerate(confirmed)
                if _model_key(model) == str(previous_key)
            ),
            None,
        )

        if matching_index is not None:
            start_index = (matching_index + 1) % len(confirmed)

    model = confirmed[start_index]
    model_key = _model_key(model)

    model["key"] = model_key
    model["lifetime_chars"] = 0
    model["test_status"] = "confirmed_in_progress"
    model["last_tested_at"] = _now()
    model["last_error_type"] = None
    model["last_error_message"] = None

    current_models[consumer_id] = model_key
    confirmed_keys[consumer_id] = model_key
    confirmed_indexes[consumer_id] = start_index

    state["finished"] = False

    _save_catalog(catalog)
    _save_state(state)

    return model




def _advance_rotation_group(
    state: dict[str, Any],
    selected_group: str,
    consumer_id: str,
) -> None:
    groups = _get_rotation_groups()
    group_count = len(groups)

    if group_count == 0:
        state["next_rotation_group_index"] = 0
        state["next_rotation_group"] = None
        return

    # Prefer the authoritative group-name pointer.
    try:
        selected_index = groups.index(selected_group)
    except ValueError:
        # Fall back to numeric index if group name is stale.
        selected_index = int(state.get("next_rotation_group_index", 0)) % group_count

    state["next_rotation_group_index"] = (selected_index + 1) % group_count
    state["next_rotation_group"] = groups[state["next_rotation_group_index"]]



def _select_ordinary_model(
    catalog: dict[str, Any],
    state: dict[str, Any],
    provider: str,
    provider_index: int,
    consumer_id: str,
) -> dict[str, Any] | None:
    """Select the first untested model for a provider."""
    for model in catalog["models"]:
        _initialize_model_fields(model)

        if _provider_key(str(model.get("provider", ""))) != provider:
            continue

        if model.get("test_status") != "untested":
            continue

        model_key = _model_key(model)
        model["key"] = model_key
        model["test_status"] = "in_progress"
        model["last_tested_at"] = _now()

        state["current_model_by_consumer"][consumer_id] = model_key

        # Keep next_provider_index in sync.
        groups = _get_rotation_groups()
        state["next_provider_index"] = (
            provider_index + 1
        ) % max(1, len(groups) - 1)

        state["finished"] = False

        old_pointer = int(
            state.get("next_rotation_group_index", 0)
        )

        _advance_rotation_group(state, provider, consumer_id)

        new_pointer = int(
            state.get("next_rotation_group_index", 0)
        )

        if old_pointer != new_pointer:
            _log_event(
                "PTR",
                _get_group_code(provider),
                f"{old_pointer}>{new_pointer}",
            )

        _save_catalog(catalog)
        _save_state(state)

        _log_event("SEL", _get_group_code(provider), model_key)

        return model

    return None


@_rotation_locked
def select_next_model(consumer_id: str) -> dict[str, Any] | None:
    """
    Select the next model according to dynamic rotation order.

    The order is derived from config.json enabled providers, then
    confirmed_models. Empty groups are skipped safely.
    """
    catalog = _load_catalog()
    

    state = _load_state()
    models = catalog["models"]

    if not models:
        state["current_model_by_consumer"][consumer_id] = None
        state["finished"] = True
        _save_state(state)
        return None

    for model in models:
        _initialize_model_fields(model)

    if int(state.get("round_total", 0)) <= 0:
        state["round_total"] = len(models)
        state["round_completed"] = sum(
            1
            for model in models
            if model.get("test_status") in {"confirmed", "failed"}
        )
        _save_state(state)
        
    current_key = state["current_model_by_consumer"].get(consumer_id)
    
    if current_key:
        current_model = _find_model(catalog, str(current_key))
    
        if current_model is not None and current_model.get(
            "test_status"
        ) in {"in_progress", "confirmed_in_progress"}:
            return current_model
    
        state["current_model_by_consumer"][consumer_id] = None


    # Preserve the ordinary failed-model retry behavior.
    #
    # Retry failed ordinary models only after all ordinary providers
    # have no untested models. Confirmed models are not failed out of
    # their group by ordinary retry handling.
    groups = _get_rotation_groups()
    provider_groups = groups[:-1]  # all except confirmed_models

    # Resolve rotation pointer: prefer group name, fall back to index.
    next_group_name = state.get("next_rotation_group")
    start_group = 0
    group_count = len(groups)
    
    if next_group_name and next_group_name in groups:
        try:
            start_group = groups.index(next_group_name)
        except ValueError:
            start_group = int(state.get("next_rotation_group_index", 0)) % group_count
    else:
        start_group = int(state.get("next_rotation_group_index", 0)) % group_count

    # Start a new round before selecting confirmed models.
    # This happens only when all ordinary providers have no untested models.
    
    ordinary_models_exhausted = not any(
        _provider_has_untested_model(catalog, provider)
        for provider in provider_groups
    )

    if ordinary_models_exhausted:
        failed_models = [
            model
            for model in catalog["models"]
            if model.get("test_status") == "failed"
            and _provider_key(str(model.get("provider", ""))) in provider_groups
        ]

        if failed_models:
            for model in failed_models:
                model["test_status"] = "untested"
                model["failure_at"] = None
            
            _apply_nvidia_confirmed_fallback(catalog)
            
            state["round_number"] = int(state.get("round_number", 1)) + 1
            state["round_total"] = len(failed_models)
            state["round_completed"] = 0
            state["current_model_by_consumer"][consumer_id] = None
            state["finished"] = False
            state["next_rotation_group_index"] = 0
            state["next_rotation_group"] = groups[0] if groups else None
            state["next_provider_index"] = 0

            _save_catalog(catalog)
            _save_state(state)

            _log_event(
                "RST",
                "ALL",
                f"ROUND={state['round_number']} "
                f"RETRY_MODELS={len(failed_models)}",
            )
            
            return select_next_model(consumer_id)

    
    # Examine at most one complete rotation. Empty groups are skipped.
    for offset in range(group_count):
        group_index = (start_group + offset) % group_count
        group = groups[group_index]

        if group == "confirmed_models":

            confirmed = _confirmed_models(catalog)

            if not confirmed:
                _log_event("SKP", "CFM", "NO_CONFIRMED_MODELS")
                continue

            model = _select_confirmed_model(catalog, state, consumer_id)


            if model is not None:
                _log_event("SEL", "CFM", model["key"])

                old_pointer = group_index

                _advance_rotation_group(state, "confirmed_models", consumer_id)

                new_pointer = int(
                    state.get("next_rotation_group_index", 0)
                )

                if old_pointer != new_pointer:
                    _log_event(
                        "PTR",
                        "CFM",
                        f"{old_pointer}>{new_pointer}",
                    )

                _save_state(state)
                return model


            continue

        provider = group

        if not _provider_has_untested_model(catalog, provider):
            _log_event(
                "SKP",
                _get_group_code(provider),
                "NO_UNTESTED_MODELS",
            )
            continue

        # For provider_index, use dynamic index within enabled providers.
        try:
            provider_index = provider_groups.index(provider)
        except ValueError:
            provider_index = 0

        model = _select_ordinary_model(
            catalog,
            state,
            provider,
            provider_index,
            consumer_id,
        )

        if model is not None:
            return model

    
    state["current_model_by_consumer"][consumer_id] = None
    state["finished"] = True

    _save_catalog(catalog)
    _save_state(state)
    
    _log_event("END", "ALL", "NO_MODEL_SELECTED")
    
    return None


@_rotation_locked
def record_request_result(
    model_key: str,
    input_chars: int,
    output_chars: int = 0,
    success: bool = False,
    ends_model_test: bool = False,
    error_type: str | None = None,
    error_message: str | None = None,
    *,
    consumer_id: str,
) -> dict[str, Any]:

    catalog = _load_catalog()
    state = _load_state()

    result_key = str(model_key)
    model = _find_model(catalog, result_key)

    if model is None:
        raise RuntimeError(
            f"Result model '{result_key}' was not found in the catalog."
        )

    _initialize_model_fields(model)

    previous_status = model.get("test_status")
    is_fixed_assignment = consumer_id[:3] == "bot"
    
    was_confirmed_turn = previous_status == "confirmed_in_progress"

    status_from = None
    status_to = None
    status_reason = None

    input_chars = max(0, int(input_chars))
    output_chars = max(0, int(output_chars))

    if success:
        previous_chars = model.get("lifetime_chars") or 0

        model["lifetime_chars"] = int(previous_chars) + input_chars
        model["output_chars"] += output_chars
        model["successful_requests"] += 1
        model["last_tested_at"] = _now()
        model["last_error_type"] = None
        model["last_error_message"] = None

    else:
        model["failed_requests"] += 1
        model["last_tested_at"] = _now()
        model["last_error_type"] = error_type
        model["last_error_message"] = error_message

    if was_confirmed_turn:
        test_limit = CONFIRMED_MODEL_CHAR_LIMIT
    else:
        test_limit = int(
            state.get(
                "test_input_char_limit",
                DEFAULT_TEST_INPUT_CHAR_LIMIT,
            )
        )

    reached_limit = (
        int(model.get("lifetime_chars") or 0) >= test_limit
    )

    
    test_finished = ends_model_test or reached_limit
    
    if is_fixed_assignment:
        # Fixed bot models must remain reserved.
        # Reset the usage counter when its limit is reached.
        if reached_limit:
            model["lifetime_chars"] = 0
    
        model["test_status"] = "in_progress"
        model["failure_at"] = None
    
        test_finished = False
        status_from = None
        status_to = None
        status_reason = None
    
    else:
        if test_finished:
    
            status_from = {
                "in_progress": "untested",
                "confirmed_in_progress": "confirmed",
            }.get(previous_status, previous_status)
    
            if (
                int(model.get("lifetime_chars") or 0)
                >= CONFIRMED_MODEL_ENTRY_CHARS
            ):
                model["test_status"] = "confirmed"
                model["failure_at"] = None
    
                status_to = "confirmed"
                status_reason = "OK"
    
            else:
                model["test_status"] = "failed"
                model["failure_at"] = _now()
    
                status_to = "failed"
                status_reason = error_type or "LOW"
    
            if (
                state["current_model_by_consumer"].get(consumer_id)
                == result_key
            ):
                state["current_model_by_consumer"][consumer_id] = None





    terminal_statuses = {"confirmed", "failed"}

    if (
        not was_confirmed_turn
        and previous_status not in terminal_statuses
        and model.get("test_status") in terminal_statuses
    ):
        state["round_completed"] = int(
            state.get("round_completed", 0)
        ) + 1

    _save_catalog(catalog)
    _save_state(state)

    return {
        "model_key": result_key,
        "success": bool(success),
        "test_finished": bool(test_finished),
        "status_from": status_from,
        "status_to": status_to,
        "status_reason": status_reason,
        "lifetime_chars": model.get("lifetime_chars"),
        "successful_requests": model.get("successful_requests", 0),
        "failed_requests": model.get("failed_requests", 0),
        "output_chars": model.get("output_chars", 0),
        "test_status": model.get("test_status"),
        "current_model_key": state["current_model_by_consumer"].get(
            consumer_id
        ),
        "finished": state.get("finished", False),
    }


@_rotation_locked
def get_rotation_status() -> dict[str, Any]:
    catalog = _load_catalog()
    state = _load_state()
    models = catalog["models"]

    total = len(models)
    tested = 0
    failed = 0
    untested = 0
    in_progress = 0
    confirmed_count = 0
    confirmed_in_progress = 0

    for model in models:
        _initialize_model_fields(model)
        status = model.get("test_status")

        if status == "confirmed":
            confirmed_count += 1

        if status == "failed":
            failed += 1
        elif status == "in_progress":
            in_progress += 1
        elif status == "confirmed_in_progress":
            confirmed_in_progress += 1
        elif status == "confirmed":
            tested += 1
        elif status == "untested":
            untested += 1
        else:
            untested += 1

    round_number = int(state.get("round_number", 1))
    round_total = int(state.get("round_total", total))
    round_completed = int(state.get("round_completed", 0))

    groups = _get_rotation_groups()
    group_count = len(groups)
    next_group_index = (
        int(state.get("next_rotation_group_index", 0)) % group_count
        if group_count
        else 0
    )

    return {
        "round_number": round_number,
        "round_total": round_total,
        "round_completed": round_completed,
        "total": total,
        "tested": tested,
        "failed": failed,
        "untested": untested,
        "in_progress": in_progress,
        "confirmed_count": confirmed_count,
        "confirmed_in_progress": confirmed_in_progress,
        
        "current_model_by_consumer": state["current_model_by_consumer"],
        "confirmed_model_by_consumer": state["confirmed_model_by_consumer"],
        "confirmed_model_index_by_consumer": state["confirmed_model_index_by_consumer"],
        
        "next_rotation_group_index": next_group_index,
        "next_rotation_group": (
            groups[next_group_index]
            if group_count
            else None
        ),
        "finished": bool(state.get("finished", False)),
        "test_input_char_limit": int(
            state.get(
                "test_input_char_limit",
                DEFAULT_TEST_INPUT_CHAR_LIMIT,
            )
        ),
        "confirmed_entry_char_limit": CONFIRMED_MODEL_ENTRY_CHARS,
        "confirmed_turn_char_limit": CONFIRMED_MODEL_CHAR_LIMIT,
    }

@_rotation_locked
def set_test_input_char_limit(limit: int) -> dict[str, Any]:
    """Set the ordinary per-model successful-input character limit."""
    limit = int(limit)

    if limit <= 0:
        raise ValueError(
            "The character limit must be greater than zero."
        )

    state = _load_state()
    state["test_input_char_limit"] = limit
    _save_state(state)

    return get_rotation_status()
