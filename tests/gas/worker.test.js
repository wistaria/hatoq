'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {fixture, now, future} = require('./fixture');

const due = 'hatoq/pending/20261214T0900+0900_';
const later = 'hatoq/pending/20261214T1000+0900_';

function body(message) {
  const [headers, ...lines] = message.split(/\r?\n\r?\n/);
  assert.match(headers, /^To: owner@example\.com\r?$/mi);
  assert.doesNotMatch(headers, /^(?:Cc|Bcc):/mi);
  const value = lines.join('\n\n');
  return /Content-Transfer-Encoding: base64/i.test(headers) ?
    Buffer.from(value, 'base64').toString() : value;
}

test('idle worker reads labels once without locking or touching drafts and records health', () => {
  const {call, work, addLabel, users, locks, clock} = fixture();
  call('setup', {interval: 5, timeZone: 'Asia/Tokyo'});
  addLabel(later + 'r1');
  locks.length = 0;
  let reads = 0;
  const list = users.Labels.list;
  users.Labels.list = () => { reads++; clock.time += 123; return list(); };
  users.Drafts.get = users.Drafts.list = () => assert.fail('unexpected draft read');
  work();
  assert.equal(reads, 1);
  assert.deepEqual(locks, []);
  users.Drafts.list = () => ({});
  const status = call('status');
  assert.ok(Math.abs(Date.parse(status.lastRunAt) - now) <= 123);
  assert.equal(status.lastRunDurationMs, 123);
  assert.equal(status.estimatedDailyMs, 123 * 288);
});

test('the latest draft version is sent by ID under a per-item lock, even in one thread', () => {
  const {addDraft, call, users, locks, clock, labels, work, sent, props, notifications} = fixture();
  for (const draftId of ['r1', 'r2']) {
    addDraft(draftId);
    call('schedule', {draftId, sendAt: future});
  }
  const edit = addDraft('r1', {To: 'new@example.com', Subject: 'Revised'});
  edit.message.id = 'replacement';
  const send = users.Drafts.send;
  const seen = [];
  users.Drafts.send = (request, user) => {
    seen.push([...labels.values()].find(l => l.name.endsWith('_' + request.id)).name);
    return send(request, user);
  };
  clock.time = Date.parse(future);
  locks.length = 0;
  work();
  assert.deepEqual(locks.map(([kind]) => kind), ['try', 'release', 'try', 'release']);
  assert.ok(seen.every(name => name.startsWith('hatoq/sending/')));
  assert.equal(sent.length, 2);
  assert.deepEqual(sent.find(d => d.id === 'r1'), edit);
  assert.equal(labels.size, 0);
  assert.equal(notifications.length, 0);
  assert.doesNotMatch(JSON.stringify(props), /Revised|replacement|r1|r2|example\.com/);
});

test('lock contention exits immediately and label changes before lock acquisition are respected', () => {
  const {addDraft, addLabel, work, sent, lock, locks, labels} = fixture();
  addDraft('r1');
  const label = addLabel(due + 'r1');
  lock.busy = true;
  work();
  assert.equal(locks.length, 1);
  assert.equal(locks[0][0], 'try');
  lock.busy = false;
  const acquire = lock.tryLock;
  lock.tryLock = ms => { label.name = later + 'r1'; return acquire(ms); };
  work();
  assert.equal(sent.length, 0);
  assert.equal(labels.size, 1);
  assert.equal(label.name, later + 'r1');
});

