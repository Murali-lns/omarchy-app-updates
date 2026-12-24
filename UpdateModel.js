// Pure state logic for the App Updates panel: what the headline, the bar and the
// list may claim. Locale-free and `now` is passed in, so node can test it
// (test_update_model.mjs) with exactly the code the shell loads.

// "Flatpak user" and "Flatpak system" are one thing to the reader.
function group(source) {
  return String(source || "").indexOf("Flatpak") === 0 ? "Flatpak" : String(source || "")
}

function plural(n, word) { return n + " " + word + (n === 1 ? "" : "s") }

// A source that could not be checked keeps its previous rows: a failed check
// says nothing about whether those updates went away.
function mergeRows(previous, next, failed) {
  var lost = failed || []
  var kept = (previous || []).filter(function(row) { return lost.indexOf(row.source) >= 0 })
  return (next || []).filter(function(row) { return lost.indexOf(row.source) < 0 }).concat(kept)
}

function failedGroups(failed) {
  var names = []
  ;(failed || []).forEach(function(source) {
    var name = group(source)
    if (names.indexOf(name) < 0) names.push(name)
  })
  return names
}

function joinNames(names) {
  if (names.length < 2) return names.join("")
  return names.slice(0, -1).join(", ") + " and " + names[names.length - 1]
}

function ago(then, now) {
  if (!then) return ""
  var mins = Math.floor((now - then) / 60000)
  if (mins < 1) return "just now"
  if (mins < 60) return mins + " min ago"
  if (mins < 1440) return Math.floor(mins / 60) + " h ago"
  return Math.floor(mins / 1440) + " d ago"
}

// s: { count, scanning, updating, failed, checkedAt, now }
// checkedAt is the last check in which every source answered.
// "Up to date" is only ever claimed after such a check.
function overview(s) {
  var failed = (s.failed || []).length > 0
  var state, title
  if (s.updating) {
    state = "updating"
    title = "Updating"
  } else if (s.count > 0) {
    state = "ready"
    title = plural(s.count, "update") + " ready"
  } else if (failed) {
    state = "failed"
    title = failedGroups(s.failed).length > 2 ? "Couldn't check for updates" : "Couldn't check everything"
  } else if (!s.checkedAt) {
    state = "checking"
    title = "Checking for updates"
  } else {
    state = "current"
    title = "Up to date"
  }
  var meta
  if (s.scanning) meta = "Checking now"
  else if (failed) meta = s.checkedAt ? "Last full check " + ago(s.checkedAt, s.now) : "No full check yet"
  else meta = s.checkedAt ? "Checked " + ago(s.checkedAt, s.now) : "Not checked yet"
  return { state: state, title: title, meta: meta }
}

// Is the list older than the packages? Times in the job are in seconds. An
// install changes packages many times, so wait until they have been still a while.
var SETTLE = 10000
function needsCheck(job, lastScanAt, now) {
  if (job.phase === "running" || job.phase === "starting") return false
  var last = Math.max(job.finished || 0, job.changed || 0) * 1000
  return last > lastScanAt && now - last >= SETTLE
}

// One line for the bar tooltip, most pressing first.
function tooltip(view, reboot, failed) {
  if (view.state === "updating") return view.title
  if (reboot) return reboot
  var line = view.title
  if (view.state === "ready" && (failed || []).length)
    line += "\nCouldn't check " + joinNames(failedGroups(failed))
  return line
}

if (typeof module !== "undefined") {
  module.exports = {
    group: group, plural: plural, mergeRows: mergeRows, failedGroups: failedGroups,
    joinNames: joinNames, ago: ago, overview: overview, needsCheck: needsCheck,
    tooltip: tooltip
  }
}
