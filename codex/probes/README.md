# Native Codex runtime probe

Checks what the installed Codex CLI does with hooks, tool denial, custom roles,
child agents, resume and fork. It also checks what a failed hook does, what a
plugin's hooks need before they run, which calls no `PreToolUse` hook sees, and
what the sandbox protects. Run it from the repo root:

```sh
uv run python codex/probes/native_runtime.py
```

It needs Linux, `codex` and `node` on `PATH`, and a minute or two. It needs no
login and spends no quota. The results recorded so far are from Codex CLI 0.179.0,
in [the capability report](../../docs/research/2026-12-20-codex-native-capabilities.md).

## Reading the output

One line per case, then a count. It exits 1 if any case fails.

`PASS` means the CLI behaved as recorded. It does not always mean a call was
stopped. A line that starts with `NOT BLOCKED` passes when the call ran, and one
with `NOT SEEN` passes when something ran that no `PreToolUse` hook was shown.
These are gaps a guard on Codex has to live with or close.

A `NOTE refused an outbound request` line means the CLI tried to reach a host
other than the probe. The probe refused it, and the case fails. Check the config in
`native_runtime.py` against the CLI version in the first line of the output.

The `plugin-*` cases are the exception. With plugins on, the CLI asks for
`github.com`, `api.github.com` and `chatgpt.com`. The probe refuses those three as
well, but they do not fail a plugin case and are not noted.

No such line does not prove that nothing went out. The probe sees only requests
that honour the proxy variables. A direct connection, or one to another service on
`127.0.0.1`, goes unnoticed.

## What a run touches

Each case gets new scratch directories under the system temporary directory, with
their own `HOME`, `CODEX_HOME`, project and hook, and removes them afterwards. The
CLI gets only the variables the probe sets, a fake key and a provider on
`127.0.0.1`. Your `~/.codex`, login and settings are not used, and a running Codex
daemon is not contacted. The machine's `/etc/codex` is still read, since a scratch
`HOME` and `CODEX_HOME` do not hide it: a `requirements.toml` there changes the
results.

Hook trust is bypassed for the scratch hooks alone. The `plugin-*` cases do not
bypass it. They install a plugin into the scratch home and trust its hooks there,
by asking `codex app-server` to write the scratch `config.toml`. The probe refuses
to do that for a `CODEX_HOME` outside its scratch directory.

`store-save` runs this repo's `bin/coven` against a scratch store and remote, so it
also needs `git`, and Python 3.12 or later as `/usr/bin/python3` or earlier in
the rule's `PATH`. The project holds a `platform.py`, an `os.py` and a `coven.py`
that write the store when python imports them outside the sandbox; the rule's line
must import none of them. It also plants a `bash` first on Codex's `PATH`. With a login
shell other than bash, zsh or sh, Codex starts its command lines and its hooks
with that one. A hook runs outside the sandbox, so the planted `bash` writes the
store even without the rule, and under the rule it runs with the line as well.
The case expects exactly that, and expects neither when the account's login shell
is bash, zsh or sh.

`hook-path` installs coven's own package from `codex/content`, trusts its hook
and plants `sh`, `python3` and `git` first on Codex's `PATH`. The hook starts
with a fixed `PATH`, so none of them may run in it, and the model must still get
the memory. It needs Python 3.12 or later as `python3` in that `PATH`.

`sandbox-protects` runs its command a second time with `danger-full-access`, to
show that the command works when nothing stops it. It writes only inside the
scratch directory.

After each `codex exec` and `codex plugin` process, and before it removes a
directory, the probe looks in `/proc` for anything still using it. It kills what
it finds, looks again until it finds nothing, names each one on a `NOTE` line and
fails the case. It does the same when the run ends on a timeout, Ctrl-C,
`SIGTERM` or `SIGHUP`, and removes the scratch directory. If it cannot remove it,
it names the directory on a `NOTE` line and fails the case.

A signal that arrives during this cleanup waits until it is done, which takes a few
seconds at most, and then ends the probe. `SIGKILL` and `SIGQUIT` (Ctrl-\) end the
probe at once and skip the cleanup. Two signals that each land in the few
instructions before a cleanup starts can skip it too.

## Files

- `native_runtime.py`: the scratch setup and plugin, the CLI runs and the cases.
- `native_provider.py`: the scripted provider and what it answers.
- `native_checks.py`: what each observation must show.

The unit tests are in `tests/codex/test_native_probe.py` and do not need Codex.
