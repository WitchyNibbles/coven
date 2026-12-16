"""A parent that runs a command through one of coven's runners, for `test_parent_signal.py`.

    python3 parent_signal_probe.py RUNNER MODE FOLDER

The command writes its pid and its member's pid to FOLDER, signals this parent from the inside and
then keeps running, so the test reads what the runner did about the signal from this parent's exit
status and from the pids. MODE is the signal (`term`, `hup`, `int`) and what this parent had
installed for it before it ran the runner (nothing, or `handler`, or `ignore`).
"""

import importlib.util
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import FrameType, ModuleType

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

SIGNALS = {"term": "TERM", "hup": "HUP", "int": "INT"}
KEEPS_RUNNING = (
    'sleep 30 & echo $! > "$1/member"; echo $$ > "$1/leader"; kill -{signal} $PPID; wait'
)
SIGNALS_THEN_ENDS = 'echo $$ > "$1/leader"; kill -{signal} $PPID; sleep 0.5; echo finished'

Run = Callable[[Sequence[str]], object]


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def runner(name: str) -> Run:
    if name == "coven.proc":
        from coven import proc

        return lambda argv: proc.run_reaped(argv, timeout=30)
    if name == "hook_support":
        support = load(REPO / "hooks" / "hook_support.py", "probe_hook_support")
        return lambda argv: support.run_reaped(argv, timeout=30)
    if name == "check_stages":
        stages = load(REPO / "standard" / "check_stages.py", "probe_check_stages")
        return lambda argv: stages.run_group(argv, cwd=".", stage="probe")
    if name == "start_group":
        from coven import proc

        def guarded(argv: Sequence[str]) -> object:
            with proc.signals_end_group() as guard:
                process = proc.start_group(argv)
                guard.arm(process.pid)
                return process.wait(timeout=30)

        return guarded
    raise SystemExit(f"unknown runner {name}")


def main(arguments: Sequence[str]) -> int:
    name, mode, folder = arguments
    signal_name, _, installed = mode.partition("+")
    signum = getattr(signal, f"SIG{SIGNALS[signal_name]}")
    marker = Path(folder) / "handler"
    if installed == "handler":

        def handler(received: int, _frame: FrameType | None) -> None:
            marker.write_text(f"{received}\n")

        signal.signal(signum, handler)
    elif installed == "ignore":
        signal.signal(signum, signal.SIG_IGN)
    script = SIGNALS_THEN_ENDS if installed == "ignore" else KEEPS_RUNNING
    command = ["sh", "-c", script.format(signal=SIGNALS[signal_name]), "sh", folder]
    try:
        run = runner(name)
        result = run(command)
    except KeyboardInterrupt:
        print("interrupted", flush=True)
        return 0
    print(f"survived {result!r}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
