# app/model_api_ui.py

MODEL_UI_LOOKUP = {
    "nvidia:nvidia/riva-translate-4b-instruct-v2":
        "nvidia_translation",

    "nvidia:qwen/qwen4-35b-a3b":
        "nvidia_translation",
}


def get_model_ui_type(model_key: str) -> str:
    """
    Return the UI type registered for a model.
    Unknown models use the default interface.
    """
    return MODEL_UI_LOOKUP.get(model_key, "default")


def get_model_ui(model_key: str) -> dict:
    """
    Resolve the model-specific UI configuration.
    """
    ui_type = get_model_ui_type(model_key)

    match ui_type:
        case "nvidia_translation":
            return {
                "type": "nvidia_translation",
                "provider": "nvidia",
            }

        case "nvidia_reasoning":
            return {
                "type": "nvidia_reasoning",
                "provider": "nvidia",
            }

        case _:
            return {
                "type": "default",
                "provider": None,
            }
