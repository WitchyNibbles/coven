import assert from "node:assert/strict";
import type { ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";

import { exec, spawnGroup, stop } from "./harness/process.ts";

const ENV = { PATH: process.env["PATH"] ?? "" };

/** Whether `pid` still runs; a zombie is dead (its parent, or init, reaps it in a moment). */
function alive(pid: number): boolean {
  try {
    const stat = readFileSync(`/proc/${pid}/stat`, "latin1");
    const state = stat.slice(stat.lastIndexOf(")") + 2).charAt(0);
    return state !== "Z" && state !== "X";
  } catch {
    return false;
  }
}

async function diesWithin(pid: number, ms: number): Promise<boolean> {
  for (let waited = 0; alive(pid) && waited < ms; waited += 20) {
    await sleep(20);
  }
  return !alive(pid);
}

/** A folder the script writes its member's pid into; the member is killed whatever happens. */
function scratch() {
  const root = mkdtempSync(join(tmpdir(), "coven-harness-"));
  const file = join(root, "member");
  return {
    root,
    file,
    member: () => Number(readFileSync(file, "utf8").trim()),
    cleanup: () => {
      if (existsSync(file)) {
        try {
          process.kill(Number(readFileSync(file, "utf8").trim()), "SIGKILL");
        } catch {
          // already gone
        }
      }
      rmSync(root, { recursive: true, force: true });
    },
  };
}

/** Waits until the script has written its member's pid. */
async function memberOf(world: ReturnType<typeof scratch>): Promise<number> {
  for (let waited = 0; waited < 3000; waited += 20) {
    if (
      existsSync(world.file) &&
      readFileSync(world.file, "utf8").endsWith("\n")
    ) {
      return world.member();
    }
    await sleep(20);
  }
  throw new Error("the script did not write its member");
}

await test("exec reads /dev/null and leaves no member the command started", async () => {
  const world = scratch();
  try {
    const done = await exec(
      "sh",
      [
        "-c",
        `sleep 30 & echo $! > ${world.file}; readlink /proc/self/fd/0; echo done`,
      ],
      { cwd: world.root, env: ENV, timeoutMs: 5000 },
    );
    assert.equal(done.out, "/dev/null\ndone\n");
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("exec past its timeout kills the whole group, members included", async () => {
  const world = scratch();
  try {
    const began = Date.now();
    const done = await exec(
      "sh",
      ["-c", `sleep 30 & echo $! > ${world.file}; wait`],
      { cwd: world.root, env: ENV, timeoutMs: 400 },
    );
    assert.ok(Date.now() - began < 3000);
    assert.equal(done.code, null);
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("stop kills the group of a server, grandchild included", async () => {
  const world = scratch();
  const server = spawnGroup(
    "sh",
    ["-c", `sleep 30 & echo $! > ${world.file}; wait`],
    { cwd: world.root, env: ENV },
  );
  try {
    const member = await memberOf(world);
    await stop(server);
    assert.ok(await diesWithin(member, 2000));
    assert.ok(!alive(server.pid ?? 0));
  } finally {
    world.cleanup();
  }
});

await test("stop sends KILL to the group after the grace when the leader ignores TERM", async () => {
  const world = scratch();
  const server = spawnGroup(
    "sh",
    [
      "-c",
      `trap '' TERM; sleep 30 & echo $! > ${world.file}; while true; do sleep 1; done`,
    ],
    { cwd: world.root, env: ENV },
  );
  try {
    const member = await memberOf(world);
    const began = Date.now();
    await stop(server, 300);
    assert.ok(Date.now() - began < 3000);
    assert.ok(await diesWithin(member, 2000));
    assert.ok(!alive(server.pid ?? 0));
  } finally {
    world.cleanup();
  }
});

/** Waits until the leader has exited (its `close` may already be past). */
async function ended(child: ChildProcess): Promise<void> {
  for (let waited = 0; waited < 3000; waited += 20) {
    if (child.exitCode !== null || child.signalCode !== null) {
      return;
    }
    await sleep(20);
  }
  throw new Error("the leader did not exit");
}

await test("a leader that exits takes the members it left, and stop after it is harmless", async () => {
  const world = scratch();
  const server = spawnGroup(
    "sh",
    ["-c", `sleep 30 & echo $! > ${world.file}`],
    {
      cwd: world.root,
      env: ENV,
    },
  );
  try {
    const member = await memberOf(world);
    await ended(server);
    assert.ok(await diesWithin(member, 2000));
    await stop(server);
  } finally {
    world.cleanup();
  }
});

await test("a server is spawned with stdin from /dev/null and its own session", async () => {
  const world = scratch();
  const out = join(world.root, "out");
  const server = spawnGroup(
    "sh",
    [
      "-c",
      `readlink /proc/self/fd/0 > ${out}; ps -o pid=,pgid= -p $$ >> ${out}`,
    ],
    { cwd: world.root, env: ENV },
  );
  try {
    await ended(server);
    const [stdin, ids] = readFileSync(out, "utf8").trim().split("\n");
    assert.equal(stdin, "/dev/null");
    const [pid, pgid] = (ids ?? "").trim().split(/\s+/);
    assert.equal(pid, pgid);
    assert.equal(Number(pid), server.pid);
  } finally {
    world.cleanup();
  }
});

for (const how of ["exit", "SIGTERM", "SIGINT", "SIGHUP"]) {
  await test(`a harness that ends by ${how} leaves no server group behind`, async () => {
    const world = scratch();
    try {
      const run = await exec(
        process.execPath,
        ["test/harness-exit-script.ts", world.file, how],
        { cwd: process.cwd(), env: ENV, timeoutMs: 10_000 },
      );
      assert.equal(run.code, how === "exit" ? 0 : null, run.err);
      assert.ok(await diesWithin(world.member(), 2000));
    } finally {
      world.cleanup();
    }
  });
}
