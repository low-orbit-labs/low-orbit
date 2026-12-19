from pathlib import Path
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

import importlib.metadata
import os
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import tarfile
import textwrap
import xml.etree.ElementTree

import fetch

# Each app's title, command, own data files and own data folders, both as {path in source: path in the app}, and the
# license texts in licenses for what it includes from others.
APPS = {
    "terminal": (
        "Low-Orbit Terminal",
        "lo-terminal",
        {"terminal/toolchains.toml": "terminal/toolchains.toml"},
        {"terminal/completions": "terminal/completions", "shell/rc": "shell/rc"},
        ["Starship-ISC.txt"],
    ),
    "chat": ("Low-Orbit Chat", "lo-chat", {}, {}, []),
    "harness": (
        "Low-Orbit Harness",
        "lo-harness",
        {},
        {"shell/rc/zsh": "shell/rc/zsh", "shell/rc/bash": "shell/rc/bash"},
        [],
    ),
}
# Packages whose data files an app also needs: Kokoro's settings are in kokoro_onnx, and the eSpeak NG it reads text
# with is in espeakng_loader.
PACKAGE_DATA = {"chat": ["kokoro_onnx", "espeakng_loader"]}
# Which of fetch.py's groups of files each app comes with, besides the fonts every app has.
APP_MODELS = {"terminal": ["whisper"], "chat": ["whisper", "kokoro"], "harness": ["whisper"]}
# The license texts in licenses of each of fetch.py's groups.
FETCHED_NOTICES = {
    "fonts": [
        "FiraCode-OFL.txt",
        "JetBrainsMono-OFL.txt",
        "CascadiaCode-OFL.txt",
        "Hack-MIT.txt",
        "SourceCodePro-OFL.txt",
        "Inter-OFL.txt",
        "NerdFonts-NOTICE.txt",
    ],
    "whisper": ["Whisper-MIT.txt"],
    "kokoro": ["Kokoro-Apache-2.0.txt"],
}
# Where the source is. The notices link to the commit the installer was built from.
REPOSITORY = "https://github.com/low-orbit-labs/low-orbit"
# License texts in licenses that a package doesn't ship itself: its own, or that of something it bundles, like eSpeak
# NG, ziamath's font and whisper.cpp.
PACKAGE_NOTICES = {
    "espeakng-loader": ["espeakng-loader-MIT.txt", "espeak-ng-GPL.txt"],
    "latex2mathml": ["latex2mathml-MIT.txt"],
    "pywhispercpp": ["whisper.cpp-MIT.txt"],
    "ziamath": ["STIXTwoMath-OFL.txt"],
}
# Qt's packages, which come with no license texts. The notices give Qt a section of its own instead.
QT = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "pyside6-webengine", "shiboken6"}


