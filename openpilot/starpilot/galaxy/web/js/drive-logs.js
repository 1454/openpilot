import { requestJson } from "./startup.js"
import { GxNotice } from "./notice.js"
import { GxState } from "./state.js"
import { GxDialog } from "./dialog.js"
import { GalaxySettingRow, switchRow } from "./galaxy-setting-row.js"

const STATES = ["not_connected", "off", "driving", "reading", "sending", "no_wifi", "retrying", "waiting", "idle"]
const count = (value, one, many) => `${value} ${value === 1 ? one : many}`

export function validStatus(value) {
  return value?.schemaVersion === 1 && ["connected", "enabled", "parked", "sendRequested"].every(key => typeof value[key] === "boolean") &&
    STATES.includes(value.state) && [value.waiting, value.filesSent, value.bytesSent].every(Number.isSafeInteger) &&
    Array.isArray(value.failed) && typeof value.lastError === "string" && typeof value.folder === "string"
}

export function headline(status) {
  switch (status.state) {
    case "not_connected": return "Not connected"
    case "off": return "Connected, sending is off"
    case "driving": return "Waits until you park"
    case "reading": return `Making a small copy: ${status.current}`
    case "sending": return `Sending ${status.current}`
    case "no_wifi": return "Waits for Wi-Fi that isn't metered"
    case "retrying": return "The last try failed. It tries again by itself"
    case "waiting": return "Starts about 3 minutes after you park"
    default: return "Everything is sent"
  }
}

