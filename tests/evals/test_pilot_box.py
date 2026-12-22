"""The pilot's box and door, with `fake_bwrap.py` as `bwrap` and local servers as the API.

No test here starts the real bubblewrap or connects beyond this machine.
"""

import contextlib
import errno
import fcntl
import importlib
import os
import select
import shlex
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO

EVALS = REPO / "evals"
PYTHON = "/usr/bin/python3"
WAIT = 10.0

pytestmark = pytest.mark.usefixtures("fake_bwrap")


def _from_evals(name: str) -> Iterator[ModuleType]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield importlib.import_module(name)


@pytest.fixture(scope="module")
def box() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.box")


@pytest.fixture(scope="module")
def forward() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.forward")


@pytest.fixture
def root() -> Iterator[Path]:
    """A box root right under /tmp: a unix socket's path has at most 107 bytes."""
    with tempfile.TemporaryDirectory(prefix="box-", dir="/tmp") as folder:
        yield Path(folder).resolve()


class _Echo(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        while chunk := self.request.recv(1024):
            self.request.sendall(chunk)


@pytest.fixture
def api() -> Iterator[str]:
    """A local echo server in the API's place, as `host:port`."""
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Echo) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            thread.join(WAIT)


def _binds(argv: list[str]) -> list[tuple[str, str, str]]:
    """Each `(option, source, place)` of the argv before the command."""
    options = argv[: argv.index("--")]
    return [
        (value, options[at + 1], options[at + 2])
        for at, value in enumerate(options)
        if "bind" in value
    ]


def _argv(box: ModuleType, *args: object, **kwargs: object) -> list[str]:
    with box.box_argv(*args, **kwargs) as boxed:
        return boxed.argv


def _read_head(client: socket.socket) -> bytes:
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        byte = client.recv(1)
        if not byte:
            break
        head += byte
    return head


@contextlib.contextmanager
def _knock(socket_path: Path, request: str) -> Iterator[tuple[socket.socket, bytes]]:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(WAIT)
        client.connect(str(socket_path))
        client.sendall(f"{request} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        yield client, _read_head(client)


def _unread(client: socket.socket) -> int:
    """The bytes sent on a unix socket that the other end has not read yet."""
    return int.from_bytes(fcntl.ioctl(client, termios.TIOCOUTQ, bytes(4)), sys.byteorder)


def _running(mark: str) -> bool:
    """Whether a process has `mark` as one of its arguments; a zombie has no arguments.

    The mark and not a pid: a pid that a boxed process reads is one of the box's own numbering.
    """
    for file in Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):
            if mark.encode() in file.read_bytes().split(b"\0"):
                return True
    return False


def _wait_until(done: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + WAIT
    while not done():
        assert time.monotonic() < deadline, f"not in time: {what}"
        time.sleep(0.01)


# A command that leaves a child in a session of its own, which ignores TERM, then does `then`. The
# child makes `_ready(root)` once it ignores TERM, and `_mark(root)` is its last argument.
def _ready(root: Path) -> Path:
    return root / "child-ready"


def _mark(root: Path) -> str:
    return f"detached-child-of-{root.name}"


def _detacher(root: Path, then: str) -> list[str]:
    ready = _ready(root)
    child = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"open({str(ready)!r}, 'w').close(); time.sleep(60)"
    )
    wait = f"while [ ! -e {ready} ]; do sleep 0.01; done"
    start = f"setsid {PYTHON} -c {shlex.quote(child)} {_mark(root)}"
    return ["sh", "-c", f"{start} & {wait}; {then}"]


ENV = {"PATH": "/usr/bin:/bin"}


# The box


