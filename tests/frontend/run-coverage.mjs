// Runs the jsdom suite under Node's built-in coverage, enforces 100% lines and
// branches on static/profiles.js and static/lora-slots.js, and fails if either
// file never appears in the coverage report (for example when it was not loaded).
import { spawnSync } from "node:child_process";

const result = spawnSync(
  process.execPath,
  [
    "--test",
    "--experimental-test-coverage",
    "--test-coverage-include=**/static/profiles.js",
    "--test-coverage-include=../../static/profiles.js",
    "--test-coverage-include=**/static/lora-slots.js",
    "--test-coverage-include=../../static/lora-slots.js",
    "--test-coverage-lines=100",
    "--test-coverage-branches=100",
  ],
  { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
);
if (result.error) throw result.error;
if (result.stdout) process.stdout.write(result.stdout);
if (result.stderr) process.stderr.write(result.stderr);
if (result.status !== 0) process.exit(result.status ?? 1);

const report = `${result.stdout}\n${result.stderr}`;
for (const name of ["profiles.js", "lora-slots.js"]) {
  const pattern = new RegExp(`(?:^|[\\s/\\\\])${name.replace(".", "\\.")}\\s*\\|`, "m");
  if (!pattern.test(report)) {
    console.error(`static/${name} is missing from the coverage report`);
    process.exit(1);
  }
}
