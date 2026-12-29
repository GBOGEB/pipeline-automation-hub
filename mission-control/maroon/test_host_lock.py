"""host_lock.py: the lock really excludes another process, and the Windows branch is exercised everywhere."""
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import host_lock as L

HOLDER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import host_lock
fd = host_lock.open_nofollow(sys.argv[2], os.O_CREAT | os.O_RDWR)
with host_lock.exclusive(fd):
    print("held", flush=True)
    sys.stdin.readline()
    print("released", time.time_ns(), flush=True)
os.close(fd)
"""


class HostLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.lock"

    def test_a_second_process_keeps_us_out_until_it_lets_go(self):
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(HERE), str(self.path)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        waiter = subprocess.Popen([sys.executable, "-c", HOLDER, str(HERE), str(self.path)],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        self.addCleanup(waiter.stdout.close)
        self.addCleanup(waiter.kill)
        time.sleep(1.0)
        self.assertIsNone(waiter.poll(), "the second process did not wait for the lock")
        holder.communicate("\n", timeout=30)
        out, _ = waiter.communicate(timeout=30)
        self.assertEqual(out.split()[0], "held")
        self.assertEqual(waiter.returncode, 0)

    def test_the_lock_is_released_after_an_error(self):
        fd = L.open_nofollow(self.path, os.O_CREAT | os.O_RDWR)
        self.addCleanup(os.close, fd)
        with self.assertRaises(RuntimeError):
            with L.exclusive(fd):
                raise RuntimeError("stop")
        again = L.open_nofollow(self.path, os.O_RDWR)
        self.addCleanup(os.close, again)
        with L.exclusive(again):
            pass

    def test_windows_branch_waits_while_busy_and_unlocks_byte_zero(self):
        calls = []
        busy = [OSError(errno.EACCES, "busy"), OSError(errno.EDEADLK, "busy"), None]

        def locking(_fd, mode, size):
            calls.append((mode, size))
            result = busy.pop(0) if mode == 1 else None
            if result:
                raise result

        fake = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=0, locking=locking)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR)
        self.addCleanup(os.close, fd)
        with mock.patch.object(L, "fcntl", None), mock.patch.object(L, "msvcrt", fake, create=True), \
                mock.patch.object(L, "RETRY_SECONDS", 0):
            with L.exclusive(fd):
                pass
        self.assertEqual(calls, [(1, 1), (1, 1), (1, 1), (0, 1)])

    def test_windows_branch_reports_a_real_failure(self):
        def locking(*_):
            raise OSError(errno.EBADF, "bad descriptor")

        fake = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=0, locking=locking)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR)
        self.addCleanup(os.close, fd)
        with mock.patch.object(L, "fcntl", None), mock.patch.object(L, "msvcrt", fake, create=True):
            with self.assertRaises(OSError):
                with L.exclusive(fd):
                    self.fail("entered without a lock")

    def test_symlink_is_refused_with_and_without_o_nofollow(self):
        with mock.patch.object(L.os.path, "islink", return_value=True):
            with mock.patch.object(L.os, "O_NOFOLLOW", None, create=True):
                with self.assertRaises(OSError):
                    L.open_nofollow(self.path, os.O_CREAT | os.O_RDWR)
        self.assertFalse(self.path.exists())
        if hasattr(os, "O_NOFOLLOW"):
            self.path.symlink_to(Path(self.tmp.name) / "elsewhere")
            with self.assertRaises(OSError):
                L.open_nofollow(self.path, os.O_CREAT | os.O_RDWR)

    def test_no_maroon_module_imports_fcntl_itself(self):
        owners = [p.name for p in HERE.glob("*.py") if not p.name.startswith("test_")
                  and "import fcntl" in p.read_text(encoding="utf-8")]
        self.assertEqual(owners, ["host_lock.py"])


if __name__ == "__main__":
    unittest.main()
