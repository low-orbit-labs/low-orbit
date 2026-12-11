import contextlib
import sys

# A program in a pseudo-terminal, as Process.spawn starts it: read and written as bytes, with fd to watch for what it
# prints. On Windows, fd is a socket, and files can't be passed to the program.
if sys.platform == "win32":
    import winpty

    class Process(winpty.PtyProcess):
        @classmethod
        def spawn(cls, command, cwd, env, dimensions=(24, 80), pass_fds=()):
            return super().spawn(command, cwd=str(cwd), env=env, dimensions=dimensions)

        # winpty's own read gives text, and waits for the rest of a character cut by where a read ended.
        def read(self, size):
            # Watching the socket makes it one that doesn't wait, and it may be told to read with nothing there.
            try:
                data = self.fileobj.recv(size)
            except BlockingIOError:
                return b""
            except OSError:
                data = b""
            if not data:
                raise EOFError
            # What its reader sends when it had nothing to.
            return b"" if data == b"0011Ignore" else data

        def write(self, data):
            if self.pty.isalive():
                self.pty.write(data.decode(errors="replace"))

        def close(self, force=True):
            with contextlib.suppress(OSError):
                super().close(force)
else:
    import ptyprocess

    Process = ptyprocess.PtyProcess
