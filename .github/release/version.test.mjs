import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";
import { release } from "./publish.mjs";
import { git, plan } from "./version.mjs";

function repository(t) {
  const root = mkdtempSync(join(tmpdir(), "mroyabot-version-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const cwd = join(root, "checkout");
  git(root, "init", "-q", "--bare", "-b", "master", "remote.git");
  git(root, "init", "-q", "-b", "master", "checkout");
  git(cwd, "config", "user.email", "test@example.invalid");
  git(cwd, "config", "user.name", "Test");
  git(cwd, "config", "commit.gpgSign", "false");
  git(cwd, "remote", "add", "origin", pathToFileURL(join(root, "remote.git")).href);
  const commit = message => git(cwd, "commit", "-q", "--allow-empty", "-m", message);
  commit("chore: initial import");
  return { cwd, commit };
}

test("development builds and Conventional Commits", async t => {
  const { cwd, commit } = repository(t);
  assert.deepEqual(await plan(cwd, false, "15"), { version: "4.0.0-dev.15", publish: false });
  git(cwd, "tag", "v4.0.0");
  assert.deepEqual(await plan(cwd, true, "16"), { version: "4.0.0", publish: false });
  commit("docs: update README");
  assert.deepEqual(await plan(cwd, true, "17"), { version: "4.0.1", publish: true });
  commit("fix(api): validate schedule");
  assert.equal((await plan(cwd, false, "18")).version, "4.0.1-dev.18");
  assert.deepEqual(await plan(cwd, true, "19"), { version: "4.0.1", publish: true });
  commit("feat: show version");
  assert.equal((await plan(cwd, true, "20")).version, "4.1.0");
  commit("refactor: remove legacy format\n\nBREAKING CHANGE: new payload");
  assert.equal((await plan(cwd, true, "21")).version, "5.0.0");
  assert.equal(git(cwd, "tag"), "v4.0.0");
});

test("a merge without Conventional Commits publishes one patch, only on master", async t => {
  const { cwd, commit } = repository(t);
  git(cwd, "tag", "v4.2.0");
  git(cwd, "switch", "-q", "-c", "feature/webapp-booking");
  commit("Add saved routes, shared sign-in and direct booking to the Telegram Mini App");
  commit("Switch WebApp banners on Minsk time and add Telegram welcome assets");
  git(cwd, "switch", "-q", "master");
  git(cwd, "merge", "--no-ff", "-m", "Merge pull request #4 from example/feature/webapp-booking",
    "feature/webapp-booking");
  git(cwd, "push", "-q", "-u", "origin", "master", "--tags");

  assert.deepEqual(await plan(cwd, false, "18"), { version: "4.2.1-dev.18", publish: false });
  assert.deepEqual(await plan(cwd, true, "19"), { version: "4.2.1", publish: true });
  const published = [];
  const github = { async publish(_, { nextRelease }) { published.push(nextRelease.gitTag); } };
  await release(cwd, "4.2.1", github);
  assert.equal(git(cwd, "ls-remote", "--tags", "origin", "v4.2.1").split("\t")[0],
    git(cwd, "rev-parse", "HEAD"));
  assert.deepEqual(await plan(cwd, true, "20"), { version: "4.2.1", publish: false });
  await release(cwd, "4.2.1", github);
  assert.deepEqual(published, ["v4.2.1"]);
});

test("explicit release skips do not trigger the patch fallback", async t => {
  const { cwd, commit } = repository(t);
  git(cwd, "tag", "v4.2.0");
  commit("feat: experimental flag [skip release]");
  commit("Update docs [release skip]");
  assert.deepEqual(await plan(cwd, true, "20"), { version: "4.2.1-dev.20", publish: false });
  commit("Update dependencies");
  assert.deepEqual(await plan(cwd, true, "21"), { version: "4.2.1", publish: true });
});

test("semantic-release tags only the tested master version on an isolated Git remote", async t => {
  const { cwd, commit } = repository(t);
  const published = [];
  const github = {
    async publish(_, { nextRelease }) {
      published.push(nextRelease.gitTag);
      assert.ok(nextRelease.notes.includes(nextRelease.version));
    },
  };
  for (const [message, expected] of [
    ["feat: modernize bot", "4.0.0"],
    ["fix: normalize seats", "4.0.1"],
    ["feat: new menu", "4.1.0"],
    ["feat!: change storage format", "5.0.0"],
  ]) {
    commit(message);
    git(cwd, "push", "-q", "-u", "origin", "master");
    assert.equal((await plan(cwd, true, "1")).version, expected);
    await release(cwd, expected, github);
    assert.equal(published.at(-1), "v" + expected);
    assert.equal(git(cwd, "ls-remote", "--tags", "origin", "v" + expected).split("\t")[0],
      git(cwd, "rev-parse", "HEAD"));
  }
  await release(cwd, "5.0.0", github);
  assert.equal(published.length, 4);
});
