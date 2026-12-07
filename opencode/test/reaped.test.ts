import assert from "node:assert/strict";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";

import { gitTop } from "../src/pm/launch.ts";
import { killGroup, runReaped } from "../src/reaped.ts";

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

/** A folder with a `member` file the script writes its member's pid to; killed whatever happens. */
function scratch() {
  const root = mkdtempSync(join(tmpdir(), "coven-reaped-"));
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

await test("a command that times out is rejected and its members die with it", async () => {
  const world = scratch();
  try {
    await assert.rejects(
      runReaped("sh", ["-c", `sleep 30 & echo $! > ${world.file}; wait`], {
        timeoutMs: 400,
      }),
      /timed out after 400 ms/,
    );
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("a timeout carries the output captured so far, as a failure does", async () => {
  const world = scratch();
  try {
    await assert.rejects(
      runReaped(
        "sh",
        [
          "-c",
          `echo out; echo err >&2; sleep 30 & echo $! > ${world.file}; wait`,
        ],
        {
          timeoutMs: 600,
        },
      ),
      (error: unknown) =>
        error instanceof Error &&
        (error as { code?: unknown }).code === null &&
        (error as { stdout?: unknown }).stdout === "out\n" &&
        (error as { stderr?: unknown }).stderr === "err\n",
    );
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("a command that ends leaves no member behind", async () => {
  const world = scratch();
  try {
    const out = await runReaped(
      "sh",
      ["-c", `sleep 30 2>/dev/null & echo $! > ${world.file}; echo done`],
      { timeoutMs: 5000 },
    );
    assert.equal(out.stdout, "done\n");
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("the command's stdin is /dev/null", async () => {
  const out = await runReaped("sh", ["-c", "readlink /proc/self/fd/0"], {
    timeoutMs: 5000,
  });
  assert.equal(out.stdout.trim(), "/dev/null");
});

await test("a failing command is rejected with its stderr and code", async () => {
  await assert.rejects(
    runReaped("sh", ["-c", "echo no >&2; exit 3"], { timeoutMs: 5000 }),
    (error: unknown) =>
      error instanceof Error &&
      (error as { stderr?: unknown }).stderr === "no\n" &&
      (error as { code?: unknown }).code === 3,
  );
});

await test("a command that is not there is rejected", async () => {
  await assert.rejects(
    runReaped("coven-no-such-program", [], { timeoutMs: 5000 }),
  );
});

await test("killGroup on a group that is gone is not an error", () => {
  assert.doesNotThrow(() => {
    killGroup(2 ** 22 + 1);
  });
});

await test("killGroup swallows whatever the kill says", () => {
  assert.doesNotThrow(() => {
    killGroup(Number.NaN);
  });
});

await test("launch asks git the way every command is run: a member it leaves dies", async () => {
  const world = scratch();
  const bin = join(world.root, "bin");
  mkdirSync(bin);
  writeFileSync(
    join(bin, "git"),
    `#!/bin/sh\nsleep 30 2>/dev/null &\necho $! > ${world.file}\necho ${world.root}\n`,
  );
  chmodSync(join(bin, "git"), 0o755);
  const saved = process.env["PATH"];
  process.env["PATH"] = `${bin}:${saved ?? ""}`;
  try {
    assert.equal(await gitTop(world.root), world.root);
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    process.env["PATH"] = saved;
    world.cleanup();
  }
});
