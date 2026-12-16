'use strict';

// Load the same script files as Apps Script in a new global scope for each test.
const assert = require('node:assert/strict');
const {readFileSync, readdirSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const dir = join(__dirname, '../../gas');
const scripts = readdirSync(dir).filter(name => name.endsWith('.gs'))
    .map(filename => new vm.Script(readFileSync(join(dir, filename), 'utf8'), {filename}));
const now = Date.parse('2026-12-14T00:00:00Z');
const future = '2026-12-14T10:00+09:00';

function load(globals = {}) {
  const context = vm.createContext(globals);
  for (const script of scripts) script.runInContext(context);
  return context;
}

function errorCode(code) {
  return error => {
    assert.match(error.message, /^hatoq:/);
    const data = JSON.parse(error.message.slice(6));
    assert.equal(data.code, code);
    assert.ok(data.message);
    return true;
  };
}

function formatDate(date, zone, pattern) {
  assert.equal(pattern, 'yyyy-MM-dd (EEE) HH:mm Z');
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: zone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
    weekday: 'short', hour: '2-digit', minute: '2-digit', timeZoneName: 'longOffset',
  }).formatToParts(date);
  const p = Object.fromEntries(parts.map(({type, value}) => [type, value]));
  const offset = p.timeZoneName.slice(3).replace(':', '') || '+0000';
  return `${p.year}-${p.month}-${p.day} (${p.weekday}) ${p.hour}:${p.minute} ${offset}`;
}

// State survives repeated invocations, but returned Gmail data is always a snapshot.
function fixture() {
  const labels = new Map(), drafts = new Map(), props = {}, triggers = [];
  const sent = [], notifications = [], attached = [], locks = [];
  let nextId = 0, held = false;
  const clock = {time: now};
  class FakeDate extends Date {
    constructor(...args) { super(...(args.length ? args : [clock.time])); }
    static now() { return clock.time; }
  }
  const lock = {
    waitLock(ms) {
      locks.push(['wait', ms]);
      if (held || lock.busy) throw new Error('Lock timeout');
      held = true;
    },
    tryLock(ms) {
      locks.push(['try', ms]);
      if (held || lock.busy) return false;
      held = true;
      return true;
    },
    releaseLock() {
      assert.equal(held, true);
      held = false;
      locks.push(['release']);
    },
  };
  const properties = {
    getProperties: () => ({...props}),
    setProperties(data) { Object.assign(props, data); return this; },
    deleteProperty(key) { delete props[key]; return this; },
  };
  const ScriptApp = {
    getProjectTriggers: () => triggers.slice(),
    deleteTrigger(t) { triggers.splice(triggers.indexOf(t), 1); },
    newTrigger(handler) {
      return {
        timeBased() { return this; },
        everyMinutes(n) { this.minutes = n; return this; },
        create() {
          const t = {getHandlerFunction: () => handler, minutes: this.minutes};
          triggers.push(t);
          return t;
        },
      };
    },
  };

  function addDraft(id, headers = {To: 'alice@example.com', Subject: 'Example'}) {
    drafts.set(id, {id, message: {
      id: 'message-' + id, threadId: 'same-thread', internalDate: String(now - 60000),
      payload: {headers: Object.entries(headers).map(([name, value]) => ({name, value}))},
    }});
    return drafts.get(id);
  }
  function addLabel(name, fields = {}) {
    const id = 'Label_' + ++nextId;
    labels.set(id, {id, name, ...fields});
    return labels.get(id);
  }
  function get(map, user, id) {
    assert.equal(user, 'me');
    if (!map.has(id)) throw new Error('Requested entity was not found.');
    return structuredClone(map.get(id));
  }
  const users = {
    getProfile: () => ({emailAddress: 'owner@example.com'}),
    Drafts: {
      get(user, id, options) {
        assert.equal(options.format, 'metadata');
        return get(drafts, user, id);
      },
      list(user, options) {
        assert.equal(user, 'me');
        const start = Number(options.pageToken || 0), end = start + (options.maxResults || 100);
        const result = [...drafts.keys()].map(id => ({id, message: {id: drafts.get(id).message.id}}));
        return {drafts: result.slice(start, end), nextPageToken: end < result.length ? String(end) : null};
      },
      send(request, user) {
        assert.deepEqual(structuredClone(request), {id: request.id});
        assert.ok(held, 'send must run under the script lock');
        const draft = get(drafts, user, request.id);
        sent.push(draft);
        drafts.delete(request.id);
        return {id: 'sent-' + request.id};
      },
    },
    Labels: {
      list: () => ({labels: structuredClone([...labels.values()])}),
      get: (user, id) => get(labels, user, id),
      create(fields, user) {
        assert.equal(user, 'me');
        if ([...labels.values()].some(l => l.name === fields.name)) throw new Error('Duplicate name');
        return structuredClone(addLabel(fields.name, fields));
      },
      patch(fields, user, id) {
        get(labels, user, id);
        if ([...labels.values()].some(l => l.id !== id && l.name === fields.name)) {
          throw new Error('Duplicate name');
        }
        return structuredClone(Object.assign(labels.get(id), fields));
      },
      remove(user, id) { get(labels, user, id); labels.delete(id); },
    },
    Threads: {
      modify(body, user, threadId) { attached.push({threadId, ...structuredClone(body)}); },
    },
    Messages: {
      send({raw}, user) {
        assert.equal(user, 'me');
        notifications.push(Buffer.from(raw, 'base64url').toString());
        return {id: 'notification'};
      },
    },
  };
  const gas = load({
    Date: FakeDate, Gmail: {Users: users}, ScriptApp,
    LockService: {getScriptLock: () => lock},
    PropertiesService: {getScriptProperties: () => properties},
    Utilities: {
      formatDate,
      base64Encode: value => Buffer.from(value).toString('base64'),
      base64EncodeWebSafe: value => Buffer.from(value).toString('base64url'),
      Charset: {UTF_8: 'UTF-8'},
    },
  });
  function call(method, input = {}) {
    const response = gas[method]({apiVersion: '0.1.0', ...input});
    assert.equal(response.apiVersion, '0.1.0');
    assert.ok(response.health.interval);
    assert.ok(Array.isArray(response.health.invalidLabels));
    assert.equal(typeof response.health.notifyCount, 'number');
    assert.equal(held, false, 'lock still held after ' + method);
    return JSON.parse(JSON.stringify(response.result));
  }
  function work() {
    gas.runWorker_();
    assert.equal(held, false, 'worker did not release lock');
  }
  return {
    call, work, gas, clock, labels, drafts, addLabel, addDraft, props, triggers, users, sent,
    notifications, attached, lock, locks,
  };
}

module.exports = {fixture, load, errorCode, now, future};
