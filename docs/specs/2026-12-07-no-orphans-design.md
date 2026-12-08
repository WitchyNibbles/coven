# No orphaned processes

## Why

On 2026-12-07 about 24,000 orphaned `bash`, `sh` and `cat` processes filled the process table of
the user's machine. Every command failed with "Cannot fork" and the PM sessions crashed. They came
from bash-proving probes: generated guard lines such as `bash -c 'exec < <(echo x); true <(cat)'`
run in real bash. A process-substitution child blocks on an inherited stdin that never closes,
and a `&` job outlives the shell that started it. Both are re-parented to init and never end.

The user, verbatim: "coven should never leave orphans neither in its running pc or remote servers".

## The rule

Every process coven starts, in its runtime, hooks, checks, tests, benches, CI scripts and the
instructions it gives agents, is reaped:

1. stdin is `/dev/null` unless the caller writes the process's input;
2. it runs in its own session (so its own process group);
3. it has a timeout;
4. when the call ends, by success, failure, timeout or exception, the whole group is killed;
5. on a remote host, a command runs under `timeout` and leaves no process of its own running (no
   `&`, `nohup` or `setsid`); a service started through systemd or docker is fine.

A long-lived server coven starts on purpose (`opencode serve`) is a group too: its stop kills the
group, not just the leader.

## What we found (audit at f728956)

Reproduced on this machine:
- `bash -c 'cat <(cat)'` with an inherited open stdin never exits, and leaves 2 processes behind.
  With stdin from `/dev/null` it exits and leaves none.
- `bash -c 'sleep 30 & true'` leaves the `sleep`, whatever stdin is. A group kill at the end
  takes it.
- `setsid sleep 30 &` and `nohup … & disown` leave a process outside the group. A Linux child
  subreaper (`prctl(PR_SET_CHILD_SUBREAPER)`) adopts them, and a sweep of the adopted children,
  repeated until none is left, takes them.

coven's checked-in code runs no generated bash outside two fixed-input tests and the PM shell
wrapper. The wrapper (`hooks/pm-shell-isolate.sh`) runs each command as the first process of its
own PID namespace with `--kill-child`, so the kernel kills everything left when it ends. The
probes that leaked were agents' scratch scripts, written to briefs that said "prove it in real
bash" and gave no rule for how.

coven runs no `ssh`, `scp` or `rsync` itself. Remote commands reach a host only as production steps
a PM writes and the GM or the PM runs.

Sites that can leave a child, by risk:
- HIGH: `src/coven/opencode/canary.py` (`opencode serve`, stop kills the leader only);
  `src/coven/opencode/install.py` `_run_npm` (npm lifecycle scripts survive its timeout; stdin
  inherited).
- MED: `src/coven/opencode/serve.py` stop (`kill`, not `killpg`); `opencode/src/guard.ts`
  `runChild` (kills `sh`, and the `python3` that `hooks/fail-closed.sh` started lives on);
  `src/coven/pm/rows.py`, `src/coven/project.py`, `standard/check*.py` runners, `bench/hook_cost.py`,
  `tests/support.py` `npm ci`, `opencode/test/harness/{process,server,enter}.ts`,
  `ci/install-smoke/run.sh`, the two real-bash tests (`tests/hooks/test_deny_secrets.py`,
  `tests/hooks/test_shell_words.py`).
- LOW (timeout already, stdin inherited): the hooks' `git` calls, `src/coven/memory/store.py`,
  `claude --version` probes, `src/coven/opencode/runtime.py`.

## Design

- **One runner per runtime.** `src/coven/proc.py` gives `run_reaped` (rules 1-4) and `stop_group`
  (TERM the group, wait, KILL the group) to the CLI. The hooks run as `python3 -I` from the plugin
  folder and cannot import `coven`, so `hooks/hook_support.py` gets the same `run_reaped`. One
  shared test runs both against the same cases. The TypeScript plugin spawns `detached` and kills
  `-pid`.
- **Tests and probes.** `tests/reaping.py` makes the test process a child subreaper, sweeps its
  adopted children, and gives `bash_proof(lines)`, the one way coven's tests and agents run
  generated lines in real bash. It can be called as a script, so an agent proving a guard hole
  uses it instead of writing its own. A session fixture fails the run if any adopted process is
  still alive when the tests end.
- **Checks.** The `standard/` runners run each tool in its own session, kill the group on any
  exit, and stop a stage after a timeout (default 3600 s, `COVEN_CHECK_STAGE_TIMEOUT`).
- **Agents.** The implementer, reviewer, final reviewer and explorer prompts say that every
  process an agent starts ends before it reports. The PM and manager instructions say that a
  production step's remote command runs under `timeout` and leaves no process of its own running;
  a service started through systemd or docker is fine.

## Non-goals

- The PM shell wrapper keeps its stdin: the PID namespace already reaps everything it starts, and
  a test pins that.
- No cgroup work: a group plus a subreaper sweep covers every leak reproduced.
- Child subreaper is Linux only. Elsewhere the group kill applies and the sweep is skipped.

## Rulings

- Three copies of `run_reaped` in Python (`coven.proc`, `hooks/hook_support.py`, and the `git`
  call inline in `hooks/memory_pre_commit.py`). The hooks cannot import the CLI package, and the
  memory pre-commit hook is copied alone into a store's `.git/hooks`, so it cannot import
  `hook_support` either. One test runs the first two on the same cases; the third has its own cases
  for the ones that matter (stdin, member killed, member holding the output, timeout, interrupt).
  The TypeScript plugin has its own (`opencode/src/reaped.ts`, `guard.ts`). If wrong, it costs one
  merge later.
- Check stages time out after 3600 s by default, not without limit. A longer suite sets
  `COVEN_CHECK_STAGE_TIMEOUT`. If wrong, a very long suite needs the variable.
