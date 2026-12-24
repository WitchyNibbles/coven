"""The data of the path tests (`test_path_walk.py` and the tests of each guard that reads a path): the
ways to name the current folder, and the commands that keep the answer they have. Texts only: no
test runs one in a shell."""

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


def links(base: Path) -> dict[str, str]:
    """Make the links in the folder `base` of a made-up home, and give each one's spelling of the
    current folder."""
    (base / "to-cwd").symlink_to("/proc/self/cwd")
    (base / "to-to-cwd").symlink_to(base / "to-cwd")
    (base / "nested").mkdir()
    (base / "nested" / "relative").symlink_to("../to-cwd")
    (base / "to-proc").symlink_to("/proc")
    (base / "to-fd").symlink_to("/dev/fd")
    return {
        "link": f"{base}/to-cwd",
        "link-to-link": f"{base}/to-to-cwd",
        "relative-link": f"{base}/nested/relative",
        "link-to-proc": f"{base}/to-proc/self/cwd",
        "link-to-fd": f"{base}/to-fd/../cwd",
    }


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
