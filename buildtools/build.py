import argparse
import importlib.metadata
import os
import pathlib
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
import PySide6.QtCore
import PySide6.QtGui
import PySide6.QtSvg

# Each app's title and command, the files and folders it has besides those every app has, by where they are in source and where
# they go, and the license texts in licenses of what it has from others, for its notices.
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
# The packages whose data files an app needs besides those every app has: the chat's Kokoro has its settings in its
# own, and reads text with the eSpeak NG that espeakng_loader has.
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
# Where the source is. The notices point to it as it was at the commit an installer was built from.
REPOSITORY = "https://gitlab.com/dustin_lee/low-orbit"
# License texts in licenses that packages don't come with, by package: espeakng-loader's own and that of eSpeak NG, which
# it includes, latex2mathml's own, the font's ziamath draws with, and that of whisper.cpp, which pywhispercpp is built
# with.
PACKAGE_NOTICES = {
    "espeakng-loader": ["espeakng-loader-MIT.txt", "espeak-ng-GPL.txt"],
    "latex2mathml": ["latex2mathml-MIT.txt"],
    "pywhispercpp": ["whisper.cpp-MIT.txt"],
    "ziamath": ["STIXTwoMath-OFL.txt"],
}
# Qt's packages, which come with no license texts. Qt has a part of its own in the notices.
QT = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "pyside6-webengine", "shiboken6"}


