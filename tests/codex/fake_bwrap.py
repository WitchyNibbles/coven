"""A stand-in for bubblewrap, for the one use the probe makes of it: a command with a folder of its
own at /etc/codex.

It mounts nothing. In the words of the command that folder's real path takes the place of
/etc/codex, and python that of the machine's own, which can be too old for the hook. FAKE_ETC tells
`fake_codex.py` where the folder is.

Run it as `python -I fake_bwrap.py ARGS... -- COMMAND...`.
"""

import os
import subprocess
import sys


def main(argv: list[str]) -> None:
    end = argv.index("--")
    options, command = argv[:end], argv[end + 1 :]
    if "/etc/codex" in options:
        etc = options[options.index("/etc/codex") - 1]
        os.environ["FAKE_ETC"] = etc
        command = [
            word.replace("/etc/codex", etc).replace("/usr/bin/python3", sys.executable)
            for word in command
        ]
    raise SystemExit(subprocess.run(command, check=False).returncode)


if __name__ == "__main__":
    main(sys.argv[1:])
