import pathlib

import ai.llm

# Where the models are. A built app comes with them; in source, buildtools/fetch.py puts them there.
MODELS = pathlib.Path(__file__).resolve().parent / "models"
REPAIR = "Reinstall the app, or if it's run from source, run buildtools/fetch.py."


# Where a model's file is, in its folder, like whisper. What is whose it is, as the error names it, like "Whisper's
# model".
def model_path(folder, name, what):
    path = MODELS / folder / name
    if not path.exists():
        raise ai.llm.AIError(f"{what} is missing. {REPAIR}")
    return path