test('definite failures and stale sending notify the owner without disclosing mail contents', () => {
  const {call, addDraft, addLabel, users, work, labels, notifications, drafts} = fixture();
  call('setup', {interval: 5, timeZone: 'Asia/Tokyo'});
  addLabel(due + 'missing');
  addLabel(due + 'empty');
  addDraft('empty', {Subject: 'No recipients'});
  addLabel(due + 'rejected');
  const draft = addDraft('rejected', {
    To: 'recipient@example.com', Bcc: 'hidden@example.com', Subject: '日本語\r\nBcc: inject@example.com',
  });
  draft.message.payload.body = {data: 'sensitive'};
  addLabel('hatoq/pending/20261214T0759+0900_late');
  addDraft('late');
  addLabel('hatoq/sending/20261214T0900+0900_stale');
  addDraft('stale');
  const attempts = [];
  users.Drafts.send = ({id}) => {
    attempts.push(id);
    throw Object.assign(new Error('Invalid recipient'), {code: 400});
  };
  work();
  assert.deepEqual(attempts, ['rejected']);
  assert.equal(drafts.size, 4);
  assert.equal(notifications.length, 5);
  const notices = notifications.map(body);
  for (const [id, reason] of [
    ['missing', 'draft-not-found'], ['empty', 'send-rejected'], ['rejected', 'send-rejected'],
    ['late', 'too-late'], ['stale', 'stale-sending'],
  ]) {
    const notice = notices.find(s => s.includes('Draft ID: ' + id));
    assert.match(notice, new RegExp('Reason: ' + reason));
    assert.doesNotMatch(notice, /sensitive|recipient@example|hidden@example/);
  }
  const rejected = notices.find(s => s.includes('Draft ID: rejected'));
  assert.match(rejected, /09:00 \+09:00/);
  assert.match(rejected, /2026-12-14T00:00:00Z/);
  assert.match(rejected, /https:\/\/mail\.google\.com\/.*same-thread/);
  assert.equal(labels.size, 4); // Parent labels only.
});

test('unknown send result and failed notification retry only the notification', () => {
  const {addDraft, addLabel, users, work, labels, notifications} = fixture();
  addDraft('r1');
  const label = addLabel(due + 'r1');
  let attempts = 0;
  users.Drafts.send = () => { attempts++; throw new Error('Request timed out'); };
  const notify = users.Messages.send;
  users.Messages.send = () => { throw new Error('Quota exceeded'); };
  work();
  assert.equal(label.name, 'hatoq/notify/20261214T0900+0900_r1_send-unknown');
  assert.equal(labels.size, 1);
  users.Messages.send = notify;
  users.Drafts.get = () => { throw new Error('Metadata unavailable'); };
  work();
  work();
  assert.equal(attempts, 1);
  assert.equal(labels.size, 0);
  assert.equal(notifications.length, 1);
  assert.match(body(notifications[0]), /Reason: send-unknown/);
  assert.doesNotMatch(body(notifications[0]), /Thread:|Subject:/);
});

