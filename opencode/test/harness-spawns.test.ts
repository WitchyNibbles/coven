import assert from "node:assert/strict";
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { endSleepers } from "./e2e/hierarchy/checks.ts";
import { bringLoopbackUp } from "./harness/namespace.ts";
import { gitRepo } from "./pm-gm-world.ts";

/**
 * A folder with a first-on-PATH fake `name` that records its stdin in `stdin` and then runs
 * `body`; `PATH` is put back, and the folder removed, by `done`.
 */
function fakeTool(name: string, body: string) {
  const root = mkdtempSync(join(tmpdir(), "coven-spawns-"));
  const bin = join(root, "bin");
  mkdirSync(bin);
  writeFileSync(
    join(bin, name),
    `#!/bin/sh\nreadlink /proc/self/fd/0 > ${join(root, "stdin")}\n${body}\n`,
  );
  chmodSync(join(bin, name), 0o755);
  const saved = process.env["PATH"];
  process.env["PATH"] = `${bin}:${saved ?? ""}`;
  return {
    stdin: () => readFileSync(join(root, "stdin"), "utf8").trim(),
    done: () => {
      process.env["PATH"] = saved;
      rmSync(root, { recursive: true, force: true });
    },
  };
}

await test("bringLoopbackUp reads /dev/null and reports the exit status", () => {
  const fake = fakeTool("ip", "exit 0");
  try {
    assert.equal(bringLoopbackUp(), true);
    assert.equal(fake.stdin(), "/dev/null");
  } finally {
    fake.done();
  }
});

await test("bringLoopbackUp stops a call that hangs and says it failed", () => {
  const fake = fakeTool("ip", "exec sleep 30");
  const began = Date.now();
  try {
    assert.equal(bringLoopbackUp(300), false);
    assert.ok(Date.now() - began < 3000);
  } finally {
    fake.done();
  }
});

await test("endSleepers reads /dev/null and stops a pkill that hangs", () => {
  const fake = fakeTool("pkill", "exec sleep 30");
  const began = Date.now();
  try {
    endSleepers(300);
    assert.ok(Date.now() - began < 3000);
    assert.equal(fake.stdin(), "/dev/null");
  } finally {
    fake.done();
  }
});

await test("gitRepo runs git init with stdin from /dev/null", () => {
  const fake = fakeTool("git", "exit 0");
  try {
    assert.ok(gitRepo().startsWith(tmpdir()));
    assert.equal(fake.stdin(), "/dev/null");
  } finally {
    fake.done();
  }
});

await test("gitRepo stops a git that hangs and reports it", () => {
  const fake = fakeTool("git", "exec sleep 30");
  const began = Date.now();
  try {
    assert.throws(() => gitRepo(300), /git init failed/);
    assert.ok(Date.now() - began < 3000);
  } finally {
    fake.done();
  }
});
