const MAX_SENDS_ = 20;
const MAX_RUNTIME_MS_ = 4 * 60 * 1000;
const MAX_LATENESS_MS_ = 60 * 60 * 1000;

// Pure decision on a fresh label snapshot. A sending label seen under the
// script lock can only have survived an interrupted earlier execution.
function workerDecision_(job, siblings, nowMs) {
  if (job.status === 'notify') return 'notify';
  if (job.status === 'sending') return 'stale-sending';
  if (job.status !== 'pending') return 'wait';
  if (siblings.length > 1) {
    return siblings.some(j => Date.parse(j.sendAt) <= nowMs) ? 'duplicate' : 'wait';
  }
  const delay = nowMs - Date.parse(job.sendAt);
  if (delay < 0) return 'wait';
  return delay > MAX_LATENESS_MS_ ? 'too-late' : 'send';
}

function sendFailure_(error) {
  const code = Number(error.code || (error.details && error.details.code));
  if ([400, 401, 403, 404, 422].includes(code) ||
      /invalid (argument|recipient|address|to header)|recipient address required|bad request/i.test(error.message)) {
    return 'send-rejected';
  }
  return 'send-unknown';
}

function withinBudget_(run) {
  return run.sends < MAX_SENDS_ && Date.now() < run.deadline;
}

function markFailure_(job, reason, siblings) {
  const name = 'hatoq/notify/' + job.labelName.split('/')[2] + '_' + reason;
  // A manually created notification can already represent this exact failure.
  const existing = siblings.find(other => other.labelName === name);
  if (existing && currentLabel_(existing)) {
    removeLabel_(job);
    return null;
  }
  return renameJob_(job, name, 'notify');
}

function deliver_(job, siblings, draft, run) {
  if (!draft) return markFailure_(job, 'draft-not-found', siblings);
  if (Date.now() - Date.parse(job.sendAt) > MAX_LATENESS_MS_) {
    return markFailure_(job, 'too-late', siblings);
  }
  if (!hasRecipient_(draft)) return markFailure_(job, 'send-rejected', siblings);
  if (!withinBudget_(run)) return null;
  const sending = renameJob_(job, job.labelName.replace('/pending/', '/sending/'), 'sending');
  run.sends++;
  try {
    Gmail.Users.Drafts.send({id: job.draftId}, 'me');
  } catch (error) {
    return markFailure_(sending, sendFailure_(error), siblings);
  }
  // Cleanup errors leave "sending", never "pending": the next run must not resend.
  removeLabel_(sending);
  return null;
}

function processJob_(job, run, deferred, initialDecision) {
  if (!currentLabel_(job)) return;
  const siblings = readLabels_().byDraft.get(job.draftId) || [];
  if (!siblings.some(j => j.labelId === job.labelId && j.labelName === job.labelName)) return;
  // A sibling removed between the scan and the lock must not turn a known
  // duplicate into a send. Also look for duplicates added since the scan.
  const action = initialDecision === 'duplicate' ? 'duplicate' :
    workerDecision_(job, siblings, Date.now());
  if (action === 'wait') return;
  let notice, draft;
  if (action === 'send' || action === 'too-late') {
    draft = readDraft_(job.draftId);
    notice = deliver_(job, siblings, draft, run);
  } else if (action === 'notify') {
    notice = job;
  } else {
    notice = markFailure_(job, action, siblings);
  }
  if (!notice || !withinBudget_(run)) return;
  // Keep a duplicate marker until *all* pending siblings are suppressed. If
  // interrupted between items, the next run still sees the duplicate.
  if (siblings.some(j => j.status === 'pending' && j.labelId !== job.labelId)) {
    if (deferred) deferred.push(notice);
    return;
  }
  if (draft === undefined) {
    try {
      draft = readDraft_(notice.draftId);
    } catch (error) {
      // Subject and thread link are optional when retrying a notification.
      draft = null;
    }
  }
  if (!withinBudget_(run)) return;
  run.sends++;
  notifyFailure_(notice, draft, run.timeZone);
  removeLabel_(notice);
}

function processInvalid_(ref, run) {
  const key = INVALID_KEY_ + ref.labelId;
  if (!currentLabel_(ref) || run.props.getProperties()[key]) return;
  run.sends++;
  notifyInvalid_(ref);
  run.props.setProperties({[key]: '1'});
}

function processItems_(items, run, operation) {
  for (const item of items) {
    if (!withinBudget_(run)) return false;
    const lock = LockService.getScriptLock();
    if (!lock.tryLock(1000)) return false;
    try {
      operation(item);
    } catch (error) {
      // Leave the last durable label in place. Do not log raw Gmail errors.
    } finally {
      lock.releaseLock();
    }
  }
  return true;
}

function runWorker_() {
  const start = Date.now();
  const state = readLabels_();
  const props = PropertiesService.getScriptProperties();
  const settings = props.getProperties();
  const run = {
    props, timeZone: settings['hatoq.timeZone'] || 'Etc/UTC',
    deadline: start + MAX_RUNTIME_MS_, sends: 0
  };
  try {
    const invalid = new Set(state.invalidLabels.map(ref => INVALID_KEY_ + ref.labelId));
    for (const key of Object.keys(settings)) {
      if (key.startsWith(INVALID_KEY_) && !invalid.has(key)) props.deleteProperty(key);
    }
    // Idle path: one label listing, no draft access and no script lock.
    // An old notification backlog must not consume every slot before due mail.
    const queue = state.jobs
      .map(job => ({job, action: workerDecision_(job, state.byDraft.get(job.draftId), start)}))
      .filter(item => item.action !== 'wait')
      .sort((a, b) => (a.action === 'notify') - (b.action === 'notify') ||
                      Date.parse(a.job.sendAt) - Date.parse(b.job.sendAt));
    const deferred = [];
    if (!processItems_(queue, run, item => processJob_(item.job, run, deferred, item.action))) return;
    if (!processItems_(deferred, run, job => processJob_(job, run, null))) return;
    const unseen = state.invalidLabels.filter(ref => !settings[INVALID_KEY_ + ref.labelId]);
    processItems_(unseen, run, ref => processInvalid_(ref, run));
  } finally {
    props.setProperties({
      'hatoq.lastRunAt': new Date(start).toISOString(),
      'hatoq.lastRunDurationMs': String(Date.now() - start)
    });
  }
}