def test_the_box_shows_only_the_named_paths(box: ModuleType, root: Path, tmp_path: Path) -> None:
    source = tmp_path / "plugin"
    source.mkdir()

    argv = _argv(box, root, root, ["true"], read_only={source: root / "coven"})

    assert Path(argv[0]).name == "bwrap"
    assert argv[1:9] == [
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--hostname",
        "pilot",
        "--seccomp",
    ]
    options = argv[: argv.index("--")]
    assert options[options.index("--proc") + 1] == "/proc"
    assert options[options.index("--dev") + 1] == "/dev"
    system = {"/usr", "/etc/ssl", "/etc/alternatives", str(source)}
    for option, bound, _ in _binds(argv):
        assert option in ("--bind", "--ro-bind")
        assert bound in system or Path(bound).is_relative_to(root), bound
    writable = [(bound, place) for option, bound, place in _binds(argv) if option == "--bind"]
    assert writable == [(str(root / "tmp"), "/tmp"), (str(root), str(root))]
    assert argv[argv.index("--chdir") + 1] == str(root)
    assert argv[argv.index("--") + 1 :] == ["true"]
    links = {(argv[at + 1], argv[at + 2]) for at, word in enumerate(argv) if word == "--symlink"}
    assert links == {
        ("usr/bin", "/bin"),
        ("usr/lib", "/lib"),
        ("usr/lib64", "/lib64"),
        ("usr/sbin", "/sbin"),
    }


def test_read_only_sources_are_bound_read_only_after_the_root(
    box: ModuleType, root: Path, tmp_path: Path
) -> None:
    source = tmp_path / "claude"
    source.touch()

    argv = _argv(box, root, root, ["true"], read_only={source: root / "claude"})

    binds = _binds(argv)
    assert binds[-1] == ("--ro-bind", str(source), str(root / "claude"))
    assert [option for option, bound, _ in binds if bound == str(source)] == ["--ro-bind"]
    assert binds.index(("--bind", str(root), str(root))) < len(binds) - 1


def test_the_box_has_one_invented_user_for_this_uid(box: ModuleType, root: Path) -> None:
    argv = _argv(box, root, root, ["true"])

    assert (str(root / "etc/passwd"), "/etc/passwd") in [bind[1:] for bind in _binds(argv)]
    assert (str(root / "etc/group"), "/etc/group") in [bind[1:] for bind in _binds(argv)]
    assert (root / "etc/passwd").read_text() == (
        f"pilot:x:{os.getuid()}:{os.getgid()}:Pilot:{root}:/bin/sh\n"
    )
    assert (root / "etc/group").read_text() == f"pilot:x:{os.getgid()}:\n"


