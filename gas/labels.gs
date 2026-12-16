// The label resource is the reservation. Thread membership is only a visual hint.
const PARENTS_ = ['hatoq', 'hatoq/pending', 'hatoq/sending', 'hatoq/notify'];
const COLORS_ = {
  pending: {backgroundColor: '#285bac', textColor: '#ffffff'},
  sending: {backgroundColor: '#fad165', textColor: '#000000'},
  notify: {backgroundColor: '#cc3a21', textColor: '#ffffff'}
};
const DRAFT_ID_ = /^[A-Za-z0-9-]{1,64}$/;
const JOB_LABEL_ = /^hatoq\/(pending|sending|notify)\/(\d{8}T\d{4}[+-]\d{4})_([A-Za-z0-9-]{1,64})(?:_([a-z-]+))?$/;

// Parse the same minute representation for API input and for labels.
// Round-tripping rejects calendar overflows that Date would silently normalize.
function parseMinute_(stamp) {
  const m = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})([+-])(\d{2})(\d{2})$/.exec(stamp);
  if (!m || m[1] === '0000' || Number(m[8]) > 59) return null;
  const offset = (Number(m[7]) * 60 + Number(m[8])) * (m[6] === '-' ? -1 : 1);
  if (offset < -720 || offset > 840) return null;
  const wall = m[1] + '-' + m[2] + '-' + m[3] + 'T' + m[4] + ':' + m[5] + ':00.000Z';
  const local = new Date(wall);
  if (isNaN(local.getTime()) || local.toISOString() !== wall) return null;
  const utc = new Date(local.getTime() - offset * 60000).toISOString();
  if (utc.length !== 24 || utc.startsWith('0000')) return null;
  return {sendAt: utc.replace('.000Z', 'Z'), displayOffset: m[6] + m[7] + ':' + m[8]};
}

function parseLabel_(label) {
  const m = JOB_LABEL_.exec(label.name);
  if (!m || (m[1] === 'notify') !== Boolean(m[4])) return null;
  if (m[4] && (m[4] === 'invalid-label' || !Object.prototype.hasOwnProperty.call(REASONS_, m[4]))) {
    return null;
  }
  const time = parseMinute_(m[2]);
  if (!time) return null;
  return {
    draftId: m[3], labelId: label.id, labelName: label.name,
    sendAt: time.sendAt, displayOffset: time.displayOffset,
    status: m[1], reason: m[4] || null
  };
}

function checkDraftId_(id) {
  if (typeof id !== 'string' || !DRAFT_ID_.test(id)) {
    fail_('VALIDATION', 'Draft ID の形式が不正です。');
  }
}

function minuteStamp_(sendAt) {
  const m = typeof sendAt === 'string' &&
    /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::00(?:\.0+)?)?(Z|[+-]\d{2}:\d{2})$/.exec(sendAt);
  if (m) {
    const offset = m[6] === 'Z' ? '+0000' : m[6].replace(':', '');
    const stamp = m[1] + m[2] + m[3] + 'T' + m[4] + m[5] + offset;
    if (parseMinute_(stamp)) return stamp;
  }
  fail_('VALIDATION', 'sendAt は UTC オフセット付きの分単位の日時を指定してください。');
}

function pendingName_(draftId, sendAt) {
  checkDraftId_(draftId);
  return 'hatoq/pending/' + minuteStamp_(sendAt) + '_' + draftId;
}

function indexLabels_(labels) {
  const jobs = [];
  const byDraft = new Map();
  const invalidLabels = [];
  for (const label of labels) {
    if (!label.name.startsWith('hatoq/') || PARENTS_.includes(label.name)) continue;
    const job = parseLabel_(label);
    if (!job) {
      invalidLabels.push({labelId: label.id, labelName: label.name});
      continue;
    }
    jobs.push(job);
    if (!byDraft.has(job.draftId)) byDraft.set(job.draftId, []);
    byDraft.get(job.draftId).push(job);
  }
  return {labels, jobs, byDraft, invalidLabels};
}

function readLabels_() {
  return indexLabels_(Gmail.Users.Labels.list('me').labels || []);
}

function associatedInvalid_(state, id) {
  return state.invalidLabels.some(ref => ref.labelName.split(/[/_]/).slice(1).includes(id));
}

function missing_(error) {
  return Number(error.code || (error.details && error.details.code)) === 404 ||
    /\b404\b|\bnot found\b/i.test(error.message);
}

function currentLabel_(ref) {
  let label;
  try {
    label = Gmail.Users.Labels.get('me', ref.labelId);
  } catch (error) {
    if (missing_(error)) return null;
    throw error;
  }
  return label && label.name === ref.labelName ? label : null;
}

function createLabel_(name, state) {
  const label = {name, labelListVisibility: 'labelShow', messageListVisibility: 'show'};
  if (state) label.color = COLORS_[state];
  return Gmail.Users.Labels.create(label, 'me');
}

function renameJob_(job, name, status) {
  Gmail.Users.Labels.patch({name, color: COLORS_[status]}, 'me', job.labelId);
  return parseLabel_({id: job.labelId, name});
}

function removeLabel_(ref) {
  Gmail.Users.Labels.remove('me', ref.labelId);
}
