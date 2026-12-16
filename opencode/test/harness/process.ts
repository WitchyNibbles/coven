import { spawn } from "node:child_process";
import type { ChildProcess } from "node:child_process";
import { join } from "node:path";

import { killGroup } from "../../src/reaped.ts";

const GRACE_MS = 5000;

export interface Finished {
  code: number | null;
  out: string;
  err: string;
}

/** An environment built from nothing, so no key or setting of the caller reaches OpenCode. */
export function cleanEnv(home: string): Record<string, string> {
  return {
    PATH: process.env["PATH"] ?? "",
    HOME: home,
    XDG_CONFIG_HOME: join(home, ".config"),
    XDG_DATA_HOME: join(home, ".local", "share"),
    XDG_STATE_HOME: join(home, ".local", "state"),
    XDG_CACHE_HOME: join(home, ".cache"),
    TMPDIR: join(home, "tmp"),
    OPENCODE_DISABLE_AUTOUPDATE: "1",
  };
}

/** The group ids of the processes this one started and has not seen end. */
const live = new Set<number>();
let watching = false;

/** Kills every group still live: the harness is going away, and so must what it started. */
function killLive(): void {
  for (const group of live) {
    killGroup(group);
  }
  live.clear();
}

/** Once: on exit, and on a signal that would end the process with no exit event, kill `live`. */
function watchExit(): void {
  if (watching) {
    return;
  }
  watching = true;
  process.once("exit", killLive);
  for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"] as const) {
    process.once(signal, () => {
      killLive();
      process.kill(process.pid, signal);
    });
  }
}

/**
 * Starts a command as the leader of its own session, so its pid is the id of its group and `stop`
 * (or the end of this process) can kill the group. stdin is /dev/null, the output is piped. The
 * group is also killed when the leader exits, so a member it left cannot hold the pipes open.
 */
export function spawnGroup(
  command: string,
  args: readonly string[],
  options: { cwd: string; env: Record<string, string> },
): ChildProcess {
  watchExit();
  const child = spawn(command, args, {
    cwd: options.cwd,
    env: options.env,
    detached: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  const group = child.pid;
  if (group !== undefined) {
    live.add(group);
    child.once("exit", () => {
      killGroup(group);
    });
    child.once("close", () => {
      killGroup(group);
      live.delete(group);
    });
  }
  return child;
}

/** Runs a command to its end, or kills its group after `timeoutMs`; stdin is closed. */
export function exec(
  command: string,
  args: string[],
  options: { cwd: string; env: Record<string, string>; timeoutMs: number },
): Promise<Finished> {
  return new Promise((resolve, reject) => {
    const child = spawnGroup(command, args, options);
    let out = "";
    let err = "";
    child.stdout?.on("data", (part: Buffer) => {
      out += part.toString("utf8");
    });
    child.stderr?.on("data", (part: Buffer) => {
      err += part.toString("utf8");
    });
    const timer = setTimeout(() => {
      if (child.pid !== undefined) {
        killGroup(child.pid);
      }
    }, options.timeoutMs);
    child.once("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.once("close", (code) => {
      clearTimeout(timer);
      resolve({ code, out, err });
    });
  });
}

/**
 * SIGTERM to the group, then SIGKILL to the group after the grace period; resolves once the
 * leader is gone. A leader that already ended still has its group killed: a member may live on.
 */
export function stop(
  child: ChildProcess,
  graceMs: number = GRACE_MS,
): Promise<void> {
  const group = child.pid;
  if (group === undefined) {
    return Promise.resolve();
  }
  if (child.exitCode !== null || child.signalCode !== null) {
    killGroup(group);
    return Promise.resolve();
  }
  return new Promise((done) => {
    const killer = setTimeout(() => {
      killGroup(group);
    }, graceMs);
    child.once("close", () => {
      clearTimeout(killer);
      killGroup(group);
      done();
    });
    try {
      process.kill(-group, "SIGTERM");
    } catch {
      killGroup(group);
    }
  });
}
