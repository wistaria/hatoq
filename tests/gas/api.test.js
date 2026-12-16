'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {fixture, errorCode, now, future} = require('./fixture');

const settings = {timeZone: 'Asia/Tokyo', interval: 5};
const ref = ({id, name}) => ({labelId: id, labelName: name});
const expected = ({labelId, labelName}) => ({labelId, labelName});
const request = {draftId: 'r1', sendAt: future};

test('the deployment exposes only the specified public methods to the owner', () => {
  const manifest = require('../../gas/appsscript.json');
  assert.equal(manifest.executionApi.access, 'MYSELF');
  assert.equal(manifest.timeZone, 'Etc/UTC');
  assert.deepEqual([...manifest.oauthScopes].sort(), [
    'https://www.googleapis.com/auth/gmail.modify',
    'https://www.googleapis.com/auth/script.scriptapp',
  ]);
  const {gas} = fixture();
  const methods = Object.keys(gas).filter(k => typeof gas[k] === 'function' && !k.endsWith('_') && k !== 'Date');
  assert.deepEqual(methods.sort(), [
    'cancel', 'cancelAll', 'doctor', 'getDraft', 'listDrafts', 'listJobs', 'reschedule',
    'schedule', 'scheduleAll', 'setup', 'status', 'teardown',
  ]);
});

test('setup, diagnosis, interval change and teardown affect only hatoq resources', () => {
  const {call, addLabel, addDraft, labels, drafts, triggers} = fixture();
  const other = {getHandlerFunction: () => 'other'};
  triggers.push(other);
  const keep = addLabel('hatoq-backup');
  addDraft('r1');
  assert.equal(call('doctor').missingParents.length, 4);
  assert.throws(() => call('setup', {...settings, interval: 7}), errorCode('VALIDATION'));
  assert.equal(call('setup', settings).triggerCount, 1);
  call('setup', settings);
  assert.deepEqual([...labels.values()].map(l => l.name).sort(),
    ['hatoq', 'hatoq-backup', 'hatoq/notify', 'hatoq/pending', 'hatoq/sending']);
  assert.equal(call('setup', {...settings, interval: 10}).interval, 10);
  assert.equal(triggers.length, 2);
  assert.equal(triggers[1].minutes, 10);
  assert.equal(triggers[1].getHandlerFunction(), 'runWorker_');
  const bad = addLabel('hatoq/oops');
  call('schedule', request);
  assert.deepEqual(call('doctor').invalidLabels, [ref(bad)]);
  const report = call('doctor', {fix: true});
  assert.deepEqual(report.removedLabels, [ref(bad)]);
  assert.deepEqual(report.invalidLabels, []);
  assert.ok(Object.values(report.checks).every(Boolean));
  assert.equal(labels.size, 6);
  const result = call('teardown');
  assert.equal(result.deletedLabels, 5);
  assert.equal(result.deletedTriggers, 1);
  assert.deepEqual([...labels.values()], [keep]);
  assert.deepEqual(triggers, [other]);
  assert.ok(drafts.has('r1'));
});

test('trigger creation and removal can be completed in the editor if restricted via scripts.run', () => {
  const {gas, call, triggers} = fixture();
  call('setup', settings);
  const {newTrigger, deleteTrigger} = gas.ScriptApp;
  const denied = () => { throw new Error('Insufficient permissions'); };
  gas.ScriptApp.newTrigger = denied;
  const result = call('setup', {...settings, interval: 15});
  assert.ok(result.needsTriggerInstall);
  assert.equal(triggers[0].minutes, 5);
  gas.ScriptApp.newTrigger = newTrigger;
  gas.installTrigger_();
  assert.equal(call('status').needsTriggerInstall, false);
  assert.deepEqual(triggers.map(t => t.minutes), [15]);
  gas.ScriptApp.deleteTrigger = denied;
  assert.ok(call('teardown').needsTriggerRemoval);
  gas.ScriptApp.deleteTrigger = deleteTrigger;
  gas.removeTrigger_();
  assert.equal(triggers.length, 0);
});

