/**
 * Run by harness-reaping.test.ts as `node test/harness-exit-script.ts <member-file> <how>`: starts
 * a server group with the harness, waits until its member exists, then ends this process the way
 * `how` says (exit, SIGTERM or SIGINT). The harness must not leave the group. Without arguments it
 * does nothing, so `node --test` loads it as a no-op.
 */
import { existsSync, readFileSync } from "node:fs";

import { spawnGroup } from "./harness/process.ts";

const [, , file, how] = process.argv;

if (file !== undefined && how !== undefined) {
  spawnGroup("sh", ["-c", `sleep 30 & echo $! > ${file}; wait`], {
    cwd: process.cwd(),
    env: { PATH: process.env["PATH"] ?? "" },
  });
  while (!existsSync(file) || !readFileSync(file, "utf8").endsWith("\n")) {
    await new Promise((done) => setTimeout(done, 20));
  }
  if (how === "exit") {
    process.exit(0);
  } else {
    process.kill(process.pid, how);
    await new Promise((done) => setTimeout(done, 5000));
  }
}
