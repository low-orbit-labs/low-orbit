import pathlib
import subprocess
import sys
import tarfile


def main():
    project = pathlib.Path(__file__).parent.parent
    source = project / "source"
    data = {
        "gui/*.qml": "gui/",
        "gui/qmldir": "gui/qmldir",
        "terminal/Start.qml": "Start.qml",
        "terminal/toolchains.toml": "terminal/toolchains.toml",
        "terminal/Starship-ISC.txt": "terminal/Starship-ISC.txt",
    }
    folders = {
        "gui/fonts": "gui/fonts",
        "gui/themes": "gui/themes",
        "terminal/assets": "assets",
        "terminal/zsh": "terminal/zsh",
    }
    subprocess.run(
        [
            sys.executable,
            "-m",
            "nuitka",
            "--standalone",
            "--assume-yes-for-downloads",
            "--enable-plugin=pyside6",
            "--include-qt-plugins=qml",
            "--noinclude-custom-mode=anthropic:bytecode",
            "--noinclude-custom-mode=openai:bytecode",
            "--noinclude-custom-mode=pydantic:bytecode",
            "--noinclude-data-files=terminal/zsh/.zcompdump",
            f"--output-dir={project / 'build'}",
            "--output-folder-name=terminal",
            "--output-filename=low-orbit-terminal",
            f"--include-data-files={project / 'LICENSE'}=LICENSE",
            *(f"--include-data-files={source / path}={target}" for path, target in data.items()),
            *(f"--include-data-dir={source / path}={target}" for path, target in folders.items()),
            str(source / "terminal" / "main.py"),
        ],
        check=True,
    )
    installer = project / "build" / "install-low-orbit-terminal.sh"
    with installer.open("wb") as file:
        file.write((project / "tools" / "install.sh").read_bytes())
        with tarfile.open(fileobj=file, mode="w:gz") as archive:
            archive.add(project / "build" / "terminal.dist", arcname="low-orbit-terminal")
    installer.chmod(0o755)


main()
