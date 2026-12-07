import { spawn } from "node:child_process";

/**
 * Kills every process of the group that `group` leads. Nothing here may throw: the callers run it
 * where a throw is uncaught or would leave a promise unsettled, and every way the kill can fail
 * (the group is already empty, one member is not ours to signal) leaves nothing more to do. The
 * leader may be reaped before this runs, so its id could in theory be reused first; Linux hands
 * out ids in sequence, so the risk is negligible.
 */
export function killGroup(group: number): void {
  try {
    process.kill(-group, "SIGKILL");
  } catch {
    // an empty group (ESRCH), a member we may not signal (EPERM): nothing more to do
  }
}

export interface Reaped {
  stdout: string;
  stderr: string;
}

export interface ReapedOptions {
  /** Added as is: the child gets exactly this environment; none leaves it the server's own. */
  env?: NodeJS.ProcessEnv;
  timeoutMs: number;
}

/**
 * Runs `command` to its end, or to `timeoutMs`, and leaves no process of its group behind: stdin
 * is /dev/null, the child leads a group of its own (`detached`), and the group is killed when the
 * child exits, times out or fails to start. Resolves with the output of a clean exit; rejects
 * with an Error for a failed one (`code`, `stdout` and `stderr` on it), a timeout (the same, with a
 * `code` of null and the output so far) or a command that cannot start.
 */
export function runReaped(
  command: string,
  args: readonly string[],
  options: ReapedOptions,
): Promise<Reaped> {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      detached: true,
      stdio: ["ignore", "pipe", "pipe"],
      ...(options.env === undefined ? {} : { env: options.env }),
    });
    let stdout = "";
    let stderr = "";
    let over = false;
    const finish = (outcome: Error | undefined): void => {
      if (over) {
        return;
      }
      over = true;
      clearTimeout(timer);
      if (child.pid !== undefined) {
        killGroup(child.pid);
      }
      if (outcome === undefined) {
        resolve({ stdout, stderr });
      } else {
        reject(outcome);
      }
    };
    const timer = setTimeout(() => {
      finish(
        Object.assign(
          new Error(`${command} timed out after ${options.timeoutMs} ms`),
          { code: null, stdout, stderr },
        ),
      );
    }, options.timeoutMs);
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk: string) => {
      stdout += chunk;
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (chunk: string) => {
      stderr += chunk;
    });
    child.on("error", (error) => {
      finish(error);
    });
    // A member that outlives the leader would hold the pipes open, and `close` would wait for it.
    child.on("exit", () => {
      if (child.pid !== undefined) {
        killGroup(child.pid);
      }
    });
    child.on("close", (code, signal) => {
      finish(
        code === 0
          ? undefined
          : Object.assign(
              new Error(
                `${command} failed (${code === null ? `signal ${signal}` : `exit ${code}`})`,
              ),
              { code, stdout, stderr },
            ),
      );
    });
  });
}
