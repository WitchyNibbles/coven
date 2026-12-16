import { spawnSync } from "node:child_process";

/** The refusal printed when the run is not inside the `unshare -rn` namespace. */
export const NAMESPACE_MESSAGE = "not in a network namespace: run npm run e2e";

/** Interface names from the text of /proc/net/dev (it follows the reader's network namespace). */
export function interfaceNames(procNetDev: string): string[] {
  return procNetDev
    .split("\n")
    .slice(2)
    .map((line) => line.split(":")[0]?.trim() ?? "")
    .filter((name) => name !== "");
}

export function onlyLoopback(procNetDev: string): boolean {
  const names = interfaceNames(procNetDev);
  return names.length === 1 && names[0] === "lo";
}

/** `ip link set` answers at once; ten seconds is a call that is stuck. */
const LOOPBACK_TIMEOUT_MS = 10_000;

/**
 * A fresh namespace has `lo` down; the fake model and the servers listen on it. stdin is
 * /dev/null and the call is stopped after `timeoutMs` (a stopped call counts as failed).
 */
export function bringLoopbackUp(
  timeoutMs: number = LOOPBACK_TIMEOUT_MS,
): boolean {
  const run = spawnSync("ip", ["link", "set", "lo", "up"], {
    stdio: "ignore",
    timeout: timeoutMs,
  });
  return run.status === 0;
}
