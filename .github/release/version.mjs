import { execFileSync } from "node:child_process";
import { appendFileSync } from "node:fs";
import { analyzeCommits as analyzeConventionalCommits } from "@semantic-release/commit-analyzer";
import semver from "semver";

export const firstVersion = "4.0.0";
export const rules = { preset: "conventionalcommits" };

// Both the image build and semantic-release must choose the same release type.
// The caller excludes explicit release skips before invoking this hook.
export async function analyzeCommits(config, context) {
  if (!context.commits.length) return null;
  return (await analyzeConventionalCommits(config, context)) || "patch";
}

export function git(cwd, ...args) {
  return execFileSync("git", args, { cwd, encoding: "utf8" }).trim();
}

// Preview without contacting the remote. Fork PRs and feature builds only need read access.
export async function plan(cwd, stable, runNumber) {
  if (!/^[1-9]\d*$/.test(runNumber)) throw new Error("Invalid Actions run number");
  const tags = git(cwd, "tag", "--merged", "HEAD", "--list", "v*")
    .split("\n")
    .filter(tag => /^v\d+\.\d+\.\d+$/.test(tag) && semver.valid(tag))
    .sort(semver.rcompare);
  const last = tags[0];
  let next = firstVersion;
  if (last) {
    const history = git(cwd, "log", "-z", "--format=%H%n%B", last + "..HEAD");
    const commits = history.split("\0").filter(Boolean).map(entry => ({
      hash: entry.slice(0, entry.indexOf("\n")),
      message: entry.slice(entry.indexOf("\n") + 1).trim(),
    })).filter(({ message }) => !/\[skip\s+release]|\[release\s+skip]/i.test(message));
    const bump = await analyzeCommits(rules, { cwd, commits, logger: { log() {} } });
    if (stable && !bump && git(cwd, "rev-parse", last + "^{}") === git(cwd, "rev-parse", "HEAD")) {
      return { version: last.slice(1), publish: false };
    }
    next = semver.inc(last, bump || "patch");
    stable = stable && Boolean(bump);
  }
  return { version: stable ? next : next + "-dev." + runNumber, publish: stable };
}

if (import.meta.main) {
  const { GITHUB_EVENT_NAME, GITHUB_REF, GITHUB_RUN_NUMBER, GITHUB_OUTPUT } = process.env;
  const stable = GITHUB_EVENT_NAME === "push" && GITHUB_REF === "refs/heads/master";
  const { version, publish } = await plan(process.cwd(), stable, GITHUB_RUN_NUMBER);
  console.log("MROYABOT " + version);
  appendFileSync(GITHUB_OUTPUT, "version=" + version + "\npublish=" + publish + "\n");
}
