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

    log_path = _get_gateway_log_path()

    first = value
    second = consumer
    third = provider
    fourth = model

    if status_event is not None:

        saved_match = re.search(
            r"BATCH_SAVED\s+batch=BATCH-(\d+)",
            status_event,
        )

        not_saved_match = re.search(
            r"BATCH_NOT_SAVED\s+batch=BATCH-(\d+)",
            status_event,
        )

        status_match = re.search(
            r"MODEL_STATUS\s+batch=BATCH-(\d+)"
            r".*?status=([A-Z_]+)",
            status_event,
        )

        transfer_match = re.search(
            r"(\d+)\s+batches transferred from "
            r"BOT(\d+)\s+to\s+BOT(\d+)",
            status_event,
            re.IGNORECASE,
        )

        share_match = re.search(
            r"BATCH-(\d+),\s*owned by BOT(\d+), "
            r"is now shared with BOT(\d+)",
            status_event,
            re.IGNORECASE,
        )

        if transfer_match:
            count = transfer_match.group(1)
            source = transfer_match.group(2)
            destination = transfer_match.group(3)

            first = f"T-bot{source}"
            second = count
            third = f"bot{destination}"

        elif share_match:
            batch_number = share_match.group(1)
            destination = share_match.group(3)

            first = "SHARE"
            second = f"B-{batch_number}"
            third = f"bot{destination}"

        elif saved_match:
            first = "SAVED"
            second = f"B-{saved_match.group(1)}"
            third = consumer

        elif not_saved_match:
            first = "NOT-SAVED"
            second = f"B-{not_saved_match.group(1)}"
            third = consumer

        elif status_match:
            batch_number = status_match.group(1)
            translation_status = status_match.group(2)

            first = (
                "RET-OK"
                if translation_status == "TRANSLATED_OK"
                else f"RET-{translation_status}"
            )
            second = f"B-{batch_number}"
            third = consumer

        else:
            first = str(status_event)[:10]

    else:
        first = str(value)

        if first == "provider_connection_error":
            first = "(WebErr)"

        elif first.isdigit():
            if len(first) == 3 and first[0] in ("4", "5"):
                first = f"({first})"
            else:
                first = f"{int(first):,}"

        elif first in ("TiOut", "WebErr"):
            first = f"({first})"

        elif first.startswith("(") and first.endswith(")"):
            pass

        elif first:
            first = f"({first[:8]})"

    new_line = (
        f"{str(first)[:10]:<10} "
        f"{str(second)[:10]:<10} "
        f"{str(third)[:15]:<15} "
        f"{fourth}"
    )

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



def trim_gateway_log(max_lines: int = 40) -> None:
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
