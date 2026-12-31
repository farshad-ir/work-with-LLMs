import re
import os
from pathlib import Path
from threading import Lock

from app.config import get_env_value

_SHORT_LOG_LOCK = Lock()


def _get_gateway_log_path() -> Path:
    log_dir = Path(__file__).resolve().parent.parent / "logs"
    return log_dir / "gateway.log"


def log_gateway_event(
    event: str,
    consumer: str,
    source: str,
    model: str,
) -> None:
    enabled = get_env_value(
        "GATEWAY_SHORT_LOG_ENABLED"
    ).strip().lower()

    if enabled not in ("1", "true", "yes", "on"):
        return

    new_line = (
        f"{event[:10]:<10} "
        f"{consumer[:10]:<10} "
        f"{source[:15]:<15} "
        f"{model}"
    )

    log_path = _get_gateway_log_path()

    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)

        with _SHORT_LOG_LOCK:
            fd = os.open(
                str(log_path),
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o640,
            )

            with os.fdopen(fd, "a", encoding="utf-8") as file:
                file.write(new_line + "\n")

    except OSError:
        pass
        



def log_model_usage(
    consumer: str,
    model: str,
    provider: str,
    value: int | str,
    status_event: str | None = None,
) -> None:
    enabled = get_env_value(
        "GATEWAY_SHORT_LOG_ENABLED"
    ).strip().lower()

    if enabled not in ("1", "true", "yes", "on"):
        return

    model = str(model)
    provider = str(provider)

    if ":" in model:
        full_model = model
    elif provider not in ("", "scheduler", "db_saver"):
        full_model = f"{provider}:{model}"
    else:
        full_model = model

    event = str(value)
    source = provider

    if status_event is not None:
        saved = re.search(
            r"BATCH_SAVED\s+batch=BATCH-(\d+)",
            status_event,
        )
        not_saved = re.search(
            r"BATCH_NOT_SAVED\s+batch=BATCH-(\d+)",
            status_event,
        )
        status = re.search(
            r"MODEL_STATUS\s+batch=BATCH-(\d+)"
            r".*?status=([A-Z_]+)",
            status_event,
        )
        transition = re.search(
            r"([UCF])>([UCF])\s+([A-Z_]+)",
            status_event,
        )

        if saved:
            event = "SAVED"
            source = f"B-{saved.group(1)}"
        elif not_saved:
            event = "NOT-SAVED"
            source = f"B-{not_saved.group(1)}"
        elif status:
            batch_number, result = status.groups()
            event = (
                "RET-OK"
                if result == "TRANSLATED_OK"
                else f"RET-{result}"
            )
            source = f"B-{batch_number}"
        elif transition:
            before, after, reason = transition.groups()
            event = f"{before}>{after}-{reason}"
        else:
            event = str(status_event)[:10]

    else:
        if event == "provider_connection_error":
            event = "(WebErr)"
        elif event.isdigit():
            event = (
                f"({event})"
                if len(event) == 3 and event[0] in ("4", "5")
                else f"{int(event):,}"
            )
        elif event in ("TiOut", "WebErr"):
            event = f"({event})"
        elif event and not (
            event.startswith("(") and event.endswith(")")
        ):
            event = f"({event[:8]})"

    log_gateway_event(
        event=event,
        consumer=consumer,
        source=source,
        model=full_model,
    )


def trim_gateway_log(max_lines: int = 4000) -> None:
    log_path = _get_gateway_log_path()

    try:
        with _SHORT_LOG_LOCK:

            if not log_path.exists():
                return

            lines = log_path.read_text(
                encoding="utf-8"
            ).splitlines()

            lines = lines[-max_lines:]

            log_path.write_text(
                "\n".join(lines) + ("\n" if lines else ""),
                encoding="utf-8",
            )

    except OSError:
        pass
