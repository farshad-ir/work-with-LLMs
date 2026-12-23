
import os
import tempfile
from pathlib import Path
from threading import Lock

from app.config import get_env_value

_SHORT_LOG_LOCK = Lock()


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

    log_dir = Path(__file__).resolve().parent.parent / "logs"
    log_path = log_dir / "gateway.log"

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

    temp_path = None

    try:
        log_dir.mkdir(parents=True, exist_ok=True)

        with _SHORT_LOG_LOCK:

            if log_path.exists():
                lines = log_path.read_text(
                    encoding="utf-8"
                ).splitlines()
            else:
                lines = []

            lines = (lines + [new_line])[-40:]

            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=log_dir,
                prefix=".gateway.log.",
                suffix=".tmp",
                delete=False,
            ) as file:

                temp_path = Path(file.name)
                file.write("\n".join(lines) + "\n")
                file.flush()
                os.fsync(file.fileno())

            os.chmod(temp_path, 0o640)
            os.replace(temp_path, log_path)

    except OSError:
        pass

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
