/**
 * The entry of `npm run e2e`: runs test/e2e/main.ts inside `unshare -rn`, a user and network
 * namespace with only the loopback interface, so nothing OpenCode does can leave the machine.
 * It acts only when COVEN_E2E_ENTER=1, so `node --test` loads it as a no-op.
 */
import { spawnSync } from "node:child_process";

const NOT_AVAILABLE = 2;
const FAILED = 1;
// The probe ends at once. The run is the whole e2e, whose longest scenario sleeps 120 s; an hour
// is far above it and still ends a run that hangs.
const PROBE_TIMEOUT_MS = 10_000;
const RUN_TIMEOUT_MS = 3_600_000;

/** Runs the e2e entry in a fresh namespace and returns the exit status to use. */
function enter(argv: readonly string[]): number {
  const probe = spawnSync("unshare", ["-rn", "true"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    timeout: PROBE_TIMEOUT_MS,
  });
  if (probe.status !== 0) {
    const first =
      (probe.stderr ?? "").split("\n")[0] || (probe.error?.message ?? "");
    console.error(`unshare -rn is not available: ${first}`);
    return NOT_AVAILABLE;
  }
  const run = spawnSync(
    "unshare",
    ["-rn", "node", "test/e2e/main.ts", ...argv],
    {
      // stdin from /dev/null; the output stays on the terminal. `unshare` execs node, so the
      // namespace ends with it, and node's TERM handler (harness/process.ts) kills the groups it
      // started; SIGKILL would skip that handler. spawnSync sends `killSignal` once and cannot
      // escalate, so a node that ignored TERM would outlive the timeout: the gap is accepted.
      stdio: ["ignore", "inherit", "inherit"],
      env: { ...process.env, COVEN_E2E: "1" },
      timeout: RUN_TIMEOUT_MS,
      killSignal: "SIGTERM",
    },
  );
  return run.status ?? FAILED;
}

if (process.env["COVEN_E2E_ENTER"] === "1") {
  process.exitCode = enter(process.argv.slice(2));
}
