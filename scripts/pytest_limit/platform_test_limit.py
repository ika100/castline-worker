"""Per-test time limit for the generated test runs (spec 197).

scripts/gate.sh loads this plugin (`-p platform_test_limit`) when the file exists.
A test that runs past LIMIT_S seconds in its setup, body or teardown is failed with
its test id and the limit; the run goes on with the next test. Stdlib and pytest only.

The SIGALRM limit steps aside (arms nothing) when pytest-timeout is active, for a
test with a `timeout` marker, and where SIGALRM is missing, the thread is not the
main one or another tool already owns SIGALRM.

Backstop: a test can swallow the limit's exception (a teardown that waits again),
ignore SIGALRM or block in C code. GRACE_S seconds after its limit (its own one when
the test or repo sets it, LIMIT_S otherwise) the process prints `hung: <test id>`
and every thread's stack to stderr and exits, so the run never waits on it longer;
under pytest-xdist the worker is replaced and the run goes on. A test or repo that
turns its limit off (timeout 0) gets no backstop either.

`cplat quiet test-fast` reads the limits a test sets itself from the file named by
PLATFORM_TEST_LIMITS_FILE, and SIGUSR2 makes every test process print its stacks.
"""

import faulthandler
import os
import signal
import sys
import threading
from collections.abc import Callable, Generator
from types import FrameType

import pytest

LIMIT_S = 120
GRACE_S = 30
EXIT_CODE = 1
LIMITS_ENV = "PLATFORM_TEST_LIMITS_FILE"
STACKS_SIGNAL = "SIGUSR2"

_stderr_fd: int | None = None
_stacks_registered = False


def _number(value: object) -> float | None:
    try:
        return float(str(value)) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _pytest_timeout_value(config: pytest.Config) -> float | None:
    """The pytest-timeout limit above 0 (option, ini value or PYTEST_TIMEOUT), else None."""
    candidates = [os.environ.get("PYTEST_TIMEOUT")]
    try:
        candidates.append(config.getoption("timeout", default=None))
    except ValueError:
        pass
    try:
        candidates.append(config.getini("timeout"))
    except (ValueError, KeyError):
        pass
    for value in candidates:
        number = _number(value)
        if number is not None and number > 0:
            return number
    return None


def _pytest_timeout_active(config: pytest.Config) -> bool:
    return _pytest_timeout_value(config) is not None


def _own_limit(item: pytest.Item) -> float | None:
    """The limit the test (`timeout` marker) or repo (pytest-timeout) sets; 0: off, None: unset."""
    marker = item.get_closest_marker("timeout")
    if marker is not None:
        value = _number(marker.args[0] if marker.args else marker.kwargs.get("timeout"))
        if value is not None:
            return max(value, 0.0)
    return _pytest_timeout_value(item.config)


def _can_arm(item: pytest.Item) -> bool:
    if not hasattr(signal, "SIGALRM") or not hasattr(signal, "setitimer"):
        return False
    if threading.current_thread() is not threading.main_thread():
        return False
    if signal.getsignal(signal.SIGALRM) not in (signal.SIG_DFL, None):
        return False
    if item.get_closest_marker("timeout") is not None:
        return False
    return not _pytest_timeout_active(item.config)


def _write(text: str) -> None:
    fd = _stderr_fd if _stderr_fd is not None else 2
    try:
        os.write(fd, text.encode(errors="replace"))
    except OSError:
        pass


def _record(line: str) -> None:
    """Append a line to the file named by PLATFORM_TEST_LIMITS_FILE, which `cplat quiet` reads."""
    path = os.environ.get(LIMITS_ENV)
    if not path:
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, f"{line}\n".encode(errors="replace"))
        finally:
            os.close(fd)
    except OSError:
        pass


def _record_limit(nodeid: str, seconds: float) -> None:
    """`limit <seconds> <test id>` for a test with its own limit (0: none)."""
    _record(f"limit {seconds:g} {nodeid}")


def pytest_configure(config: pytest.Config) -> None:
    global _stderr_fd, _stacks_registered
    try:
        _stderr_fd = os.dup(sys.stderr.fileno())
    except (AttributeError, OSError, ValueError):
        try:
            _stderr_fd = os.dup(2)
        except OSError:
            _stderr_fd = None
    sig = getattr(signal, STACKS_SIGNAL, None)
    main = threading.current_thread() is threading.main_thread()
    if sig is not None and _stderr_fd is not None and main:
        if signal.getsignal(sig) in (signal.SIG_DFL, signal.SIG_IGN, None):
            faulthandler.register(sig, file=_stderr_fd, all_threads=True)
            _stacks_registered = True
            _record(f"pid {os.getpid()}")  # `cplat quiet` sends the signal to these processes


def pytest_unconfigure(config: pytest.Config) -> None:
    global _stderr_fd, _stacks_registered
    if _stacks_registered:
        faulthandler.unregister(getattr(signal, STACKS_SIGNAL))
        _stacks_registered = False
    if _stderr_fd is not None:
        try:
            os.close(_stderr_fd)
        except OSError:
            pass
        _stderr_fd = None


def _arm_backstop(item: pytest.Item, limit: float) -> tuple[threading.Timer, bool]:
    """A timer that names the test, prints every stack and exits GRACE_S seconds after `limit`;
    for a main thread that never lets the timer run, faulthandler's own watchdog 5 s later.
    Returns the timer and whether the watchdog is armed."""
    after = limit + GRACE_S

    def fire() -> None:
        _write(
            f"\nhung: {item.nodeid} (no end after {after:g} s: the per-test limit of {limit:g} s"
            f" plus {GRACE_S} s grace); stopping the test process\n"
        )
        try:
            if _stderr_fd is not None:
                faulthandler.dump_traceback(file=_stderr_fd, all_threads=True)
            else:
                faulthandler.dump_traceback(all_threads=True)
        finally:
            os._exit(EXIT_CODE)

    timer = threading.Timer(after, fire)
    timer.daemon = True
    timer.start()
    watchdog = False
    try:
        ini = float(item.config.getini("faulthandler_timeout") or 0)
    except (ValueError, KeyError, TypeError):
        ini = 0.0
    # a repo's own faulthandler_timeout owns the one watchdog
    if ini <= 0 and _stderr_fd is not None:
        faulthandler.dump_traceback_later(after + 5, exit=True, file=_stderr_fd)
        watchdog = True
    return timer, watchdog


def _alarm_handler(item: pytest.Item) -> Callable[[int, FrameType | None], None]:
    def on_alarm(signum: int, frame: FrameType | None) -> None:
        signal.setitimer(signal.ITIMER_REAL, LIMIT_S)  # a blocking teardown is stopped too
        message = f"Timeout (>{LIMIT_S}s): {item.nodeid} ran past the per-test limit of {LIMIT_S} s"
        raise pytest.fail.Exception(message, pytrace=False)

    return on_alarm


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, None, None]:
    own = _own_limit(item)
    if own is not None:
        _record_limit(item.nodeid, own + GRACE_S if own > 0 else 0)
    limit = LIMIT_S if own is None else own
    timer, watchdog = _arm_backstop(item, limit) if limit > 0 else (None, False)
    try:
        if not _can_arm(item):
            yield
            return
        previous = signal.signal(signal.SIGALRM, _alarm_handler(item))
        signal.setitimer(signal.ITIMER_REAL, LIMIT_S)
        try:
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
    finally:
        if timer is not None:
            timer.cancel()
        if watchdog:
            faulthandler.cancel_dump_traceback_later()
