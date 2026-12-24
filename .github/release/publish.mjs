import { analyzeCommits } from "@semantic-release/commit-analyzer";
import semanticRelease, { getLogger, resolveConfig } from "@semantic-release/core";
import { publish, verifyConditions } from "@semantic-release/github";
import { generateNotes } from "@semantic-release/release-notes-generator";
import { firstVersion, git, rules } from "./version.mjs";

// Compose only the GitHub release hooks. No npm publishing or comments on issues/PRs.
export async function release(cwd, expected, github = { verifyConditions, publish }) {
  const { stdout, stderr } = process;
  const context = {
    cwd, stdout, stderr, env: { ...process.env },
    envCi: { branch: "master", isPr: false },
    logger: getLogger({ stdout, stderr }),
  };
  const { options, plugins } = await resolveConfig(context, {
    branches: ["master"],
    plugins: [[{ analyzeCommits }, rules], [{ generateNotes }, rules], github],
  }, { buildPlugins: true });

  // Core otherwise starts at 1.0.0. This repository predates its first Git tag.
  const analyze = plugins.analyzeCommits;
  plugins.analyzeCommits = ctx => ctx.lastRelease.version ? analyze(ctx) : "major";
  plugins.verifyRelease = async ({ lastRelease, nextRelease }) => {
    if (!lastRelease.version) {
      context.logger.log("Using MROYABOT initial version %s", firstVersion);
      nextRelease.version = firstVersion;
      nextRelease.gitTag = nextRelease.name = "v" + firstVersion;
    }
    if (nextRelease.version !== expected) {
      throw new Error("Release version differs from tested image. Re-run the workflow.");
    }
  };
  return semanticRelease({ context: { ...context, options }, plugins });
}

if (import.meta.main) {
  const { GITHUB_EVENT_NAME, GITHUB_REF, GITHUB_SHA, APP_VERSION } = process.env;
  if (GITHUB_EVENT_NAME !== "push" || GITHUB_REF !== "refs/heads/master") {
    throw new Error("Only master pushes can publish releases.");
  }
  const cwd = process.cwd();
  const remoteHead = git(cwd, "ls-remote", "--exit-code", "origin", "refs/heads/master").split("\t")[0];
  if (remoteHead !== GITHUB_SHA || git(cwd, "rev-parse", "HEAD") !== GITHUB_SHA) {
    console.log("Skipping superseded master build.");
  } else {
    await release(cwd, APP_VERSION);
  }
}