# Builds an installer in build for the app: a self-extracting script, or on Windows a program made with Inno Setup.
def build(app: str):
    title, command, own_data, own_folders, own_notices = APPS[app]
    name = f"low-orbit-{app}"
    project = Path(__file__).parent.parent
    source = project / "source"
    licenses = project / "licenses"
    report = project / "build" / f"{app}-report.xml"
    data = {"gui/*.qml": "gui/", "gui/qmldir": "gui/qmldir", f"{app}/*.qml": "./"} | own_data
    icon = project / "build" / f"{app}.ico"

    if sys.platform == "win32":
        inno = shutil.which("iscc") or next(
            (
                str(path)
                for variable, inside in (("ProgramFiles(x86)", ""), ("ProgramFiles", ""), ("LOCALAPPDATA", "Programs"))
                if variable in os.environ
                for path in sorted(Path(os.environ[variable], inside).glob("Inno Setup */ISCC.exe"))[::-1]
            ),
            None,
        )
        if not inno:
            sys.exit(
                "The installer is made with Inno Setup, which is not installed: winget install JRSoftware.InnoSetup"
            )

        # The .ico for the exe and the installer, drawn from the app's SVG at the sizes Windows uses.
        renderer = QSvgRenderer(str(project / "assets" / app / "icon.svg"))
        images = []
        for size in (16, 24, 32, 48, 64, 256):
            image = QImage(size, size, QImage.Format.Format_ARGB32)
            image.fill(0)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter)
            painter.end()
            png = QByteArray()
            buffer = QBuffer(png)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(buffer, "PNG")
            images.append((size, png.data()))
        entries = []
        offset = 6 + 16 * len(images)
        for size, png in images:
            entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset))
            offset += len(png)
        icon.parent.mkdir(exist_ok=True)
        icon.write_bytes(
            struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries) + b"".join(png for _, png in images)
        )

    groups = ["fonts", *APP_MODELS[app]]
    fetched = fetch.fetch(groups)
    folders = {"gui/themes": "gui/themes"} | own_folders
    subprocess.run(
        [
            sys.executable,
            "-m",
            "nuitka",
            "--standalone",
            "--assume-yes-for-downloads",
            "--enable-plugin=pyside6",
            # The app reads its version from its metadata, to compare with the latest release's.
            "--include-distribution-metadata=low-orbit",
            # On Windows, the app opens no console behind its window.
            *(["--windows-console-mode=disable", f"--windows-icon-from-ico={icon}"] if sys.platform == "win32" else []),
            # multimedia plays and records sound, and texttospeech speaks with the system's voice.
            "--include-qt-plugins=qml,multimedia,texttospeech",
            "--noinclude-custom-mode=anthropic:bytecode",
            "--noinclude-custom-mode=openai:bytecode",
            "--noinclude-custom-mode=google.genai:bytecode",
            "--noinclude-custom-mode=pydantic:bytecode",
            # Pygments imports a lexer by name at run time, which Nuitka can't follow.
            "--include-package=pygments.lexers",
            "--noinclude-custom-mode=pygments:bytecode",
            # The font and symbols that LaTeX is typeset with.
            "--include-package-data=ziamath",
            # ziamath imports ziamath.fonts by name to find its font, which Nuitka can't follow.
            "--include-package=ziamath",
            "--include-package-data=latex2mathml",
            *(f"--include-package-data={package}" for package in PACKAGE_DATA.get(app, [])),
            *(f"--include-data-files={path}={target}" for target, path in fetched.items()),
            "--noinclude-data-files=shell/rc/zsh/.zcompdump",
            f"--output-dir={project / 'build'}",
            f"--output-folder-name={app}",
            f"--output-filename={command}",
            f"--report={report}",
            f"--include-data-files={project / 'LICENSE'}=LICENSE",
            f"--include-data-dir={project / 'assets' / app}=assets",
            *(f"--include-data-files={source / path}={target}" for path, target in data.items()),
            *(f"--include-data-dir={source / path}={target}" for path, target in folders.items()),
            str(source / app / "main.py"),
        ],
        check=True,
        cwd=project,
    )

    # The license texts for everything from others that Nuitka reported including: Python, Qt, each package and each
    # system library, plus those in licenses.
    def build_notices() -> str:

        def normalize(name: str) -> str:
            return re.sub(r"[-_.]+", "-", name).lower()

        def make_section(heading: str, texts: list[str]) -> str:
            rule = "=" * 120
            return f"{rule}\n{heading}\n{rule}\n\n" + "\n\n".join(text.strip("\n") for text in texts) + "\n"

        # The system package a library came from.
        def find_system_package(path: Path) -> str:
            if sys.platform == "win32":
                sys.exit(f"{path} isn't from a Python package, Python or Microsoft, so its license isn't known.")
            candidates = []
            for candidate in (str(path), str(path.resolve())):
                candidates += [candidate, candidate[4:] if candidate.startswith("/usr/") else f"/usr{candidate}"]
            for candidate in candidates:
                found = subprocess.run(
                    ["dpkg-query", "--search", candidate], capture_output=True, text=True, check=False
                )
                if found.returncode == 0:
                    return found.stdout.split(":", 1)[0].split(",")[0].strip()
            sys.exit(f"No package has {path}, so its license isn't known.")

        root = xml.etree.ElementTree.parse(report).getroot()
        # Nuitka's report writes these names in place of the folders they stand for.
        places = {
            "${sys.real_prefix}": sys.base_prefix,
            "${sys.prefix}": sys.prefix,
            "${cwd}": str(project),
            "~": str(Path.home()),
        }
        owners = {}
        for distribution in importlib.metadata.distributions():
            for file in distribution.files or []:
                owners[Path(str(distribution.locate_file(file))).resolve()] = normalize(distribution.name)
        python = [Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "platstdlib")]
        # On Windows, Python's own libraries are beside python.exe. Microsoft's are there, in the Windows folder, or come
        # with the compiler, from Visual Studio or the Windows SDK.
        if sys.platform == "win32":
            python += [Path(sys.base_prefix).resolve(), Path(os.environ["SystemRoot"]).resolve()]
            for folder in (os.environ["ProgramFiles"], os.environ["ProgramFiles(x86)"]):
                python += [Path(folder, "Microsoft Visual Studio").resolve(), Path(folder, "Windows Kits").resolve()]
        packages = {
            normalize(n) for module in root.iter("module") for n in module.get("distribution", "").split(",") if n
        }
        systems = set()
        for element in root:
            if (
                not (element.tag.startswith("included_") or element.tag == "data_file")
                or element.get("ignored") == "yes"
            ):
                continue
            reported = element.get("source_path") or element.get("source", "")
            place = re.split(r"[/\\]", reported, maxsplit=1)[0]
            path = Path(places[place] + reported[len(place) :] if place in places else reported)
            real = path.resolve()
            if real in owners:
                packages.add(owners[real])
            elif not (
                real.is_relative_to(project)
                or path.name.startswith("libpython")
                or any(real.is_relative_to(folder) for folder in python)
            ):
                systems.add(find_system_package(path))
        packages.discard("low-orbit")

        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=project, capture_output=True, text=True, check=True)
        commit = commit.stdout.strip()
        changed = [
            "git",
            "status",
            "--porcelain",
            "--",
            "source",
            "buildtools",
            "licenses",
            "LICENSE",
            "pyproject.toml",
        ]
        if subprocess.run(changed, cwd=project, capture_output=True, text=True, check=True).stdout:
            print(f"Some changes aren't committed, so this installer's source isn't all at {commit}.", file=sys.stderr)
        header = f"Third-party notices for {title}\n\n" + textwrap.fill(
            f"{title} is free software under the GNU General Public License, version 3 or later, in LICENSE. This "
            f"installer was built from the source at {REPOSITORY}/tree/{commit}. It includes the software below "
            "from others, each under its own license.",
            120,
        )
        # Python's license is in its standard library's folder, or on Windows in Python's own folder.
        python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
        if not python_license.exists():
            python_license = Path(sys.base_prefix) / "LICENSE.txt"
        parts = [
            header,
            make_section(
                f"Python {sys.version.split()[0]}",
                [python_license.read_text(encoding="utf-8")],
            ),
        ]
        if packages & QT:
            version = importlib.metadata.version("pyside6-essentials")
            minor = ".".join(version.split(".")[:2])
            about = textwrap.fill(
                "Qt and PySide6, by The Qt Company Ltd. and other contributors, are under the GNU Lesser General "
                "Public License, version 3, below, and some Qt modules under the GNU General Public License, version "
                "3, in LICENSE. You can replace the Qt libraries in this installer with your own build of them. Their "
                f"source is at https://download.qt.io/archive/qt/{minor}/{version}/ and "
                f"https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{version}. Qt includes code from others, "
                f"each under its own license, listed at https://doc.qt.io/qt-6/licenses-used-in-qt.html.",
                120,
            )
            parts.append(
                make_section(
                    f"Qt {version} and PySide6 {version}",
                    [about, (licenses / "LGPL-3.0.txt").read_text(encoding="utf-8")],
                )
            )
        for package in sorted(packages - QT):
            distribution = importlib.metadata.distribution(package)
            # A package's license texts are in its dist-info folder or, for some like onnxruntime, at the top of its
            # own folder.
            texts = [
                Path(str(distribution.locate_file(file))).read_text(encoding="utf-8", errors="replace")
                for file in sorted(distribution.files or [], key=str)
                if (file.parts[0].endswith(".dist-info") or len(file.parts) == 2)
                and re.match(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS|ThirdPartyNotices)", file.name, re.IGNORECASE)
            ]
            texts += [(licenses / path).read_text(encoding="utf-8") for path in PACKAGE_NOTICES.get(package, [])]
            if not texts:
                sys.exit(f"{package} comes with no license text, so it needs one in PACKAGE_NOTICES.")
            version = distribution.version
            heading = f"{distribution.name} {version}, whose source is at https://pypi.org/project/{package}/{version}/"
            parts.append(make_section(heading, texts))
        # System copyright files refer to common licenses by path, so those texts are added after them.
        common = set()
        for package in sorted(systems):
            version = subprocess.run(
                ["dpkg-query", "--show", "--showformat=${Version}", package], capture_output=True, text=True, check=True
            )
            text = (Path("/usr/share/doc") / package / "copyright").read_text(errors="replace")
            common |= set(re.findall(r"/usr/share/common-licenses/([\w.+-]*\w)", text))
            parts.append(make_section(f"{package} {version.stdout}, from the system", [text]))
        for named in sorted(common):
            path = Path("/usr/share/common-licenses") / named
            if path.is_file():
                parts.append(
                    make_section(f"The {named} license, which the copyright files above refer to", [path.read_text()])
                )
        for path in own_notices + [path for group in groups for path in FETCHED_NOTICES[group]]:
            parts.append(make_section(Path(path).stem.split("-")[0], [(licenses / path).read_text(encoding="utf-8")]))
        return "\n\n".join(parts)

    (project / "build" / f"{app}.dist" / "THIRD-PARTY-NOTICES.txt").write_text(build_notices(), encoding="utf-8")
    if sys.platform == "win32":
        version = importlib.metadata.version("low-orbit")
        script = project / "buildtools" / "install.iss"
        defined = [f"/DApp={app}", f"/DCommand={command}", f"/DTitle={title}", f"/DVersion={version}"]
        subprocess.run([inno, *defined, str(script)], check=True)
        return
    installer = project / "build" / f"install-{command}.sh"
    script = (project / "buildtools" / "install.sh").read_text()
    script = script.replace("name=low-orbit-terminal\n", f"name={name}\n", 1)
    script = script.replace("command=lo-terminal\n", f"command={command}\n", 1)
    script = script.replace('title="Low-Orbit Terminal"\n', f'title="{title}"\n', 1)
    with installer.open("wb") as file:
        file.write(script.encode())
        with tarfile.open(fileobj=file, mode="w:gz") as archive:
            archive.add(project / "build" / f"{app}.dist", arcname=name)
    installer.chmod(0o755)


if __name__ == "__main__":
    for app in APPS:
        build(app)
