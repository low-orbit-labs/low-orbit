from pathlib import Path

import contextlib
import sys

# A program in a pseudo-terminal, started by Process.spawn. It's read and written as bytes, and fd is watched for what
# it prints. On Windows, fd is a socket, and files can't be passed to the program.
if sys.platform == "win32":
    import winpty

    class Process(winpty.PtyProcess):
        @classmethod
        def spawn(
            cls,
            command: list[str],
            cwd: Path,
            env: dict[str, str],
            dimensions: tuple[int, int] = (24, 80),
            pass_fds: tuple[int, ...] = (),
        ) -> Process:
            return super().spawn(command, cwd=str(cwd), env=env, dimensions=dimensions)

        # winpty's own read returns text, and waits for the rest of a character that a read cut in two.
        def read(self, size: int) -> bytes:
            # Watching the socket makes it non-blocking, and a read may be asked for with nothing there.
            try:
                data = self.fileobj.recv(size)
            except BlockingIOError:
                return b""
            except OSError:
                data = b""
            if not data:
                raise EOFError
            # What winpty's reader sends when it had nothing to send.
            return b"" if data == b"0011Ignore" else data

        def write(self, data: bytes):
            if self.pty.isalive():
                self.pty.write(data.decode(errors="replace"))

        def close(self, force: bool = True):
            with contextlib.suppress(OSError):
                super().close(force)
else:
    import ptyprocess

    Process = ptyprocess.PtyProcess
