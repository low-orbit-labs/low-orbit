from pathlib import Path
from ai.backends.exchange import AIError

# Where the models are. A built app comes with them; in source, buildtools/fetch.py puts them there.
MODELS_FOLDER = Path(__file__).resolve().parent / "models"
REPAIR = "Reinstall the app, or if it's run from source, run buildtools/fetch.py."


# The path of a model's file in its folder, like whisper. what names the model in the error, like "Whisper's model".
def find_model_path(folder: str, name: str, what: str) -> Path:
    path = MODELS_FOLDER / folder / name
    if not path.exists():
        raise AIError(f"{what} is missing. {REPAIR}")
    return path
