
import os
from pathlib import Path
from threading import Lock

from app.config import get_env_value

_SHORT_LOG_LOCK = Lock()


def _get_gateway_log_path() -> Path:
    log_dir = Path(__file__).resolve().parent.parent / "logs"
    return log_dir / "gateway.log"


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

    fields = [
        value if status_event is None else status_event,
        consumer,
        provider,
        model,
    ]

    fields = [
        str(item).replace(",", "_").replace("\n", " ")
        for item in fields
    ]

    value = fields[0]

    if status_event is None:

        if value == "provider_connection_error":
            value = "(WebErr)"
        elif value.isdigit():
            if len(value) == 3 and value[0] in ("4", "5"):
                value = f"({value})"
            else:
                value = f"{int(value):,}"
        elif value in ("TiOut", "WebErr"):
            value = f"({value})"
        elif value.startswith("(") and value.endswith(")"):
            pass
        elif value:
            value = f"({value[:8]})"

    new_line = (
        f"{value:<10} "
        f"{fields[1]:<10} "
        f"{fields[2]:<15} "
        f"{fields[3]}"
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
