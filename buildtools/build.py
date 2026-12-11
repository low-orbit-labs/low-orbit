import argparse
import importlib.metadata
import pathlib
import re
import subprocess
import sys
import sysconfig
import tarfile
import textwrap
import xml.etree.ElementTree

# Each app's title, the files and folders it has besides those every app has, by where they are in source and where
# they go, and the license texts in source of what it has from others, for its notices.
APPS = {
    "terminal": (
        "Low-Orbit Terminal",
        {
            "terminal/toolchains.toml": "terminal/toolchains.toml",
            "terminal/Starship-ISC.txt": "terminal/Starship-ISC.txt",
        },
        {
            "terminal/zsh": "terminal/zsh",
            "terminal/bash": "terminal/bash",
            "terminal/fish": "terminal/fish",
            "shell/zsh": "shell/zsh",
            "shell/bash": "shell/bash",
            "shell/fish": "shell/fish",
        },
        ["terminal/Starship-ISC.txt"],
    ),
    "chat": ("Low-Orbit Chat", {}, {}, []),
    "harness": ("Low-Orbit Harness", {}, {"shell/zsh": "shell/zsh"}, []),
}
# Where the source is. The notices point to it as it was at the commit an installer was built from.
REPOSITORY = "https://gitlab.com/dustin_lee/low-orbit"
# The license texts in source of the fonts every app has.
FONT_NOTICES = ["gui/fonts/FiraCode-OFL.txt", "gui/fonts/JetBrainsMono-OFL.txt", "gui/fonts/NerdFonts-NOTICE.txt"]
# License texts in source that packages don't come with, by package: latex2mathml's own, and the font's ziamath draws
# with.
PACKAGE_NOTICES = {
    "latex2mathml": ["gui/licenses/latex2mathml-MIT.txt"],
    "ziamath": ["gui/licenses/STIXTwoMath-OFL.txt"],
}
# Qt's packages, which come with no license texts. Qt has a part of its own in the notices.
QT = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf", "pyside6-webengine", "shiboken6"}


# Builds the app named on the command line as an installer in build.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("app", choices=APPS)
    app = parser.parse_args().app
    title, own_data, own_folders, own_notices = APPS[app]
    name = f"low-orbit-{app}"
    project = pathlib.Path(__file__).parent.parent
    source = project / "source"
    report = project / "build" / f"{app}-report.xml"
    data = {"gui/*.qml": "gui/", "gui/qmldir": "gui/qmldir", f"{app}/*.qml": "./"} | own_data
    folders = {"gui/fonts": "gui/fonts", "gui/themes": "gui/themes"} | own_folders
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
            "--noinclude-data-files=shell/zsh/.zcompdump",
            f"--output-dir={project / 'build'}",
            f"--output-folder-name={app}",
            f"--output-filename={name}",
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
    # each package's and each system library's license texts, and those in source.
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
        packages = {normal(n) for module in root.iter("module") for n in module.get("distribution", "").split(",") if n}
        systems = set()
        for element in root:
            if (
                not (element.tag.startswith("included_") or element.tag == "data_file")
                or element.get("ignored") == "yes"
            ):
                continue
            reported = element.get("source_path") or element.get("source", "")
            place = reported.split("/", 1)[0]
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
        changed = ["git", "status", "--porcelain", "--", "source", "buildtools", "LICENSE", "pyproject.toml"]
        if subprocess.run(changed, cwd=project, capture_output=True, text=True, check=True).stdout:
            print(f"Some changes aren't committed, so this installer's source isn't all at {commit}.", file=sys.stderr)
        header = f"Third-party notices for {title}\n\n" + textwrap.fill(
            f"{title} is free software under the GNU General Public License, version 3 or later, in LICENSE. This "
            f"installer was built from the source at {REPOSITORY}/-/tree/{commit}. It includes the software below "
            "from others, each under its own license.",
            120,
        )
        parts = [
            header,
            section(
                f"Python {sys.version.split()[0]}",
                [(pathlib.Path(sysconfig.get_path("stdlib")) / "LICENSE.txt").read_text()],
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
                    f"Qt {version} and PySide6 {version}", [about, (source / "gui/licenses/LGPL-3.0.txt").read_text()]
                )
            )
        for package in sorted(packages - QT):
            distribution = importlib.metadata.distribution(package)
            texts = [
                pathlib.Path(str(distribution.locate_file(file))).read_text(errors="replace")
                for file in sorted(distribution.files or [], key=str)
                if file.parts[0].endswith(".dist-info")
                and re.match(r"(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", file.name, re.IGNORECASE)
            ]
            texts += [(source / path).read_text() for path in PACKAGE_NOTICES.get(package, [])]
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
        for path in FONT_NOTICES + own_notices:
            parts.append(section(pathlib.Path(path).stem.split("-")[0], [(source / path).read_text()]))
        return "\n\n".join(parts)

    (project / "build" / f"{app}.dist" / "THIRD-PARTY-NOTICES.txt").write_text(notices())
    installer = project / "build" / f"install-{name}.sh"
    script = (project / "buildtools" / "install.sh").read_text()
    script = script.replace("name=low-orbit-terminal\n", f"name={name}\n", 1)
    script = script.replace('title="Low-Orbit Terminal"\n', f'title="{title}"\n', 1)
    with installer.open("wb") as file:
        file.write(script.encode())
        with tarfile.open(fileobj=file, mode="w:gz") as archive:
            archive.add(project / "build" / f"{app}.dist", arcname=name)
    installer.chmod(0o755)


main()
