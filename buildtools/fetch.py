from argparse import ArgumentParser
from pathlib import Path
from zipfile import ZipFile

import hashlib
import sys
import urllib.request

SOURCE = Path(__file__).parent.parent / "source"
NERD_FONTS = "https://github.com/ryanoasis/nerd-fonts/raw/v3.5.1/patched-fonts"
INTER = "https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip"
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
# The files the apps need that aren't in the repository, in groups, as {path: (URL, SHA-256)}. The path is where the
# file goes in source and in a built app. A file from a zip has a third value, its path in the zip.
FILES = {
    "fonts": {
        "gui/fonts/FiraCodeNerdFont-Regular.ttf": (
            f"{NERD_FONTS}/FiraCode/FiraCodeNerdFont-Regular.ttf",
            "f70580120955ef2e898125684c6f730c234371ca68ea9fa7bb57e29a04b3bb64",
        ),
        "gui/fonts/FiraCodeNerdFont-Bold.ttf": (
            f"{NERD_FONTS}/FiraCode/FiraCodeNerdFont-Bold.ttf",
            "bbdae200b6cb48421d055a4a7e50ea4bbeb395a46008bc74f8307b1e8738de95",
        ),
        "gui/fonts/JetBrainsMonoNerdFont-Regular.ttf": (
            f"{NERD_FONTS}/JetBrainsMono/Ligatures/JetBrainsMonoNerdFont-Regular.ttf",
            "1c680e8cde9fcf8b88a5605ce8d1fb94dd3fb15841f7ca7bf4c55664855e5611",
        ),
        "gui/fonts/JetBrainsMonoNerdFont-Bold.ttf": (
            f"{NERD_FONTS}/JetBrainsMono/Ligatures/JetBrainsMonoNerdFont-Bold.ttf",
            "e490660ad75e0b152c93b1604c2ea1a4ea675f1b8a3fe0d005b1998568f99f1f",
        ),
        "gui/fonts/CaskaydiaCoveNerdFont-Regular.ttf": (
            f"{NERD_FONTS}/CascadiaCode/CaskaydiaCoveNerdFont-Regular.ttf",
            "fae37ce4fdc965ba5d3caea122b856418dc5dec2e4e638a024c49d681ffce5e9",
        ),
        "gui/fonts/CaskaydiaCoveNerdFont-Bold.ttf": (
            f"{NERD_FONTS}/CascadiaCode/CaskaydiaCoveNerdFont-Bold.ttf",
            "ff3a0f796e22d851705bdc003253cfdbae5b9aea866f079e4010600d41dbd9d1",
        ),
        "gui/fonts/HackNerdFont-Regular.ttf": (
            f"{NERD_FONTS}/Hack/HackNerdFont-Regular.ttf",
            "8cba545f0ab36d8f313a448676df9988d6c679a014ffed863e52305844e7b113",
        ),
        "gui/fonts/HackNerdFont-Bold.ttf": (
            f"{NERD_FONTS}/Hack/HackNerdFont-Bold.ttf",
            "add70efb723227c08400c4d0f0068cf9f1783e22f6702b811bafbf3f5920902c",
        ),
        "gui/fonts/SauceCodeProNerdFont-Regular.ttf": (
            f"{NERD_FONTS}/SourceCodePro/SauceCodeProNerdFont-Regular.ttf",
            "5928ef8e5b4d1d9e5c5e66fb01366ebade5f544ea73c60dd3b844b5b2fef8634",
        ),
        "gui/fonts/SauceCodeProNerdFont-Bold.ttf": (
            f"{NERD_FONTS}/SourceCodePro/SauceCodeProNerdFont-Bold.ttf",
            "1d4382f319dc82a7b13e7ed4484f10066f7199d3eac9dc42ef24d2e61d5e586d",
        ),
        "gui/fonts/Inter-Regular.ttf": (
            INTER,
            "40d692fce188e4471e2b3cba937be967878f631ad3ebbbdcd587687c7ebe0c82",
            "extras/ttf/Inter-Regular.ttf",
        ),
        "gui/fonts/Inter-Bold.ttf": (
            INTER,
            "288316099b1e0a47a4716d159098005eef7c0066921f34e3200393dbdb01947f",
            "extras/ttf/Inter-Bold.ttf",
        ),
        "gui/fonts/Inter-Italic.ttf": (
            INTER,
            "bbc051dd204b5019a1aa0bc0ae2aa8a05ab13e7a3f979fa357631dc7feb6833a",
            "extras/ttf/Inter-Italic.ttf",
        ),
        "gui/fonts/Inter-BoldItalic.ttf": (
            INTER,
            "948405a16cdc62701da5f4005ed068ca5f4d27061d98f7974ccfc37831d9581d",
            "extras/ttf/Inter-BoldItalic.ttf",
        ),
    },
    "whisper": {
        "ai/backends/models/whisper/ggml-small.bin": (
            "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
            "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
        ),
    },
    "kokoro": {
        "ai/backends/models/kokoro/kokoro-v1.0.fp16.onnx": (
            f"{KOKORO}/kokoro-v1.0.fp16.onnx",
            "f3a290d384fbb27966d462905c71a46cef9e5fd00516b40df32a0b4afe77ac96",
        ),
        "ai/backends/models/kokoro/voices-v1.0.bin": (
            f"{KOKORO}/voices-v1.0.bin",
            "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
        ),
    },
}


# Downloads the groups' files that are missing from source or don't match their hash, and returns where each file is,
# keyed as in FILES.
def fetch(groups: list[str]) -> dict[str, Path]:

    def hash_file(path: Path) -> str:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()

    paths = {}
    # Downloaded zips by URL, so each is downloaded once.
    zips = {}
    for group in groups:
        for target, (url, digest, *member) in FILES[group].items():
            path = SOURCE / target
            if not path.exists() or hash_file(path) != digest:
                path.parent.mkdir(parents=True, exist_ok=True)
                partial = path.with_name(path.name + ".part")
                if not member:
                    print(f"Downloading {url}", flush=True)
                    urllib.request.urlretrieve(url, partial)
                else:
                    if url not in zips:
                        print(f"Downloading {url}", flush=True)
                        zips[url] = urllib.request.urlretrieve(url)[0]
                    with ZipFile(zips[url]) as archive:
                        partial.write_bytes(archive.read(member[0]))
                if hash_file(partial) != digest:
                    partial.unlink()
                    sys.exit(f"{url} isn't the file expected: its SHA-256 differs.")
                partial.replace(path)
            paths[target] = path
    urllib.request.urlcleanup()
    return paths


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("groups", nargs="*", choices=FILES, default=list(FILES))
    fetch(parser.parse_args().groups)
