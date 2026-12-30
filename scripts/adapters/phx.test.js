// Tests for the OpenCode adapter, .opencode/plugins/phx.js. They call it with a stand-in
// for OpenCode; scripts/ci/smoke_opencode.py runs it in the real one.

import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, describe, it, mock } from "node:test";

import plugin, { readScalar, readSkill, readSkills } from "../../.opencode/plugins/phx.js";

const REPO_SKILLS = resolve(import.meta.dirname, "../../skills");

/** Every directory under skills/ that holds a skill, sorted. */
const shippedSkills = () =>
  readdirSync(REPO_SKILLS)
    .filter((name) => existsSync(join(REPO_SKILLS, name, "SKILL.md")))
    .sort();

/** @type {string} */
let dir;
/** @type {import("node:test").Mock<typeof console.error>} */
let errors;

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "phx-adapter-"));
  errors = mock.method(console, "error", () => {});
});

afterEach(() => {
  rmSync(dir, { force: true, recursive: true });
  mock.restoreAll();
});

/**
 * Write a skill to the temporary directory.
 *
 * @param {string} name
 * @param {string} text
 */
const write = (name, text) => {
  mkdirSync(join(dir, name));
  writeFileSync(join(dir, name, "SKILL.md"), text);
};

/**
 * Run the plugin's setup against a stand-in for OpenCode, and return the skills it adds.
 *
 * @param {(skill: any) => void} [refuse]
 */
const setup = async (refuse = () => {}) => {
  /** @type {any[]} */
  const added = [];
  const editor = {
    add: (/** @type {any} */ skill) => {
      refuse(skill);
      added.push(skill);
    },
  };
  const ctx = { skill: { transform: async (/** @type {any} */ edit) => edit(editor) } };
  await plugin.setup(/** @type {any} */ (ctx));
  return added;
};

describe("readScalar", () => {
  for (const [form, text, expected] of [
    ["plain text, colons and quotes included", 'Use when: "x" - y ', 'Use when: "x" - y'],
    ["double quotes with escapes", '"a \\"b\\" \\\\ c"', 'a "b" \\ c'],
    ["single quotes with a doubled one", "'it''s'", "it's"],
  ]) {
    it(`reads ${form}`, () => assert.equal(readScalar(text), expected));
  }

  it("refuses a block scalar, whose text is on the lines below", () => {
    for (const marker of [">", ">-", "|"]) assert.throws(() => readScalar(marker), /on one line/);
  });
});

describe("readSkill", () => {
  it("returns the body without its frontmatter", () => {
    write("one", "---\nname: one\ndescription: Use it.\n---\n\n# One\n\n---\nEnd\n");
    assert.deepEqual(readSkill(dir, "one"), {
      content: "\n# One\n\n---\nEnd\n",
      description: "Use it.",
      id: "one",
      name: "one",
      path: join(dir, "one", "SKILL.md"),
    });
  });
});

describe("readSkill, on a file with Windows line endings", () => {
  it("reads it the same way", () => {
    write("one", "---\r\nname: one\r\ndescription: Use it.\r\n---\r\nBody\r\n");
    const { content, description } = readSkill(dir, "one");
    assert.deepEqual({ content, description }, { content: "Body\r\n", description: "Use it." });
  });
});

describe("readSkills", () => {
  it("keeps the good skills and reports each bad one", () => {
    write("broken", "no frontmatter\n");
    write("good", "---\ndescription: Good.\n---\nBody\n");
    write("nameless", "---\nname: nameless\n---\nBody\n");
    mkdirSync(join(dir, "empty"));
    writeFileSync(join(dir, "stray.md"), "not a skill\n");
    assert.deepEqual(readSkills(dir).map(({ id }) => id), ["good"]);
    assert.deepEqual(
      errors.mock.calls.map(({ arguments: [what] }) => what).sort(),
      ["broken", "empty", "nameless"].map((name) => `[phx] skipped the skill ${name}:`),
    );
  });
});

describe("plugin", () => {
  it("registers every skill the repository ships", async () => {
    const added = await setup();
    assert.deepEqual(added.map(({ id }) => id).sort(), shippedSkills());
    assert.equal(errors.mock.callCount(), 0);
  });

  it("registers the rest when OpenCode refuses one skill", async () => {
    const [refused, ...rest] = shippedSkills();
    const added = await setup(({ id }) => {
      if (id === refused) throw new Error("refused");
    });
    assert.deepEqual(added.map(({ id }) => id).sort(), rest);
    assert.equal(errors.mock.callCount(), 1);
  });

  it("reports a failure instead of throwing it into OpenCode", async () => {
    await plugin.setup(/** @type {any} */ ({}));
    assert.equal(errors.mock.callCount(), 1);
  });
});