test('a failed label cleanup after delivery cannot cause a second delivery', () => {
  const {addDraft, addLabel, users, work, labels, notifications, sent} = fixture();
  addDraft('r1');
  addLabel(due + 'r1');
  const remove = users.Labels.remove;
  users.Labels.remove = () => { throw new Error('Interrupted'); };
  work();
  assert.equal(sent.length, 1);
  assert.equal(labels.size, 1);
  assert.match([...labels.values()][0].name, /^hatoq\/sending\//);
  users.Labels.remove = remove;
  work();
  assert.equal(sent.length, 1);
  assert.equal(labels.size, 0);
  assert.match(body(notifications[0]), /Reason: stale-sending/);
});

test('all duplicate pending labels are suppressed when the first one becomes due', () => {
  const {clock, addDraft, addLabel, work, labels, notifications, sent} = fixture();
  addDraft('r1');
  addLabel(later + 'r1');
  addLabel(due + 'r1');
  clock.time = now - 1;
  work();
  assert.equal(notifications.length, 0);
  clock.time = now;
  work();
  assert.equal(labels.size, 0);
  assert.equal(notifications.length, 2);
  for (const notice of notifications) assert.match(body(notice), /Reason: duplicate/);
  clock.time = Date.parse(future);
  work();
  assert.equal(sent.length, 0);
});

test('duplicate labels seen either during the initial scan or under lock prevent sending', () => {
  for (const deleted of [true, false]) {
    const {addDraft, addLabel, work, lock, labels, notifications, sent} = fixture();
    addDraft('r1');
    addLabel(due + 'r1');
    const sibling = deleted && addLabel(later + 'r1');
    const acquire = lock.tryLock;
    lock.tryLock = ms => {
      lock.tryLock = acquire;
      if (deleted) labels.delete(sibling.id);
      else addLabel(later + 'r1');
      return acquire(ms);
    };
    work();
    work();
    assert.equal(sent.length, 0);
    assert.equal(labels.size, 0);
    assert.equal(notifications.length, deleted ? 1 : 2);
    for (const notice of notifications) assert.match(body(notice), /Reason: duplicate/);
  }
});

test('a partial duplicate transition never turns the remaining label into a single send', () => {
  const {clock, addDraft, addLabel, users, work, labels, sent} = fixture();
  addDraft('r1');
  addLabel(due + 'r1');
  const second = addLabel(later + 'r1');
  const patch = users.Labels.patch;
  users.Labels.patch = (fields, user, id) => {
    if (id === second.id) throw new Error('Interrupted');
    return patch(fields, user, id);
  };
  work();
  assert.equal(labels.size, 2);
  users.Labels.patch = patch;
  clock.time = Date.parse(future);
  work();
  assert.equal(sent.length, 0);
  assert.equal(labels.size, 0);
});

test('an existing notification for the same duplicate is retained until safe to remove', () => {
  const {addDraft, addLabel, work, sent, labels, notifications} = fixture();
  addDraft('r1');
  addLabel('hatoq/notify/20261214T0900+0900_r1_duplicate');
  addLabel(due + 'r1');
  work();
  assert.equal(sent.length, 0);
  assert.equal(labels.size, 0);
  assert.equal(notifications.length, 1);
  assert.match(body(notifications[0]), /Reason: duplicate/);
});

test('a backlog of failed notifications cannot starve newly due drafts', () => {
  const {addDraft, addLabel, users, work, sent, labels} = fixture();
  addDraft('r1');
  addLabel(due + 'r1');
  for (let i = 0; i < 20; i++) addLabel('hatoq/notify/20261214T0800+0900_failed' + i + '_send-rejected');
  let attempts = 0;
  users.Messages.send = () => { attempts++; throw new Error('Unavailable'); };
  work();
  assert.equal(sent.length, 1);
  assert.equal(labels.size, 20);
  assert.ok(attempts > 0 && attempts + sent.length <= 20);
});

test('malformed labels warn once per ID until removed and never cause delivery', () => {
  const {addLabel, addDraft, work, labels, props, notifications, sent} = fixture();
  addDraft('r1');
  const bad = addLabel('hatoq/pending/20261314T0900+0900_r1');
  addLabel('hatoq/pending');
  addLabel('unrelated');
  work();
  work();
  assert.equal(sent.length, 0);
  assert.equal(notifications.length, 1);
  assert.match(body(notifications[0]), /invalid-label/);
  assert.match(body(notifications[0]), /hatoq doctor/);
  assert.ok(JSON.stringify(props).includes(bad.id));
  labels.delete(bad.id);
  work();
  assert.ok(!JSON.stringify(props).includes(bad.id));
});

test('due work runs in time order and respects the 20 sends and 4 minute budgets', () => {
  const {work, addDraft, addLabel, clock, sent, labels, users} = fixture();
  for (let i = 0; i < 23; i++) {
    addDraft('r' + i);
    addLabel(due + 'r' + i);
  }
  addDraft('earliest');
  addLabel('hatoq/pending/20261214T0859+0900_earliest');
  work();
  assert.equal(sent[0].id, 'earliest');
  assert.equal(sent.length, 20);
  assert.equal(labels.size, 4);
  const send = users.Drafts.send;
  users.Drafts.send = (...args) => { clock.time += 241000; return send(...args); };
  work();
  assert.equal(sent.length, 21);
  assert.equal(labels.size, 3);
  users.Drafts.send = send;
  work();
  assert.equal(sent.length, 24);
  assert.equal(labels.size, 0);
});