test('reads return draft metadata, honor Gmail query and pagination and never take the lock', () => {
  const {call, addDraft, addLabel, users, locks} = fixture();
  addDraft('r1', {
    Subject: 'Meeting', to: '"Doe, Jo" <jo@example.com>, a@example.com',
    Cc: 'b@example.com', Bcc: 'c@example.com',
  });
  addDraft('r2');
  addLabel('hatoq/pending/20261214T0900+0900_r1');
  const getPage = users.Drafts.list;
  const query = 'label:outbox';
  users.Drafts.list = (user, options) => {
    assert.equal(options.q, query);
    return getPage(user, options);
  };
  const first = call('listDrafts', {query, pageSize: 1});
  const draft = call('getDraft', {draftId: 'r1'});
  assert.deepEqual(first.items, [draft]);
  assert.deepEqual(draft.to, ['jo@example.com', 'a@example.com']);
  assert.deepEqual(draft.cc, ['b@example.com']);
  assert.deepEqual(draft.bcc, ['c@example.com']);
  assert.equal(draft.subject, 'Meeting');
  assert.equal(Date.parse(draft.updatedAt), now - 60000);
  assert.equal(draft.job.status, 'pending');
  const second = call('listDrafts', {query, pageSize: 1, pageToken: first.nextPageToken});
  assert.equal(second.items[0].draftId, 'r2');
  assert.equal(second.items[0].job, null);
  assert.ok(!second.nextPageToken);
  assert.throws(() => call('getDraft', {draftId: 'missing'}), errorCode('NOT_FOUND'));
  users.Drafts.list = getPage;
  call('listJobs');
  call('status');
  assert.deepEqual(locks, []);
});

test('a UTC-identical retry keeps the label, changes and cancellation require an exact snapshot', () => {
  const {call, addDraft, drafts, users, labels} = fixture();
  addDraft('r1', {Subject: 'No recipients yet'});
  users.Threads.modify = () => { throw new Error('Cannot apply label to draft'); };
  const original = call('schedule', request);
  assert.equal(original.labelName, 'hatoq/pending/20261214T1000+0900_r1');
  const same = call('schedule', {...request, sendAt: '2026-12-14T01:00:00Z'});
  assert.equal(same.labelId, original.labelId);
  assert.equal(same.labelName, original.labelName);
  const changed = {...request, sendAt: '2026-12-15T01:00+00:00'};
  assert.throws(() => call('schedule', changed), errorCode('CONFLICT'));
  const mismatch = {...expected(original), labelId: 'new'};
  assert.throws(() => call('reschedule', {...changed, expectedLabel: mismatch}), errorCode('CONFLICT'));
  const current = call('reschedule', {...changed, expectedLabel: expected(original)});
  assert.equal(current.labelId, original.labelId);
  assert.notEqual(current.labelName, original.labelName);
  const cancel = job => call('cancel', {draftId: 'r1', expectedLabel: expected(job)});
  assert.throws(() => cancel(original), errorCode('CONFLICT'));
  assert.deepEqual(cancel(current), expected(current));
  assert.equal(labels.size, 0);
  assert.ok(drafts.has('r1'));
});

test('invalid requests and a busy lock cannot mutate the queue', () => {
  const {call, addDraft, labels, lock, locks} = fixture();
  addDraft('r1');
  assert.throws(() => call('schedule', {...request, apiVersion: '1.0.0'}), errorCode('VERSION_MISMATCH'));
  for (const sendAt of [
    '2026-12-14T00:01', '2026-12-14T00:01:01Z', '2026-12-14T10:00+15:00',
    '2026-12-13T23:59Z', '2027-02-29T10:00Z',
  ]) assert.throws(() => call('schedule', {...request, sendAt}), errorCode('VALIDATION'));
  for (const draftId of ['bad_id', 'x'.repeat(65)]) {
    addDraft(draftId);
    assert.throws(() => call('schedule', {draftId, sendAt: future}), errorCode('VALIDATION'));
  }
  const draftIds = Array.from({length: 51}, (_, i) => 'r' + i);
  assert.throws(() => call('scheduleAll', {draftIds, sendAt: future}), errorCode('VALIDATION'));
  lock.busy = true;
  assert.throws(() => call('schedule', request), errorCode('BUSY'));
  assert.deepEqual(locks.at(-1), ['wait', 30000]);
  assert.equal(labels.size, 0);
});

test('caller-supplied label IDs cannot target unrelated mail, even with force', () => {
  const {call, addLabel, labels} = fixture();
  const other = addLabel('Work');
  const target = addLabel('hatoq/pending/20261214T0900+0900_r1');
  const forged = {...ref(target), labelId: other.id};
  assert.throws(() => call('cancel', {draftId: 'r1', expectedLabel: forged, force: true}),
    errorCode('CONFLICT'));
  assert.equal(call('cancelAll', {expectedLabels: [forged]}).skipped, 1);
  assert.throws(() => call('cancelAll', {expectedLabels: [ref(other)]}), errorCode('VALIDATION'));
  assert.deepEqual([...labels.values()], [other, target]);
});

