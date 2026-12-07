import assert from "node:assert/strict";
import {
  chmodSync,
  copyFileSync,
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
import { fileURLToPath } from "node:url";

import type { Payload } from "../src/deny-secrets.ts";
import { runHookScript } from "../src/guard.ts";

const HOOKS = fileURLToPath(new URL("../../hooks", import.meta.url));
const MEMBER_FILE = "COVEN_TEST_MEMBER";
const PAYLOAD: Payload = {
  tool_name: "Read",
  tool_input: { file_path: "a.txt" },
  cwd: "/work",
  hook_event_name: "PreToolUse",
};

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

function kill(pid: number): void {
  try {
    process.kill(pid, "SIGKILL");
  } catch {
    // already gone
  }
}

/** A plugin folder of its own, whose `hooks/` holds `files`; the guard names its member in `member`. */
function plugin(files: Record<string, string>) {
  const root = mkdtempSync(join(tmpdir(), "coven-guard-reaping-"));
  const file = join(root, "member");
  mkdirSync(join(root, "hooks"));
  for (const [name, text] of Object.entries(files)) {
    writeFileSync(join(root, "hooks", name), text);
    chmodSync(join(root, "hooks", name), 0o755);
  }
  return {
    root,
    member: () => Number(readFileSync(file, "utf8").trim()),
    env: { [MEMBER_FILE]: file },
    /** Kills the member whatever the test found, so that a failing test leaves no `sleep 30`. */
    cleanup: () => {
      if (existsSync(file)) {
        kill(Number(readFileSync(file, "utf8").trim()));
      }
      rmSync(root, { recursive: true, force: true });
    },
  };
}

await test("a guard that times out takes the member it started with it", async () => {
  const world = plugin({
    "fail-closed.sh": `sleep 30 & echo $! > "$${MEMBER_FILE}"\nwait\n`,
  });
  try {
    await assert.rejects(
      runHookScript(world.root, "x.py", [], PAYLOAD, 500, world.env),
      /guard timed out after 500 ms/,
    );
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("a guard that ends leaves no member behind", async () => {
  const world = plugin({
    "fail-closed.sh": `sleep 30 2>/dev/null &\necho $! > "$${MEMBER_FILE}"\nexit 0\n`,
  });
  try {
    await runHookScript(world.root, "x.py", [], PAYLOAD, 5000, world.env);
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});

await test("the python that fail-closed.sh starts dies with its timeout", async () => {
  const world = plugin({
    "hang.py": [
      "import os, subprocess",
      "member = subprocess.Popen(['sleep', '30'])",
      `open(os.environ['${MEMBER_FILE}'], 'w').write(str(member.pid))`,
      "member.wait()",
      "",
    ].join("\n"),
  });
  for (const name of ["fail-closed.sh", "launch.py"]) {
    copyFileSync(join(HOOKS, name), join(world.root, "hooks", name));
  }
  try {
    await assert.rejects(
      runHookScript(world.root, "hang.py", [], PAYLOAD, 2000, world.env),
      /guard timed out after 2000 ms/,
    );
    assert.ok(await diesWithin(world.member(), 2000));
  } finally {
    world.cleanup();
  }
});
