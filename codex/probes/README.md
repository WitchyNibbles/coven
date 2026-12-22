# Native Codex runtime probe

Checks what the installed Codex CLI does with hooks, tool denial, custom roles,
child agents and resume. Run it from the repo root:

```sh
uv run python codex/probes/native_runtime.py
```

It needs Linux, `codex` and `node` on `PATH`, and about half a minute. It needs no
login and spends no quota. The results recorded so far are from Codex CLI 0.179.0,
in [the capability report](../../docs/research/2026-12-20-codex-native-capabilities.md).

## Reading the output

One line per case, then a count. It exits 1 if any case fails.

`PASS` means the CLI behaved as recorded. It does not always mean a call was
stopped: the two `exit2-silent` cases pass when the call was **not** blocked, and
their line says so.

A `NOTE refused an outbound request` line means the CLI tried to reach a host
other than the probe. The probe refused it, and the case fails. Check the config in
`native_runtime.py` against the CLI version in the first line of the output.

No such line does not prove that nothing went out. The probe sees only requests
that honour the proxy variables. A direct connection, or one to another service on
`127.0.0.1`, goes unnoticed.

## What a run touches

Each case gets a new scratch directory under the system temporary directory, with
its own `HOME`, `CODEX_HOME`, project and hook, and removes it afterwards. The CLI
gets only the variables the probe sets, a fake key and a provider on `127.0.0.1`.
Your `~/.codex`, login and settings are not used. Hook trust is bypassed for the
scratch hook alone.

After each CLI process the probe looks in `/proc` for anything still using the
scratch directory. It kills what it finds, looks again until it finds nothing,
names each one on a `NOTE` line and fails the case. It does the same when the run
ends on a timeout, Ctrl-C, `SIGTERM` or `SIGHUP`, and removes the scratch
directory. If it cannot remove it, it names the directory on a `NOTE` line and
fails the case.

A signal that arrives during this cleanup waits until it is done, which takes a few
seconds at most, and then ends the probe. `SIGKILL` and `SIGQUIT` (Ctrl-\) end the
probe at once and skip the cleanup. Two signals that each land in the few
instructions before a cleanup starts can skip it too.

## Files

- `native_runtime.py`: the scratch setup, the CLI runs and the cases.
- `native_provider.py`: the scripted provider and what it answers.
- `native_checks.py`: what each observation must show.

The unit tests are in `tests/codex/test_native_probe.py` and do not need Codex.
