"""The data of the path tests (`test_path_walk.py` and the tests of each guard that reads a path): the
ways to name the current folder, and the commands that keep the answer they have. Texts only: no
test runs one in a shell."""

import os
from pathlib import Path

# The current folder of the process that opens the path, by name; `<pid>` stands for the test's own
# process.
CURRENT_FOLDER: dict[str, str] = {
    "proc-self": "/proc/self/cwd",
    "two-slashes": "//proc/self/cwd",
    "three-slashes": "///proc/self/cwd",
    "inner-slashes": "/proc//self//cwd",
    "inner-dot": "/proc/./self/./cwd",
    "trailing-dot": "/proc/self/cwd/.",
    "thread-self": "/proc/thread-self/cwd",
    "thread-self-up": "/proc/thread-self/../../cwd",
    "task-up": "/proc/self/task/../cwd",
    "task-pid": "/proc/self/task/<pid>/cwd",
    "pid": "/proc/<pid>/cwd",
    "net-up": "/proc/net/../cwd",
    "mounts-up": "/proc/mounts/../cwd",
    "fd-up": "/dev/fd/../cwd",
    "two-slashes-fd-up": "//dev/fd/../cwd",
    "dot-fd-up": "/dev/./fd/../cwd",
    "shm-up": "/dev/shm/../fd/../cwd",
    "open-file-up": "/dev/fd/3/../../cwd",
    "stdin-up": "/dev/stdin/../../cwd",
    "stdout-up": "/dev/stdout/../../cwd",
}


# The same by a link, from the folder the links are in (`links`).
BY_A_LINK: dict[str, str] = {
    "link": "to-cwd",
    "link-to-link": "to-to-cwd",
    "relative-link": "nested/relative",
    "link-to-proc": "to-proc/self/cwd",
    "link-to-fd": "to-fd/../cwd",
}
SPELLINGS = (*CURRENT_FOLDER, *BY_A_LINK)


def spellings(base: Path) -> dict[str, str]:
    """Each way to name the current folder, by its name in SPELLINGS; its links are made in `base`."""
    named = {name: text.replace("<pid>", str(os.getpid())) for name, text in CURRENT_FOLDER.items()}
    return {**named, **links(base)}


def links(base: Path) -> dict[str, str]:
    """Make the links in the folder `base` of a made-up home, and give each one's spelling of the
    current folder."""
    (base / "to-cwd").symlink_to("/proc/self/cwd")
    (base / "to-to-cwd").symlink_to(base / "to-cwd")
    (base / "nested").mkdir()
    (base / "nested" / "relative").symlink_to("../to-cwd")
    (base / "to-proc").symlink_to("/proc")
    (base / "to-fd").symlink_to("/dev/fd")
    return {name: f"{base}/{path}" for name, path in BY_A_LINK.items()}


# Commands that name /dev, /proc or two slashes and change nothing that is protected.
HARMLESS: list[str] = [
    "echo x > /dev/null",
    "echo x > /dev/stdout",
    "echo x > /dev/stderr",
    "echo x > /dev/tty",
    "echo x >&2",
    "mytool 2>&1",
    "echo x > /dev/shm/x",
    "cat /proc/cpuinfo > /tmp/x",
    "ls -l /proc/self/fd",
    "sort < /dev/stdin",
    "mytool --stat /proc/self/status > /tmp/x",
    "mytool --config /dev/stdin < x",
    "mytool --out /dev/stdout",
    "mytool -o /dev/fd/1",
    "diff <(a) <(b)",
    "echo x > //tmp/a.txt",
]
