from dataclasses import dataclass


# The installer for an app in a newer release: the release's version, where to download it, and its SHA-256, in hex.
@dataclass
class ReleaseInstaller:
    version: str
    url: str
    digest: str


# Whether version is newer than current. A version is numbers between dots, like 0.10.2, and anything else is
# never newer.
def is_newer(version: str, current: str) -> bool:

    # A version as numbers, which compare as versions do, or None if it isn't one.
    def parse(text: str) -> tuple[int, ...] | None:
        try:
            return tuple(int(part) for part in text.split("."))
        except ValueError:
            return None

    numbers = parse(version)
    current_numbers = parse(current)
    if numbers is None or current_numbers is None:
        return False
    return numbers > current_numbers


# The installer called name in release, a release as GitHub's API gives it, if the release is newer than version. A
# release's tag is its version after a v.
def find_installer(release: dict, version: str, name: str) -> ReleaseInstaller | None:
    released = str(release.get("tag_name", "")).removeprefix("v")
    if not is_newer(released, version):
        return None
    for asset in release.get("assets", []):
        digest = str(asset.get("digest", ""))
        if asset.get("name") == name and digest.startswith("sha256:"):
            url = asset["browser_download_url"]
            return ReleaseInstaller(version=released, url=url, digest=digest.removeprefix("sha256:"))
    return None
