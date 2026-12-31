"""The two texts the owner pastes into their own Google account. Google runs them there; the comma never signs in to Google.

The script may only touch files it made itself, and only takes files that carry this comma's secret.
"""
from __future__ import annotations

import json

FOLDER = 'comma-logs'

MANIFEST = json.dumps({
  'timeZone': 'Etc/UTC',
  'exceptionLogging': 'STACKDRIVER',
  'runtimeVersion': 'V8',
  'oauthScopes': ['https://www.googleapis.com/auth/drive.file'],
  'dependencies': {'enabledAdvancedServices': [{'userSymbol': 'Drive', 'serviceId': 'drive', 'version': 'v3'}]},
  'webapp': {'executeAs': 'USER_DEPLOYING', 'access': 'ANYONE_ANONYMOUS'},
}, indent=2) + '\n'

_CODE = r"""// StarPilot drive logs, Google side.
// Your comma sends small log copies here and this script saves them in your Drive, in the folder "@@FOLDER@@".
// It can only see files it made itself. The secret below belongs to your comma, so don't share this text.

var SECRET = '@@SECRET@@';
var FOLDER_NAME = '@@FOLDER@@';
var MAX_FILE = 9 * 1000 * 1000;
var MAX_TOTAL = 5000 * 1000 * 1000;
var NAME = /^(connection_test\.json|[\w-]{1,60}_summary\.json|[\w-]{1,60}_seg\d{3,5}(_part\d{1,2}of\d{1,2})?\.rlog\.zst)$/;

function doPost(e) {
  var lock = LockService.getScriptLock();
  try {
    var message = JSON.parse(e.postData.contents);
    if (message.key !== SECRET) throw new Error('This script belongs to another connection. Copy the script again and redeploy it.');
    lock.waitLock(60000);
    return answer({ok: true, result: save(message)});
  } catch (error) {
    return answer({ok: false, error: String(error && error.message || error).slice(0, 180)});
  } finally {
    lock.releaseLock();
  }
}

function doGet() {
  return ContentService.createTextOutput('This address is ready. Paste it in Galaxy, under Drive Logs.');
}

function answer(value) {
  return ContentService.createTextOutput(JSON.stringify(value)).setMimeType(ContentService.MimeType.JSON);
}

function save(message) {
  var name = message.name;
  if (typeof name !== 'string' || !NAME.test(name)) throw new Error('File name not accepted');
  if (typeof message.data !== 'string' || message.data.length > MAX_FILE * 4 / 3 + 8) throw new Error('File too large');
  var bytes = Utilities.base64Decode(message.data);
  var md5 = Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, bytes).map(function (b) {
    return ('0' + (b & 255).toString(16)).slice(-2);
  }).join('');
  if (md5 !== message.md5) throw new Error('The file arrived damaged');

  var parent = folder();
  var found = Drive.Files.list({
    q: "name = '" + name + "' and '" + parent + "' in parents and trashed = false", fields: 'files(id,md5Checksum)'
  }).files || [];
  if (found.length && found[0].md5Checksum === md5) return 'already there';

  var props = PropertiesService.getScriptProperties();
  var total = Number(props.getProperty('total') || 0) + bytes.length;
  if (total > MAX_TOTAL) {
    total = stored(parent) + bytes.length;
    if (total > MAX_TOTAL) throw new Error('The folder holds 5 GB of logs. Delete old ones in Drive and sending goes on by itself.');
  }

  var type = /\.json$/.test(name) ? 'application/json' : 'application/octet-stream';
  var blob = Utilities.newBlob(bytes, type, name);
  if (found.length) {
    Drive.Files.update({}, found[0].id, blob);
  } else {
    Drive.Files.create({name: name, parents: [parent], mimeType: type}, blob, {fields: 'id'});
  }
  props.setProperty('total', String(total));
  return 'saved';
}

function stored(parent) {
  var sum = 0, page = null;
  do {
    var found = Drive.Files.list({q: "'" + parent + "' in parents and trashed = false", fields: 'nextPageToken,files(size)', pageSize: 1000, pageToken: page});
    (found.files || []).forEach(function (file) { sum += Number(file.size || 0); });
    page = found.nextPageToken;
  } while (page);
  return sum;
}

function folder() {
  var props = PropertiesService.getScriptProperties();
  var id = props.getProperty('folder');
  if (id) {
    try {
      if (!Drive.Files.get(id, {fields: 'id,trashed'}).trashed) return id;
    } catch (error) {
      if (!/not found/i.test(String(error))) throw error;
    }
  }
  id = Drive.Files.create({name: FOLDER_NAME, mimeType: 'application/vnd.google-apps.folder'}, null, {fields: 'id'}).id;
  props.setProperty('folder', id);
  return id;
}
"""


def code(secret: str) -> str:
  return _CODE.replace('@@SECRET@@', secret).replace('@@FOLDER@@', FOLDER)