export const megabytes = bytes => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${(bytes / 1e6).toFixed(1)} MB`

// Galaxy on the local network is plain http, where browsers block the clipboard API.
export async function copyText(value, doc = globalThis.document, clipboard = globalThis.navigator?.clipboard) {
  try { if (clipboard) { await clipboard.writeText(value); return true } } catch { /* use the older way */ }
  const area = doc.createElement("textarea")
  area.value = value
  area.setAttribute("readonly", "")
  area.style.position = "fixed"
  area.style.opacity = "0"
  doc.body.appendChild(area)
  area.select()
  area.setSelectionRange(0, value.length)
  let copied = false
  try { copied = doc.execCommand("copy") } catch { copied = false }
  area.remove()
  return copied
}

// Home's entry. It stays there without an answer, so the setup is never hidden.
export const DriveLogsCard = {
  name: "DriveLogsCard",
  props: { unauthorized: { type: Function, required: true }, go: { type: Function, required: true } },
  data: () => ({ status: null }),
  computed: {
    label() { return this.status?.connected ? "Google Drive" : "Connect Google Drive" },
    detail() {
      if (!this.status?.connected) return "Send your drive logs to your own Google Drive"
      if (this.status.lastError) return "The last try failed. Open for details"
      const waiting = this.status.enabled && this.status.waiting ? `, ${count(this.status.waiting, "minute", "minutes")} to send` : ""
      return headline(this.status) + waiting
    },
  },
  async mounted() {
    try {
      const value = await requestJson("./api/drive-logs", { timeout: 10000 })
      if (validStatus(value)) this.status = value
    } catch (error) { if (error.status === 401) this.unauthorized() }
  },
  template: `<button type="button" class="gx-card gx-drive-logs__card" @click="go('/drive-logs')">
    <i class="bi bi-google" aria-hidden="true"></i><span><strong>{{ label }}</strong><small>{{ detail }}</small></span><i class="bi bi-chevron-right" aria-hidden="true"></i></button>`,
}

export const DriveLogsPage = {
  name: "DriveLogsPage",
  components: { GxNotice, GxState, GxDialog, GalaxySettingRow },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true } },
  data: () => ({ status: null, error: "", notice: "", busy: false, url: "", asking: false, manual: null, active: false, timer: null, generation: 0 }),
  computed: {
    title() { return this.status ? headline(this.status) : "" },
    working() { return ["reading", "sending"].includes(this.status?.state) },
    lastSent() { return this.status?.lastSent ? new Date(this.status.lastSent * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "Never" },
    sent() { return `${count(this.status.filesSent, "file", "files")}, ${megabytes(this.status.bytesSent)}` },
    waiting() { return count(this.status.waiting, "recorded minute", "recorded minutes") },
    canSend() { return this.status?.connected && this.status.enabled && !this.busy && !this.status.sendRequested },
  },
  mounted() { this.start() },
  beforeUnmount() { this.stop() },
  watch: { mode() { this.stop(); this.start() } },
  methods: {
    switchRow, megabytes,
    start() { if (this.mode === "local") { this.active = true; this.refresh() } },
    stop() { this.active = false; this.generation++; clearTimeout(this.timer); this.status = null; this.manual = null; this.busy = false },
    schedule() { clearTimeout(this.timer); if (this.active) this.timer = setTimeout(() => this.refresh(), this.working ? 3000 : 6000) },
    async request(path, options = {}, timeout = 10000) {
      const generation = this.generation
      try {
        const value = await requestJson(path, { timeout, request: options })
        return this.active && generation === this.generation ? value : null
      } catch (error) {
        if (!this.active || generation !== this.generation) return null
        if (error.status === 401) { this.stop(); this.unauthorized(); return null }
        this.error = error.message
        return null
      }
    },
    adopt(value) {
      if (!value) return false
      if (!validStatus(value)) { this.error = "Drive Logs sent an answer this page doesn't know"; return false }
      this.status = value
      return true
    },
    async refresh() {
      if (this.busy) return this.schedule()
      const value = await this.request("./api/drive-logs")
      if (this.adopt(value)) this.error = ""
      this.schedule()
    },
    async post(action, body = {}, timeout = 10000) {
      if (this.busy) return null
      this.busy = true
      this.error = this.notice = ""
      const value = await this.request(`./api/drive-logs/${action}`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }, timeout)
      this.busy = false
      return value
    },
    async copy(which) {
      const texts = await this.post("script")
      if (!texts) return
      const name = which === "code" ? "Code.gs" : "appsscript.json"
      if (await copyText(texts[which])) { this.manual = null; this.notice = `${name} copied. Paste it over everything in ${name}.` }
      else this.manual = { name, text: texts[which] }
    },
    async connect() {
      const value = await this.post("connect", { url: this.url }, 60000)
      if (this.adopt(value)) { this.url = ""; this.manual = null; this.notice = `Connected. Look for the folder ${value.folder} in your Google Drive.` }
    },
    async enable(value) { return this.adopt(await this.post("enable", { enabled: value })) },
    async sendNow() {
      const value = await this.post("send")
      if (this.adopt(value)) this.notice = value.parked ? "Starts within a few seconds, if the comma is on Wi-Fi." : "Starts when you park on Wi-Fi."
    },
    async disconnect() { this.asking = false; if (this.adopt(await this.post("disconnect"))) this.notice = "Disconnected. The files in your Drive stay." },
  },
  template: `<section class="gx-settings gx-drive-logs" aria-label="Google Drive">
    <header class="gx-settings__header gx-page-header"><div><h1>Google Drive</h1><p>Sends a small copy of every drive to your own Google Drive while you're parked on Wi-Fi.</p></div></header>
    <GxState v-if="mode !== 'local'">Connect to your comma to send its drives.</GxState>
    <GxState v-else-if="!status && !error" loading>Loading Google Drive…</GxState>
    <GxNotice v-if="error" tone="danger">{{ error }}</GxNotice>
    <GxNotice v-if="notice && !error" tone="success">{{ notice }}</GxNotice>
    <template v-if="status">
      <section v-if="status.connected" class="gx-card gx-settings__section">
        <div class="gx-section__header"><i class="bi bi-cloud-arrow-up" aria-hidden="true"></i><span class="gx-section__title">Status</span><span class="gx-pill" role="status">Connected</span></div>
        <div class="gx-row"><div class="gx-row__info"><span class="gx-row__label">{{ title }}</span><span class="gx-row__desc">Folder {{ status.folder }} in your Google Drive</span></div></div>
        <GalaxySettingRow :row="switchRow('Send drives automatically', status.enabled, 'Only parked, only on Wi-Fi that isn\\'t metered. Recordings on the comma are never changed or deleted.')" :index="0"
          :busy="busy" :save-value="(index, value) => enable(value === 'On')" />
        <dl class="gx-details"><dt>Waiting</dt><dd>{{ waiting }}</dd><dt>Sent</dt><dd>{{ sent }}</dd><dt>Last sent</dt><dd>{{ lastSent }}</dd></dl>
        <GxNotice v-if="status.lastError" tone="warn" title="Last problem">{{ status.lastError }}</GxNotice>
        <GxNotice v-if="status.failed.length" tone="warn" title="Couldn't be read">
          <span v-for="item in status.failed" :key="item.drive + item.minute">{{ item.drive }}, minute {{ item.minute }}: {{ item.error }}<br></span></GxNotice>
        <div class="gx-actions gx-settings__controls">
          <button type="button" class="gx-btn" :disabled="!canSend" @click="sendNow">{{ status.sendRequested ? 'Requested' : 'Send now' }}</button>
          <button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="asking = true">Disconnect</button>
        </div>
      </section>
      <section v-if="!status.connected" class="gx-card gx-settings__section">
        <div class="gx-section__header"><i class="bi bi-google" aria-hidden="true"></i><span class="gx-section__title">Connect Google Drive</span><span class="gx-pill" role="status">Not connected</span></div>
        <p class="gx-note">Do this once, on a computer, with Galaxy open there too. Google's script editor is built for a computer. Google runs a small script in your own account, and it can only see files it made. Your Google sign-in never goes on the comma.</p>
        <ol class="gx-drive-logs__steps">
          <li>Open <a class="gx-link" href="https://script.google.com/home/projects/create" target="_blank" rel="noopener noreferrer">script.google.com</a> and start a new project. In Project Settings, tick <b>Show "appsscript.json" manifest file in editor</b>.</li>
          <li>Paste both texts, each over everything in its file, and save.
            <div class="gx-actions"><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="copy('code')"><i class="bi bi-clipboard" aria-hidden="true"></i> Copy Code.gs</button>
            <button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="copy('manifest')"><i class="bi bi-clipboard" aria-hidden="true"></i> Copy appsscript.json</button></div></li>
          <li>Click <b>Deploy</b>, <b>New deployment</b>, the gear, <b>Web app</b>. Set <b>Who has access</b> to <b>Anyone</b>, click <b>Deploy</b> and allow it for your account. Only your comma knows the secret in the script, so nobody else can add files.</li>
          <li>Paste the web app URL here.
            <form class="gx-actions" @submit.prevent="connect"><input class="gx-field" type="password" v-model="url" autocomplete="off" spellcheck="false" maxlength="300" aria-label="Web app URL" placeholder="Web app URL">
            <button type="submit" class="gx-btn" :disabled="busy || !url.trim()">{{ busy ? 'Checking…' : 'Connect and turn on' }}</button></form></li>
        </ol>
        <GxNotice v-if="manual" tone="info" :title="'Copy ' + manual.name + ' yourself'"><textarea class="gx-field gx-drive-logs__text" readonly rows="8" :aria-label="manual.name" :value="manual.text" @focus="$event.target.select()"></textarea></GxNotice>
      </section>
      <section class="gx-card gx-settings__section">
        <div class="gx-section__header"><i class="bi bi-file-earmark-zip" aria-hidden="true"></i><span class="gx-section__title">What is sent</span></div>
        <p class="gx-note">One file per recorded minute, about 4 to 5 MB and never over 10, plus a summary of each drive with every time cruise let go. They hold what the truck, the safety chip and the planner did. GPS position, cameras, sound, your VIN and the comma's ID are left out.</p>
        <p class="gx-note">On a limited Wi-Fi, set its data limit to Metered in <a class="gx-link" href="#/networks">Networks</a> and nothing is sent there.</p>
      </section>
    </template>
    <GxDialog v-if="asking" labelledby="gx-drive-logs-disconnect" alert @close="asking = false">
      <h3 id="gx-drive-logs-disconnect">Disconnect Google Drive?</h3><p>Sending stops and the comma forgets the connection. Files already in your Drive stay.</p>
      <div class="gx-settings__controls gx-actions"><button type="button" class="gx-btn gx-btn--tonal" @click="asking = false">Cancel</button><button type="button" class="gx-btn" @click="disconnect">Disconnect</button></div>
    </GxDialog>
  </section>`,
}