def test_a_link_left_as_the_user_file_is_replaced_and_not_written_through(
    box: ModuleType, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.write_text("kept")
    (root / "etc").mkdir()
    (root / "etc/passwd").symlink_to(outside)

    _argv(box, root, root, ["true"])

    assert outside.read_text() == "kept"
    assert not (root / "etc/passwd").is_symlink()


@pytest.mark.parametrize("link", ["tmp", "etc", "coven"])
def test_a_link_an_earlier_box_left_under_the_root_is_never_bound(
    box: ModuleType, root: Path, tmp_path: Path, link: str
) -> None:
    (root / link).symlink_to(tmp_path)

    with pytest.raises(box.BoxError, match="symbolic link"):
        _argv(box, root, root, ["true"], read_only={tmp_path: root / "coven"})


def test_a_link_on_the_way_to_a_root_under_tmp_is_refused(box: ModuleType, tmp_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="box-", dir="/tmp") as folder:
        root = Path(folder)
        (root / "tmp").mkdir()
        (root / "tmp" / root.name).symlink_to(tmp_path)

        with pytest.raises(box.BoxError, match="symbolic link"):
            _argv(box, root, root, ["true"])


@pytest.mark.parametrize("place", ["plugins/coven", "/etc/shadow", "../beside", "..", "."])
def test_a_place_that_is_not_right_under_the_root_is_refused(
    box: ModuleType, root: Path, tmp_path: Path, place: str
) -> None:
    """A folder between the root and a place could be moved away, and another put there."""
    with pytest.raises(box.BoxError, match="right under the root"):
        _argv(box, root, root, ["true"], read_only={tmp_path: root / place})


def test_the_folders_above_a_root_under_tmp_are_mount_points(box: ModuleType, root: Path) -> None:
    deep = root / "run"
    deep.mkdir()

    argv = _argv(box, deep, deep, ["true"])

    binds = _binds(argv)
    pin = ("--bind", str(deep / "tmp" / root.name), str(root))
    assert binds.index(pin) == binds.index(("--bind", str(deep / "tmp"), "/tmp")) + 1
    assert binds.index(pin) < binds.index(("--bind", str(deep), str(deep)))


def test_the_boxs_own_folders_are_read_only(box: ModuleType, root: Path, tmp_path: Path) -> None:
    argv = _argv(box, root, root, ["true"], read_only={tmp_path: root / "coven"})

    remount = argv.index("--remount-ro")
    assert argv[remount + 1] == "/"
    assert not any("bind" in word for word in argv[remount : argv.index("--")])


@pytest.mark.parametrize(
    ("leftover", "folder"),
    [("etc/passwd", True), ("etc/group", True), ("etc", False), ("tmp", False)],
)
def test_what_a_box_left_in_the_way_is_a_box_error(
    box: ModuleType, root: Path, leftover: str, folder: bool
) -> None:
    (root / leftover).parent.mkdir(exist_ok=True)
    if folder:
        (root / leftover).mkdir()
    else:
        (root / leftover).touch()

    with pytest.raises(box.BoxError, match="cannot be made"):
        _argv(box, root, root, ["true"])


def test_a_box_on_a_machine_with_no_filter_is_refused(
    box: ModuleType, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(box.platform, "machine", lambda: "aarch64")

    with pytest.raises(box.BoxError, match="x86_64"):
        box.run_boxed(root, root, ["touch", str(root / "ran")], env=ENV, timeout=WAIT)

    assert not (root / "ran").exists()


# The filter

ALLOWED = 0x7FFF0000
X86_64 = 0xC000003E
I386 = 0x40000003
X32_BIT = 0x40000000
SOCKET, IO_URING_SETUP, READ, EXECVE = 41, 425, 0, 59


def _refused(number: int) -> int:
    """SECCOMP_RET_ERRNO with `number`."""
    return 0x00050000 | number


def _judge(program: bytes, arch: int, number: int, first_argument: int = 0) -> int:
    """What the kernel would do with one syscall under `program`, a classic BPF filter."""
    data = struct.pack("<IIQ6Q", number, arch, 0, first_argument, 0, 0, 0, 0, 0)
    steps = list(struct.iter_unpack("<HBBI", program))
    at = loaded = 0
    while True:
        code, then, otherwise, value = steps[at]
        at += 1
        match code:
            case 0x20:  # load a word of the syscall's data
                loaded = int.from_bytes(data[value : value + 4], "little")
            case 0x15:  # jump on equal
                at += then if loaded == value else otherwise
            case 0x35:  # jump on at least
                at += then if loaded >= value else otherwise
            case 0x06:  # return
                return value
            case _:
                pytest.fail(f"an instruction the test does not know: {code:#x}")


@pytest.mark.parametrize(
    ("syscall", "verdict"),
    [
        ((X86_64, SOCKET, socket.AF_UNIX), ALLOWED),
        ((X86_64, SOCKET, socket.AF_INET), ALLOWED),
        ((X86_64, SOCKET, socket.AF_INET6), ALLOWED),
        ((X86_64, SOCKET, socket.AF_NETLINK), ALLOWED),
        ((X86_64, SOCKET, socket.AF_VSOCK), _refused(errno.EAFNOSUPPORT)),
        ((X86_64, SOCKET, socket.AF_PACKET), _refused(errno.EAFNOSUPPORT)),
        ((X86_64, SOCKET, socket.AF_UNSPEC), _refused(errno.EAFNOSUPPORT)),
        ((X86_64, SOCKET, 38), _refused(errno.EAFNOSUPPORT)),
        ((X86_64, SOCKET, 1 << 32 | socket.AF_VSOCK), _refused(errno.EAFNOSUPPORT)),
        ((X86_64, SOCKET, 1 << 32 | socket.AF_UNIX), ALLOWED),
        ((X86_64, IO_URING_SETUP, 8), _refused(errno.ENOSYS)),
        ((X86_64, X32_BIT | SOCKET, socket.AF_UNIX), _refused(errno.ENOSYS)),
        ((X86_64, X32_BIT | EXECVE, 0), _refused(errno.ENOSYS)),
        ((X86_64, READ, 0), ALLOWED),
        ((X86_64, EXECVE, 0), ALLOWED),
        ((I386, READ, 0), 0x80000000),
        ((I386, SOCKET, socket.AF_UNIX), 0x80000000),
    ],
    ids=[
        "unix",
        "inet",
        "inet6",
        "netlink",
        "vsock",
        "packet",
        "unspecified",
        "algorithms",
        "vsock-high-bits",
        "unix-high-bits",
        "io-uring",
        "x32-socket",
        "x32-execve",
        "read",
        "execve",
        "i386-read",
        "i386-socket",
    ],
)
def test_the_filter_the_box_gets_judges_each_syscall(
    box: ModuleType,
    root: Path,
    tmp_path: Path,
    syscall: tuple[int, int, int],
    verdict: int,
) -> None:
    box.run_boxed(root, root, ["true"], env=ENV, timeout=WAIT)
    [program] = (tmp_path / "bin").glob("seccomp-*")

    assert _judge(program.read_bytes(), *syscall) == verdict


def test_the_fake_applies_the_filter_to_the_command_and_its_children(
    box: ModuleType, root: Path
) -> None:
    """So that a test of a later task, or `preflight` under the fake, meets the filter itself."""
    probe = (
        "import socket, sys\n"
        "for family, kind in ((socket.AF_VSOCK, 1), (socket.AF_PACKET, 3), (socket.AF_UNIX, 1)):\n"
        "    try:\n"
        "        socket.socket(family, kind).close()\n"
        "        print(0)\n"
        "    except OSError as error:\n"
        "        print(error.errno)\n"
    )

    done = box.run_boxed(
        root, root, ["sh", "-c", f'{PYTHON} -c "$PROBE"'], env={**ENV, "PROBE": probe}, timeout=WAIT
    )

    refused = str(errno.EAFNOSUPPORT).encode()
    assert done.stdout.split() == [refused, refused, b"0"]


def test_the_fake_runs_nothing_without_a_filter(root: Path, tmp_path: Path) -> None:
    done = subprocess.run(
        [tmp_path / "bin/bwrap", "--unshare-all", "--", "touch", root / "ran"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=WAIT,
        check=False,
    )

    assert done.returncode != 0
    assert b"--seccomp" in done.stderr
    assert not (root / "ran").exists()


def test_no_descriptor_of_a_run_stays_open_or_reaches_the_command(
    box: ModuleType, root: Path
) -> None:
    before = os.listdir("/proc/self/fd")

    done = box.run_boxed(
        root,
        root,
        ["ls", "/proc/self/fd"],
        env=ENV,
        timeout=WAIT,
        read_only=box.forwarder_bind(root / "door.sock"),
    )

    assert os.listdir("/proc/self/fd") == before
    assert done.stdout.split() == [b"0", b"1", b"2", b"3"]  # 3 is what `ls` reads with


def test_the_descriptors_of_an_argv_are_closed_after_its_block(box: ModuleType, root: Path) -> None:
    with box.box_argv(root, root, ["true"]) as boxed:
        held = boxed.pass_fds
        [program] = held
        assert boxed.argv[boxed.argv.index("--seccomp") + 1] == str(program)

    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(program)


def test_the_box_gets_the_forwarder_as_a_copy_that_names_no_path_of_the_harness(
    box: ModuleType, root: Path
) -> None:
    sock = root / "door.sock"

    with box.box_argv(root, root, ["true"], read_only=box.forwarder_bind(sock)) as boxed:
        at = boxed.argv.index("--ro-bind-data")
        descriptor = int(boxed.argv[at + 1])
        copy = os.pread(descriptor, 1 << 20, 0)

    assert boxed.argv[at + 2] == str(root / "forward.py")
    assert descriptor in boxed.pass_fds
    assert copy == (EVALS / "pilot/forward.py").read_bytes()
    assert not any(str(REPO) in word for word in boxed.argv)


def test_without_bwrap_nothing_runs(
    box: ModuleType, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    with pytest.raises(box.BoxError, match="bwrap"):
        box.run_boxed(root, root, ["/usr/bin/touch", str(root / "ran")], env=ENV, timeout=WAIT)

    assert not (root / "ran").exists()


def test_a_box_started_outside_the_main_thread_is_refused(box: ModuleType, root: Path) -> None:
    raised: list[BaseException] = []

    def start() -> None:
        try:
            box.run_boxed(root, root, ["true"], env=ENV, timeout=WAIT)
        except box.BoxError as error:
            raised.append(error)

    thread = threading.Thread(target=start)
    thread.start()
    thread.join(WAIT)

    assert len(raised) == 1
    assert "main thread" in str(raised[0])


def test_a_boxed_command_gets_only_the_given_environment_and_returns_its_output(
    box: ModuleType, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOT_FOR_THE_BOX", "x")
    script = 'cat; echo "$GIVEN-$NOT_FOR_THE_BOX"; pwd; printf "\\377" >&2; exit 3'

    done = box.run_boxed(
        root, root, ["sh", "-c", script], env={**ENV, "GIVEN": "yes"}, timeout=WAIT
    )

    assert done.returncode == 3
    assert done.stdout == f"yes-\n{root}\n".encode()
    assert done.stderr == b"\xff"


def test_a_boxed_command_reads_the_given_stdin_once(box: ModuleType, root: Path) -> None:
    script = "cat; cat /proc/self/fd/0"  # a file behind stdin could be opened and read again

    done = box.run_boxed(root, root, ["sh", "-c", script], env=ENV, timeout=WAIT, stdin=b"a word\n")

    assert done.stdout == b"a word\n"


def test_more_stdin_than_a_pipe_takes_at_once_is_refused(box: ModuleType, root: Path) -> None:
    too_much = b"x" * (select.PIPE_BUF + 1)

    with pytest.raises(box.BoxError, match="stdin"):
        box.run_boxed(root, root, ["true"], env=ENV, timeout=WAIT, stdin=too_much)


def test_a_boxed_command_past_its_time_is_gone_with_its_detached_child(
    box: ModuleType, root: Path
) -> None:
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        box.run_boxed(
            root, root, _detacher(root, "echo started; exec sleep 60"), env=ENV, timeout=3
        )

    assert raised.value.output == b"started\n"
    assert _ready(root).exists()
    _wait_until(lambda: not _running(_mark(root)), "the detached child to end")


def test_a_detached_child_does_not_outlive_a_command_that_ended(
    box: ModuleType, root: Path
) -> None:
    done = box.run_boxed(root, root, _detacher(root, "exit 0"), env=ENV, timeout=WAIT)

    assert done.returncode == 0
    assert _ready(root).exists()
    _wait_until(lambda: not _running(_mark(root)), "the detached child to end")


def test_a_box_whose_harness_is_killed_is_gone_with_its_detached_child(root: Path) -> None:
    harness = (
        "import sys; from pathlib import Path\n"
        f"sys.path.insert(0, {str(EVALS)!r})\n"
        "from pilot.box import run_boxed\n"
        f"run_boxed(Path({str(root)!r}), Path({str(root)!r}), "
        f"{_detacher(root, 'exec sleep 60')!r}, env={ENV!r}, timeout=60)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-B", "-c", harness],
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(_ready(root).exists, "the boxed child")
        assert _running(_mark(root))  # or the wait below would prove nothing
    finally:
        os.kill(process.pid, signal.SIGKILL)
        process.wait(WAIT)

    _wait_until(lambda: not _running(_mark(root)), "the detached child to end")


# The door


def test_the_door_passes_the_one_host_and_records_the_rest(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    with box.door(path, allowed=api) as refused:
        with _knock(path, f"CONNECT {api}") as (client, head):
            assert head.startswith(b"HTTP/1.1 200 ")
            client.sendall(b"ping")
            assert client.recv(4) == b"ping"
        assert refused == []
        for request in ("CONNECT github.com:443", "GET http://example.invalid/"):
            with _knock(path, request) as (_, head):
                assert head.startswith(b"HTTP/1.1 403 ")

    assert refused == ["github.com:443", "http://example.invalid/"]


def test_the_door_refuses_another_method_to_the_allowed_host(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    with box.door(path, allowed=api) as refused, _knock(path, f"GET {api}") as (_, head):
        assert head.startswith(b"HTTP/1.1 403 ")

    assert refused == [api]


def test_the_door_passes_on_what_came_with_the_request(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    with box.door(path, allowed=api), socket.socket(socket.AF_UNIX) as client:
        client.settimeout(WAIT)
        client.connect(str(path))
        client.sendall(f"CONNECT {api} HTTP/1.1\r\n\r\nearly".encode())
        _read_head(client)

        assert client.recv(5) == b"early"


def test_the_door_takes_a_head_in_pieces_with_much_behind_it(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    behind = b"x" * 20_000
    with box.door(path, allowed=api), socket.socket(socket.AF_UNIX) as client:
        client.settimeout(WAIT)
        client.connect(str(path))
        client.sendall(f"CONNECT {api} HTTP/1.1\r\n".encode())
        _wait_until(lambda: _unread(client) == 0, "the door to read the first piece")
        client.sendall(b"\r\n" + behind)

        assert _read_head(client).startswith(b"HTTP/1.1 200 ")
        echoed = b""
        while len(echoed) < len(behind):
            echoed += client.recv(65536) or pytest.fail("the tunnel closed early")

    assert echoed == behind


def test_the_door_answers_502_when_the_host_cannot_be_reached(box: ModuleType, root: Path) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))  # bound and not listening: a connection is refused
        target = f"127.0.0.1:{taken.getsockname()[1]}"
        path = root / "door.sock"
        with box.door(path, allowed=target) as refused, _knock(path, f"CONNECT {target}") as knock:
            assert knock[1].startswith(b"HTTP/1.1 502 ")

    assert refused == []


@pytest.mark.parametrize("sent", [b"", b"CONNECT", b"x" * 20_000], ids=["nothing", "cut", "long"])
def test_a_request_without_an_end_is_dropped(
    box: ModuleType, root: Path, api: str, sent: bytes
) -> None:
    path = root / "door.sock"
    with box.door(path, allowed=api) as refused, socket.socket(socket.AF_UNIX) as client:
        client.settimeout(WAIT)
        client.connect(str(path))
        with contextlib.suppress(OSError):
            client.sendall(sent)
            client.shutdown(socket.SHUT_WR)
            assert client.recv(1) == b""

    assert refused == []


def test_the_door_closes_what_is_still_open_and_takes_its_socket_away(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    path.touch()  # a left-over at the socket's path does not stop the door
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(WAIT)
        with box.door(path, allowed=api):
            client.connect(str(path))
            client.sendall(f"CONNECT {api} HTTP/1.1\r\n\r\n".encode())
            _read_head(client)

        assert client.recv(1) == b""
    assert not path.exists()


def test_a_folder_at_the_sockets_path_is_a_box_error(box: ModuleType, root: Path, api: str) -> None:
    (root / "door.sock").mkdir()

    with (
        pytest.raises(box.BoxError, match="door cannot be opened"),
        box.door(root / "door.sock", allowed=api),
    ):
        pass


def test_a_folder_put_at_the_sockets_path_does_not_replace_the_runs_result(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"
    with box.door(path, allowed=api):
        path.unlink()
        path.mkdir()


def test_a_folder_put_at_the_sockets_path_does_not_replace_the_runs_error(
    box: ModuleType, root: Path, api: str
) -> None:
    path = root / "door.sock"

    def fail_inside() -> None:
        with box.door(path, allowed=api):
            path.unlink()
            path.mkdir()
            raise ValueError("the run's own")

    with pytest.raises(ValueError, match="the run's own"):
        fail_inside()


# The forwarder


def test_two_forwarders_run_at_once_and_pass_on_the_exit_code(
    box: ModuleType, root: Path, api: str
) -> None:
    session = (
        "import os, socket, sys, time\n"
        "from pathlib import Path\n"
        "name, target, code, meet = sys.argv[1:]\n"
        "port = int(os.environ['HTTPS_PROXY'].rpartition(':')[2])\n"
        "client = socket.create_connection(('127.0.0.1', port), timeout=10)\n"
        "client.sendall(f'CONNECT {target} HTTP/1.1\\r\\n\\r\\n'.encode())\n"
        "head = b''\n"
        "while not head.endswith(b'\\r\\n\\r\\n'):\n"
        "    head += client.recv(1) or sys.exit(9)\n"
        "client.sendall(name.encode())\n"
        "print(port, client.recv(100).decode(), flush=True)\n"
        "(Path(meet) / name).touch()\n"
        "deadline = time.monotonic() + 10\n"
        "while len(list(Path(meet).iterdir())) < 2:\n"
        "    if time.monotonic() > deadline:\n"
        "        sys.exit(8)\n"
        "    time.sleep(0.01)\n"
        "sys.exit(int(code))\n"
    )
    meet = root / "meet"
    meet.mkdir()
    env = {**ENV, "HTTPS_PROXY": "http://127.0.0.1:{port}"}
    with contextlib.ExitStack() as open_now:
        processes = []
        for name, code in (("one", "3"), ("two", "4")):
            own = root / name
            own.mkdir()
            sock = own / "door.sock"
            open_now.enter_context(box.door(sock, allowed=api))
            command = box.forwarded(sock, [PYTHON, "-c", session, name, api, code, str(meet)])
            boxed = open_now.enter_context(
                box.box_argv(own, own, command, read_only=box.forwarder_bind(sock))
            )
            out = open_now.enter_context(tempfile.TemporaryFile())
            process = subprocess.Popen(
                boxed.argv,
                stdin=subprocess.DEVNULL,
                stdout=out,
                env=env,
                pass_fds=boxed.pass_fds,
                start_new_session=True,
            )
            open_now.callback(process.wait, WAIT)
            open_now.callback(process.terminate)
            processes.append((process, out))

        codes = [process.wait(WAIT * 2) for process, _ in processes]
        outputs = []
        for _, out in processes:
            out.seek(0)
            outputs.append(out.read().decode().split())

    assert codes == [3, 4]
    assert [name for _, name in outputs] == ["one", "two"]
    assert outputs[0][0] != outputs[1][0]


def test_the_forwarder_pipes_its_port_to_the_socket(
    box: ModuleType, forward: ModuleType, root: Path, api: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = (
        "import os, socket, sys\n"
        "port = int(os.environ['PROXY'].split(':')[1])\n"
        "with socket.create_connection(('127.0.0.1', port), timeout=10) as client:\n"
        "    client.sendall(f'CONNECT {sys.argv[1]} HTTP/1.1\\r\\n\\r\\nping'.encode())\n"
        "    client.shutdown(socket.SHUT_WR)\n"
        "    with client.makefile('rb') as answer:\n"
        "        sys.exit(0 if answer.read().endswith(b'ping') else 1)\n"
    )
    monkeypatch.setenv("PROXY", "127.0.0.1:{port}")
    path = root / "door.sock"

    with box.door(path, allowed=api):
        code = forward.main([str(path), "--", sys.executable, "-c", session, api])

    assert code == 0


def test_the_forwarder_hands_on_the_named_descriptors(forward: ModuleType, root: Path) -> None:
    read, write = os.pipe()
    with open(write, "wb") as pipe:
        pipe.write(b"handed on")
    script = f"import os, pathlib; pathlib.Path('{root}/got').write_bytes(os.read({read}, 100))"

    code = forward.main(
        [str(root / "door.sock"), f"--fd={read}", "--", sys.executable, "-c", script]
    )

    assert code == 0
    assert (root / "got").read_bytes() == b"handed on"
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(read)  # the forwarder keeps no copy of its own


@pytest.mark.parametrize(
    ("script", "code"),
    [
        ("trap 'exit 7' TERM; kill -TERM $PPID; while :; do sleep 0.02; done", 7),
        ("kill -KILL $$", 128 + signal.SIGKILL),
    ],
    ids=["passes-term-on", "died-by-a-signal"],
)
def test_the_forwarder_passes_signals_on_and_exits_with_the_code(
    forward: ModuleType, root: Path, script: str, code: int
) -> None:
    before = signal.getsignal(signal.SIGTERM)

    assert forward.main([str(root / "door.sock"), "--", "sh", "-c", script]) == code
    assert signal.getsignal(signal.SIGTERM) == before


def test_the_forwarded_command_runs_the_forwarder_and_names_the_descriptors(
    box: ModuleType, root: Path
) -> None:
    argv = box.forwarded(root / "door.sock", ["claude", "-p"], fds=(7, 9))

    assert argv == [
        "/usr/bin/python3",
        "-I",
        str(root / "forward.py"),
        str(root / "door.sock"),
        "--fd=7",
        "--fd=9",
        "--",
        "claude",
        "-p",
    ]
    assert box.forwarder_bind(root / "door.sock") == {
        EVALS / "pilot/forward.py": root / "forward.py"
    }
