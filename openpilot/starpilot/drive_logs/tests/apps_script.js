// Runs the Google side with stand-ins for Google's services. One JSON request per input line, one JSON answer per line.
const crypto = require('crypto'), fs = require('fs'), vm = require('vm'), readline = require('readline')
const props = {}, files = {}
let made = 0
const bytes = value => Buffer.from(value.map(x => x & 255)), signed = buffer => [...buffer].map(x => x > 127 ? x - 256 : x)
const md5 = buffer => crypto.createHash('md5').update(buffer).digest()
const context = {
  JSON, String, Number, Error,
  LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
  PropertiesService: { getScriptProperties: () => ({ getProperty: k => k in props ? props[k] : null, setProperty: (k, v) => { props[k] = v } }) },
  ContentService: { MimeType: { JSON: 'json' }, createTextOutput: text => ({ text, setMimeType() { return this } }) },
  Utilities: { DigestAlgorithm: { MD5: 1 }, base64Decode: s => signed(Buffer.from(s, 'base64')),
    computeDigest: (_, value) => signed(md5(bytes(value))), newBlob: value => bytes(value) },
  Drive: { Files: {
    create(resource, blob) {
      const id = 'id' + (++made)
      files[id] = { id, name: resource.name, parents: resource.parents, trashed: false, md5Checksum: blob && md5(blob).toString('hex'), size: blob ? String(blob.length) : undefined }
      return { id }
    },
    update(_, id, blob) { files[id].md5Checksum = md5(blob).toString('hex'); files[id].size = String(blob.length) },
    get(id) { if (!files[id]) throw new Error('File not found: ' + id); return files[id] },
    list({ q }) {
      const named = q.match(/^name = '(.+)' and '(.+)' in parents and trashed = false$/), all = q.match(/^'(.+)' in parents and trashed = false$/)
      if (!named && !all) throw new Error('bad query ' + q)
      const [name, parent] = named ? [named[1], named[2]] : [null, all[1]]
      return { files: Object.values(files).filter(f => f.parents?.[0] === parent && !f.trashed && (name === null || f.name === name)) }
    },
  } },
}
vm.createContext(context)
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), context)
readline.createInterface({ input: process.stdin }).on('line', line => {
  const request = JSON.parse(line)
  let reply
  if (request.op === 'post') reply = JSON.parse(context.doPost({ postData: { contents: request.body } }).text)
  else if (request.op === 'trash') { for (const f of Object.values(files)) if (f.name === request.name) f.trashed = true; reply = {} }
  else if (request.op === 'total') { props.total = String(request.value); reply = {} }
  else reply = { files: Object.values(files), props }
  process.stdout.write(JSON.stringify(reply) + '\n')
})
