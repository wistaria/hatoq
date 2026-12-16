// Emulate scripts.run using the actual GAS files and a per-test in-memory mailbox.
'use strict';

const {fixture} = require('../gas/fixture.js');
const {createInterface} = require('node:readline');
const env = fixture();
env.clock.time = Date.now();
env.addDraft('r-first', {To: 'owner@example.com', Subject: 'Before'});
env.addDraft('r-second', {Bcc: 'owner@example.com', Subject: 'Another'});
env.addDraft('r-empty', {Subject: 'Empty'});

createInterface({input: process.stdin}).on('line', line => {
  const {name, params} = JSON.parse(line);
  try {
    if (name === '_tick') {
      env.addDraft('r-first', {To: 'owner@example.com', Subject: 'After'});
      env.clock.time = Date.parse(params.at);
      env.work();
      console.log(JSON.stringify({
        sent: env.sent.map(d => d.message.payload.headers.find(h => h.name === 'Subject').value),
        notifications: env.notifications,
      }));
      return;
    }
    const result = env.gas[name](params);
    console.log(JSON.stringify({done: true, response: {result}}));
  } catch (e) {
    console.log(JSON.stringify({done: true, error: {details: [{errorMessage: String(e)}]}}));
  }
});
