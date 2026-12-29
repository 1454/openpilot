import assert from "node:assert/strict"
import { copyText, DriveLogsCard, DriveLogsPage, headline, megabytes, validStatus } from "../web/js/drive-logs.js"
import { controlSearchEntries, searchSettings } from "../web/js/toggle-search.js"
import { CONTROL_CATEGORIES, controlToolsForCategory } from "../web/js/settings.js"

const status = { schemaVersion: 1, connected: true, enabled: true, parked: true, state: "idle", current: "", waiting: 0, filesSent: 3, bytesSent: 12_900_000,
  lastSent: 1798500000, lastError: "", failed: [], folder: "comma-logs", sendRequested: false }
assert.ok(validStatus(status))
assert.ok(!validStatus({ ...status, state: "other" }) && !validStatus({ ...status, waiting: "2" }) && !validStatus(null))
assert.equal(headline({ ...status, state: "driving" }), "Waits until you park")
assert.equal(headline({ ...status, state: "sending", current: "a_seg001.rlog.zst" }), "Sending a_seg001.rlog.zst")
assert.equal(megabytes(12_900_000), "12.9 MB")
assert.equal(megabytes(2_340_000_000), "2.34 GB")

const system = CONTROL_CATEGORIES.find(category => category.id === "system")
assert.ok(controlToolsForCategory(system, []).some(tool => tool.path === "/drive-logs" && tool.name === "Google Drive"))

for (const words of ["drive", "gdrive", "google", "google drive", "drive logs"])
  assert.equal(searchSettings(controlSearchEntries([]), words).filter(hit => hit.path === "/drive-logs").length, 1, words)

// Home's card is there before, and without, an answer from the comma.
const card = status => ({ label: DriveLogsCard.computed.label.call({ status }), detail: DriveLogsCard.computed.detail.call({ status }) })
assert.equal(card(null).label, "Connect Google Drive")
assert.equal(card({ ...status, connected: false }).label, "Connect Google Drive")
assert.deepEqual(card({ ...status, state: "waiting", waiting: 12 }), { label: "Google Drive", detail: "Starts about 3 minutes after you park, 12 minutes to send" })
assert.match(card({ ...status, lastError: "No answer" }).detail, /last try failed/)

// Plain http has no clipboard API, so the older copy is used, and a blocked copy shows the text instead.
let removed = 0, selected = ""
const page = works => ({ body: { appendChild() {} }, execCommand: () => works,
  createElement: () => ({ style: {}, setAttribute() {}, select() { selected = this.value }, setSelectionRange() {}, remove() { removed++ } }) })
assert.equal(await copyText("text", page(true), undefined), true)
assert.equal(selected, "text")
assert.equal(await copyText("text", page(false), { writeText: async () => { throw new Error("blocked") } }), false)
assert.equal(removed, 2)

const calls = []
function view(answers) {
  const it = { ...DriveLogsPage.data(), active: true, unauthorized() { calls.push("signed out") } }
  for (const [name, method] of Object.entries(DriveLogsPage.methods)) it[name] = method.bind(it)
  for (const [name, getter] of Object.entries(DriveLogsPage.computed)) Object.defineProperty(it, name, { get: getter.bind(it) })
  it.schedule = () => {}
  globalThis.fetch = async (path, options) => {
    calls.push([path, options.method || "GET", options.body || ""])
    const [code, body] = answers.shift()
    return { ok: code < 400, status: code, json: async () => body }
  }
  return it
}
let it = view([[200, { ...status, connected: false, enabled: false, state: "not_connected" }], [409, { error: "Not connected. The script refused" }], [200, status]])
await it.refresh()
assert.equal(it.title, "Not connected")
it.url = "https://script.google.com/macros/s/x/exec"
await it.connect()
assert.equal(it.error, "Not connected. The script refused")
assert.ok(it.url, "a refused address stays, so it can be corrected")
await it.connect()
assert.equal(it.url, "")
assert.match(it.notice, /comma-logs/)
assert.deepEqual(calls.at(-1).slice(0, 2), ["./api/drive-logs/connect", "POST"])

it = view([[200, status], [200, { ...status, sendRequested: true, parked: false }], [200, { ...status, enabled: false, state: "off" }]])
await it.refresh()
assert.ok(it.canSend)
await it.sendNow()
assert.match(it.notice, /when you park/)
assert.ok(!it.canSend)
assert.equal(await it.enable(false), true)
assert.equal(it.title, "Connected, sending is off")

it = view([[401, { error: "Sign in" }]])
await it.refresh()
assert.equal(calls.at(-1), "signed out")
