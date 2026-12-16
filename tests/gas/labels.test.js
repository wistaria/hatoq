'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {load, now, future} = require('./fixture');

// These helpers must work even when Gmail, ScriptApp and Utilities are absent.
const {parseLabel_, pendingName_, workerDecision_} = load();
const parse = name => parseLabel_({id: 'Label_123', name});

test('label round trips preserve the local representation and expose the UTC instant', () => {
  for (const [at, stamp, offset] of [
    [future, '20261214T1000+0900', '+09:00'],
    ['2026-12-14T01:00:00Z', '20261214T0100+0000', '+00:00'],
    ['2026-12-13T13:00-12:00', '20261213T1300-1200', '-12:00'],
    ['2026-12-14T15:00+14:00', '20261214T1500+1400', '+14:00'],
    ['2026-12-14T06:45+05:45', '20261214T0645+0545', '+05:45'],
  ]) {
    const name = pendingName_('r-123A', at);
    assert.equal(name, 'hatoq/pending/' + stamp + '_r-123A');
    const job = parse(name);
    assert.equal(job.labelId, 'Label_123');
    assert.equal(job.labelName, name);
    assert.equal(job.draftId, 'r-123A');
    assert.equal(job.status, 'pending');
    assert.equal(job.reason, null);
    assert.equal(job.displayOffset, offset);
    assert.match(job.sendAt, /Z$/);
    assert.equal(Date.parse(job.sendAt), Date.parse(future));
  }
  const notice = parse('hatoq/notify/20240229T2359-0330_a_send-unknown');
  assert.equal(notice.status, 'notify');
  assert.equal(notice.reason, 'send-unknown');
  assert.equal(Date.parse(notice.sendAt), Date.parse('2024-03-01T03:29Z'));
  assert.ok(parse('hatoq/sending/20261214T0900+0900_' + 'x'.repeat(64)));
});

test('parents, lookalikes, invalid calendar values and unknown reasons are never jobs', () => {
  const tail = '20261214T0900+0900_r1';
  for (const name of [
    'hatoq', 'hatoq/pending', 'hatoq/sending', 'hatoq/notify', 'hatoq/pending/',
    'folder/hatoq/pending/' + tail, 'hatoq/unknown/' + tail,
    'hatoq/notify/' + tail, 'hatoq/notify/' + tail + '_oops',
    'hatoq/notify/' + tail + '_send-unknown_extra', 'hatoq/sending/' + tail + '_send-unknown',
    ...['20260229T0900+0900', '20261301T0900+0900', '20261214T2400+0900',
      '20261214T0960+0900', '20261214T0900+0860', '20261214T0900+1401',
      '20261214T0900-1201', '20261214T0900Z'].map(t => 'hatoq/pending/' + t + '_a'),
    ...['', 'a_b', 'r/1', 'x'.repeat(65), '🕊'].map(id => 'hatoq/pending/20261214T0900+0900_' + id),
  ]) assert.equal(parse(name), null, name);
});

test('decision boundaries use UTC and never resend sending or notify jobs', () => {
  const pending = parse('hatoq/pending/20261214T0900+0900_r1');
  const later = parse('hatoq/pending/20261214T1000+0900_r1');
  const decide = (ms, siblings = [pending]) => workerDecision_(pending, siblings, ms);
  assert.equal(decide(now - 1), 'wait');
  assert.equal(decide(now), 'send');
  assert.equal(decide(now + 3600000), 'send');
  assert.equal(decide(now + 3600001), 'too-late');
  assert.equal(decide(now - 1, [pending, later]), 'wait');
  assert.equal(decide(now, [pending, later]), 'duplicate');
  for (const [tail, result] of [
    ['sending/20261214T0900+0900_r1', 'stale-sending'],
    ['notify/20261214T0900+0900_r1_send-rejected', 'notify'],
  ]) {
    const job = parse('hatoq/' + tail);
    assert.equal(workerDecision_(job, [job], now), result);
  }
});