test('listJobs and status distinguish orphans, duplicates, notify and invalid labels', () => {
  const {call, gas, addDraft, addLabel} = fixture();
  addDraft('r1');
  addLabel('hatoq/pending/20261214T0900+0900_r1');
  addLabel('hatoq/pending/20261214T1200+0900_r1');
  addLabel('hatoq/pending/20261214T0900+0900_missing');
  addLabel('hatoq/notify/20261214T0900+0900_r2_too-late');
  const invalid = addLabel('hatoq/not-a-job');
  const {jobs, invalidLabels} = call('listJobs');
  assert.deepEqual(invalidLabels, [ref(invalid)]);
  assert.equal(jobs.filter(job => job.status === 'duplicate').length, 2);
  const missing = jobs.find(job => job.draftId === 'missing');
  assert.equal(missing.status, 'orphaned');
  assert.equal(missing.subject, null);
  assert.equal(missing.to, null);
  const {counts} = call('status');
  assert.equal(counts.orphaned, 1);
  assert.equal(counts.notify, 1);
  assert.equal(counts.invalid, 1);
  const {health} = gas.getDraft({apiVersion: '0.1.0', draftId: 'r1'});
  assert.equal(health.notifyCount, 1);
  assert.equal(health.invalidLabels[0].labelName, invalid.name);
});

test('batch schedule checks recipients and current labels, limits scope and preserves partial success', () => {
  const {call, addDraft, addLabel, users, locks, attached, labels} = fixture();
  for (const id of ['r1', 'r2', 'r3', 'r4', 'r5', 'outside']) addDraft(id);
  addDraft('empty', {Subject: 'Empty'});
  addDraft('bcc', {Bcc: 'private@example.com'});
  addLabel('hatoq/pending/20261214T0900+0900_r2');
  addLabel('hatoq/pending/bad_r3');
  addLabel('hatoq/pending/20261214T0900+0900_r4');
  addLabel('hatoq/pending/20261214T1000+0900_r4');
  const create = users.Labels.create;
  users.Labels.create = (body, user) => {
    if (body.name.endsWith('_r5')) throw new Error('Quota exceeded');
    return create(body, user);
  };
  const draftIds = ['r1', 'r2', 'r3', 'r4', 'r5', 'empty', 'missing', 'bcc'];
  const batch = call('scheduleAll', {draftIds, sendAt: future});
  assert.equal(batch.success, 2);
  assert.equal(batch.skipped, 5);
  assert.equal(batch.failed, 1);
  assert.deepEqual(batch.items.map(item => item.draftId), draftIds);
  assert.deepEqual(batch.items.map(item => item.outcome),
    ['success', 'skipped', 'skipped', 'skipped', 'failed', 'skipped', 'skipped', 'success']);
  assert.ok(batch.items.filter(item => item.outcome !== 'success').every(item => item.reason));
  assert.equal(labels.size, 6);
  assert.equal(attached.length, 2);
  assert.deepEqual(locks, [['wait', 30000], ['release']]);
});

test('batch cancellation skips changed and non-pending labels, force is single-item only', () => {
  const {call, addDraft, addLabel, drafts, labels} = fixture();
  for (const id of ['r1', 'r2', 'r3', 'r4']) addDraft(id);
  const pending = addLabel('hatoq/pending/20261214T0900+0900_r1');
  const stale = addLabel('hatoq/pending/20261214T0900+0900_r2');
  const sending = addLabel('hatoq/sending/20261214T0900+0900_r3');
  const notify = addLabel('hatoq/notify/20261214T0900+0900_r4_send-unknown');
  const orphan = addLabel('hatoq/pending/20261214T0900+0900_r5');
  const expectedLabels = [pending, stale, sending, notify, orphan].map(ref);
  stale.name = 'hatoq/pending/20261214T1234+0900_r2';
  const added = addLabel('hatoq/pending/20261214T0900+0900_new');
  const result = call('cancelAll', {expectedLabels});
  assert.equal(result.success, 2);
  assert.equal(result.skipped, 3);
  assert.deepEqual([...labels.values()], [stale, sending, notify, added]);
  for (const [draftId, label] of [['r3', sending], ['r4', notify]]) {
    const args = {draftId, expectedLabel: ref(label)};
    assert.throws(() => call('cancel', args), errorCode('CONFLICT'));
    call('cancel', {...args, force: true});
  }
  assert.deepEqual([...labels.values()], [stale, added]);
  assert.equal(drafts.size, 4);
});