# Builds the app named on the command line as an installer in build: a script that unpacks itself, or on Windows a
# program made with Inno Setup.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("app", choices=APPS)
    app = parser.parse_args().app
    title, command, own_data, own_folders, own_notices = APPS[app]
    name = f"low-orbit-{app}"
    project = pathlib.Path(__file__).parent.parent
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
                for path in sorted(pathlib.Path(os.environ[variable], inside).glob("Inno Setup */ISCC.exe"))[::-1]
            ),
            None,
        )
        if not inno:
            sys.exit(
                "The installer is made with Inno Setup, which is not installed: winget install JRSoftware.InnoSetup"
            )

        # The exe's and the installer's icon, from the app's at the sizes Windows shows icons at.
        renderer = PySide6.QtSvg.QSvgRenderer(str(project / "assets" / app / "icon.svg"))
        images = []
        for size in (16, 24, 32, 48, 64, 256):
            image = PySide6.QtGui.QImage(size, size, PySide6.QtGui.QImage.Format.Format_ARGB32)
            image.fill(0)
            painter = PySide6.QtGui.QPainter(image)
            painter.setRenderHint(PySide6.QtGui.QPainter.RenderHint.Antialiasing)
            renderer.render(painter)
            painter.end()
            png = PySide6.QtCore.QByteArray()
            buffer = PySide6.QtCore.QBuffer(png)
            buffer.open(PySide6.QtCore.QIODevice.OpenModeFlag.WriteOnly)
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
            # On Windows, it's a window with no console behind it.
            *(["--windows-console-mode=disable", f"--windows-icon-from-ico={icon}"] if sys.platform == "win32" else []),
            # Sound is played and heard through multimedia, and the system's voice speaks through texttospeech.
            "--include-qt-plugins=qml,multimedia,texttospeech",
            "--noinclude-custom-mode=anthropic:bytecode",
            "--noinclude-custom-mode=openai:bytecode",
            "--noinclude-custom-mode=google.genai:bytecode",
            "--noinclude-custom-mode=pydantic:bytecode",
            # Pygments imports a language's lexer only once it's named, which Nuitka can't follow.
            "--include-package=pygments.lexers",
            "--noinclude-custom-mode=pygments:bytecode",
            # The font and symbols that LaTeX is typeset with.
            "--include-package-data=ziamath",
            # It finds its font through ziamath.fonts, which it imports by name, which Nuitka can't follow.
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

    # The notices of everything in the installer that's from others, as Nuitka reported including it: Python's, Qt's,
    # each package's and each system library's license texts, and those in licenses.
    def notices():
        def normal(name):
            return re.sub(r"[-_.]+", "-", name).lower()

        def section(heading, texts):
            rule = "=" * 120
            return f"{rule}\n{heading}\n{rule}\n\n" + "\n\n".join(text.strip("\n") for text in texts) + "\n"

        # Which of the system's packages a library came in.
        def system_package(path):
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
        # Nuitka reports paths from these places with their names in place of them.
        places = {
            "${sys.real_prefix}": sys.base_prefix,
            "${sys.prefix}": sys.prefix,
            "${cwd}": str(project),
            "~": str(pathlib.Path.home()),
        }
        owners = {}
        for distribution in importlib.metadata.distributions():
            for file in distribution.files or []:
                owners[pathlib.Path(str(distribution.locate_file(file))).resolve()] = normal(distribution.name)
        python = [pathlib.Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "platstdlib")]
        # On Windows, Python's own libraries are beside it, and Microsoft's are there or in Windows' own folder.
        if sys.platform == "win32":
            python += [pathlib.Path(sys.base_prefix).resolve(), pathlib.Path(os.environ["SystemRoot"]).resolve()]
        packages = {normal(n) for module in root.iter("module") for n in module.get("distribution", "").split(",") if n}
        systems = set()
        for element in root:
            if (
                not (element.tag.startswith("included_") or element.tag == "data_file")
                or element.get("ignored") == "yes"
            ):
                continue
            reported = element.get("source_path") or element.get("source", "")
            place = re.split(r"[/\\]", reported, maxsplit=1)[0]
            path = pathlib.Path(places[place] + reported[len(place) :] if place in places else reported)
            real = path.resolve()
            if real in owners:
                packages.add(owners[real])
            elif not (
                real.is_relative_to(project)
                or path.name.startswith("libpython")
                or any(real.is_relative_to(folder) for folder in python)
            ):
                systems.add(system_package(path))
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
            f"installer was built from the source at {REPOSITORY}/-/tree/{commit}. It includes the software below "
            "from others, each under its own license.",
            120,
        )
        # Python's license is among its library's files, or on Windows beside them.
        python_license = pathlib.Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
        if not python_license.exists():
            python_license = pathlib.Path(sys.base_prefix) / "LICENSE.txt"
        parts = [
            header,
            section(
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
                section(
                    f"Qt {version} and PySide6 {version}",
                    [about, (licenses / "LGPL-3.0.txt").read_text(encoding="utf-8")],
                )
            )
        for package in sorted(packages - QT):
            distribution = importlib.metadata.distribution(package)
            # They're in its dist-info folder, or for some, like onnxruntime, at the top of its own.
            texts = [
                pathlib.Path(str(distribution.locate_file(file))).read_text(encoding="utf-8", errors="replace")
                for file in sorted(distribution.files or [], key=str)
                if (file.parts[0].endswith(".dist-info") or len(file.parts) == 2)
                and re.match(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS|ThirdPartyNotices)", file.name, re.IGNORECASE)
            ]
            texts += [(licenses / path).read_text(encoding="utf-8") for path in PACKAGE_NOTICES.get(package, [])]
            if not texts:
                sys.exit(f"{package} comes with no license text, so it needs one in PACKAGE_NOTICES.")
            version = distribution.version
            heading = f"{distribution.name} {version}, whose source is at https://pypi.org/project/{package}/{version}/"
            parts.append(section(heading, texts))
        # The system's copyright files point to the texts of common licenses, which come after them.
        common = set()
        for package in sorted(systems):
            version = subprocess.run(
                ["dpkg-query", "--show", "--showformat=${Version}", package], capture_output=True, text=True, check=True
            )
            text = (pathlib.Path("/usr/share/doc") / package / "copyright").read_text(errors="replace")
            common |= set(re.findall(r"/usr/share/common-licenses/([\w.+-]*\w)", text))
            parts.append(section(f"{package} {version.stdout}, from the system", [text]))
        for named in sorted(common):
            path = pathlib.Path("/usr/share/common-licenses") / named
            if path.is_file():
                parts.append(
                    section(f"The {named} license, which the copyright files above refer to", [path.read_text()])
                )
        for path in own_notices + [path for group in groups for path in FETCHED_NOTICES[group]]:
            parts.append(
                section(pathlib.Path(path).stem.split("-")[0], [(licenses / path).read_text(encoding="utf-8")])
            )
        return "\n\n".join(parts)

    (project / "build" / f"{app}.dist" / "THIRD-PARTY-NOTICES.txt").write_text(notices(), encoding="utf-8")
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


main()
