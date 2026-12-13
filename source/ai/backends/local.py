import pathlib

import ai.llm

# Where the models are. A built app comes with them; in source, buildtools/fetch.py puts them there.
MODELS = pathlib.Path(__file__).resolve().parent / "models"
REPAIR = "Reinstall the app, or if it's run from source, run buildtools/fetch.py."


# The path of a model's file in its folder, like whisper. what names the model in the error, like "Whisper's model".
def find_model_path(folder: str, name: str, what: str) -> pathlib.Path:
    path = MODELS / folder / name
    if not path.exists():
        raise ai.llm.AIError(f"{what} is missing. {REPAIR}")
    return path
