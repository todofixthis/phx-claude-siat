// OpenCode's V2 plugin: registers every skill under skills/. Hand-written (ADR 041).
// It imports nothing from a package, because OpenCode installs none for it.

import { readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

/** @typedef {import("@opencode/plugin").Skill.Info} SkillInfo */

const PLUGIN_ROOT = resolve(fileURLToPath(import.meta.url), "../../..");
const SKILLS_DIR = join(PLUGIN_ROOT, "skills");

const RE_DESCRIPTION = /^description: *(.+)$/m;
const RE_FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/;

/**
 * Report a failure in OpenCode's log. Nothing here may throw into OpenCode, which would
 * disable the plugin, and every skill with it.
 *
 * @param {string} what
 * @param {unknown} error
 */
const report = (what, error) => console.error(`[phx] ${what}:`, error);

/**
 * Read a one-line YAML scalar: plain, or in single or double quotes. It refuses a block
 * scalar, and doesn't know comments: the smoke test catches a skill OpenCode reads otherwise.
 *
 * @param {string} text
 * @returns {string}
 */
export const readScalar = (text) => {
  const value = text.trim();
  if (/^[>|]/.test(value)) throw new Error(`put this value on one line: ${value}`);
  if (value.startsWith('"')) return JSON.parse(value);
  if (value.startsWith("'")) return value.slice(1, -1).replaceAll("''", "'");
  return value;
};

/**
 * Read one skill as OpenCode describes it. The ID is the directory's name, as it is when
 * OpenCode finds a skill by itself.
 *
 * @param {string} skillsDir
 * @param {string} id
 * @returns {SkillInfo}
 */
export const readSkill = (skillsDir, id) => {
  const path = join(skillsDir, id, "SKILL.md");
  const [, frontmatter, content] = readFileSync(path, "utf8").match(RE_FRONTMATTER) ?? [];
  const description = frontmatter?.match(RE_DESCRIPTION)?.[1];
  if (content === undefined || !description) throw new Error(`${path} has no description`);
  const skill = { id, name: id, description: readScalar(description), path, content };
  // OpenCode's types brand these strings, and only its own package can make a branded one
  return /** @type {SkillInfo} */ (/** @type {unknown} */ (skill));
};

/**
 * Read every skill in a directory, reporting and leaving out any that can't be read.
 *
 * @param {string} skillsDir
 * @returns {SkillInfo[]}
 */
export const readSkills = (skillsDir) =>
  readdirSync(skillsDir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .flatMap(({ name }) => {
      try {
        return [readSkill(skillsDir, name)];
      } catch (error) {
        report(`skipped the skill ${name}`, error);
        return [];
      }
    });

/** @type {import("@opencode/plugin").Plugin.Plugin} */
const plugin = {
  id: "phx",
  setup: async (ctx) => {
    try {
      const skills = readSkills(SKILLS_DIR);
      await ctx.skill.transform((editor) => {
        for (const skill of skills) {
          try {
            editor.add(skill);
          } catch (error) {
            report(`OpenCode refused the skill ${skill.id}`, error);
          }
        }
      });
    } catch (error) {
      report("could not register the skills", error);
    }
  },
};

export default plugin;
