// Unit tests for the panel's state logic, run from the plugin folder:
//   node test_update_model.mjs
import assert from "node:assert/strict"
import { createRequire } from "node:module"
import { test } from "node:test"

const require = createRequire(import.meta.url)
const Model = require("./UpdateModel.js")

const NOW = 1_800_000_000_000
const base = { count: 0, scanning: false, updating: false, failed: [], checkedAt: NOW - 120000, now: NOW }
const view = (extra) => Model.overview({ ...base, ...extra })

test("up to date is claimed only after a check where every source answered", () => {
  assert.equal(view({}).title, "Up to date")
  assert.equal(view({}).meta, "Checked 2 min ago")
  assert.equal(view({ checkedAt: 0 }).state, "checking")
  assert.equal(view({ failed: ["AUR"] }).state, "failed")
  assert.equal(view({ failed: ["System", "AUR", "Flatpak user"], checkedAt: 0 }).title, "Couldn't check for updates")
})

test("a failed check never reaches the bar as up to date", () => {
  const failed = ["AUR"]
  assert.equal(Model.tooltip(view({ failed }), "", failed), "Couldn't check everything")
  assert.equal(Model.tooltip(view({ failed, count: 3 }), "", failed), "3 updates ready\nCouldn't check AUR")
})

test("a failed check keeps the last full check time instead of claiming now", () => {
  assert.equal(view({ failed: ["AUR"], checkedAt: NOW - 3 * 3600000 }).meta, "Last full check 3 h ago")
  assert.equal(view({ failed: ["AUR"], checkedAt: 0 }).meta, "No full check yet")
})

test("a source that failed keeps its rows and the others are replaced", () => {
  const old = [{ source: "System", id: "vim" }, { source: "AUR", id: "zap" }]
  const next = [{ source: "System", id: "git" }]
  assert.deepEqual(Model.mergeRows(old, next, ["AUR"]).map(r => r.id), ["git", "zap"])
  assert.deepEqual(Model.mergeRows(old, next, []).map(r => r.id), ["git"])
})

test("updating wins over the count", () => {
  assert.equal(view({ updating: true, count: 4 }).title, "Updating")
  assert.equal(view({ count: 1 }).title, "1 update ready")
})

test("packages changing after the last check ask for a new one, once they settle", () => {
  const at = (msAgo) => (NOW - msAgo) / 1000
  assert.equal(Model.needsCheck({ changed: at(20000) }, NOW - 60000, NOW), true)
  assert.equal(Model.needsCheck({ changed: at(3000) }, NOW - 60000, NOW), false)
  assert.equal(Model.needsCheck({ changed: at(90000) }, NOW - 60000, NOW), false)
  assert.equal(Model.needsCheck({ phase: "running", changed: at(20000) }, NOW - 60000, NOW), false)
  assert.equal(Model.needsCheck({ phase: "failed", finished: at(20000) }, NOW - 60000, NOW), true)
})

test("a pending reboot is the tooltip unless an update is running", () => {
  assert.equal(Model.tooltip(view({ count: 2 }), "Kernel updated", []), "Kernel updated")
  assert.equal(Model.tooltip(view({ updating: true }), "Kernel updated", []), "Updating")
})

test("both Flatpak installations read as one name", () => {
  assert.equal(Model.joinNames(Model.failedGroups(["System", "Flatpak user", "Flatpak system"])), "System and Flatpak")
})

test("ago covers minutes, hours and days", () => {
  assert.equal(Model.ago(NOW - 5000, NOW), "just now")
  assert.equal(Model.ago(NOW - 90 * 60000, NOW), "1 h ago")
  assert.equal(Model.ago(NOW - 50 * 3600000, NOW), "2 d ago")
})
