// Split on separators outside quoted display names, comments and angle brackets.
// Addresses are for confirmation only. Delivery always uses Gmail's stored draft.
function mailboxes_(header) {
  const addresses = [];
  let quoted = false, angle = false, comment = 0, part = '';
  for (let i = 0; i < header.length; i++) {
    const ch = header[i];
    if ((comment || quoted) && ch === '\\') {
      if (!comment) part += header.slice(i, i + 2);
      i++;
      continue;
    }
    if (!quoted && ch === '(') comment++;
    if (comment) {
      if (ch === ')') comment--;
      continue;
    }
    if (ch === '"') quoted = !quoted;
    if (!quoted) {
      if (ch === '<') angle = true;
      if (ch === '>') angle = false;
      if (!angle && (ch === ',' || ch === ';' || ch === ':')) {
        if (ch !== ':') addresses.push(part);
        part = '';
        continue;
      }
    }
    part += ch;
  }
  addresses.push(part);
  return addresses.map(value => {
    const match = /<([^<>]*)>\s*$/.exec(value);
    return (match ? match[1] : value).trim();
  }).filter(Boolean);
}

function readDraft_(draftId) {
  let draft;
  try {
    draft = Gmail.Users.Drafts.get('me', draftId, {format: 'metadata'});
  } catch (error) {
    // A manually created label can reference a syntactically valid ID that
    // Gmail does not recognize, including a malformed underlying Gmail key.
    if (missing_(error) || /invalid id value/i.test(error.message)) return null;
    throw error;
  }
  const msg = draft.message;
  const headers = (msg.payload && msg.payload.headers) || [];
  const values = key => headers.filter(h => h.name.toLowerCase() === key).map(h => h.value);
  const addresses = key => values(key).reduce((all, value) => all.concat(mailboxes_(value)), []);
  const updated = msg.internalDate ? Number(msg.internalDate) : Date.parse(values('date')[0]);
  return {
    draftId, messageId: msg.id, threadId: msg.threadId,
    subject: values('subject')[0] || '', to: addresses('to'), cc: addresses('cc'), bcc: addresses('bcc'),
    updatedAt: Number.isFinite(updated) ? new Date(updated).toISOString() : null,
    job: null
  };
}

function hasRecipient_(draft) {
  return draft.to.length + draft.cc.length + draft.bcc.length > 0;
}

function jobView_(job, draft, duplicate) {
  let status = job.status;
  if (duplicate) status = 'duplicate';
  else if (!draft && status === 'pending') status = 'orphaned';
  return {
    ...job, status, subject: draft && draft.subject,
    to: draft && draft.to, cc: draft && draft.cc, bcc: draft && draft.bcc,
    updatedAt: draft && draft.updatedAt
  };
}

function draftView_(state, id) {
  const draft = readDraft_(id);
  const jobs = state.byDraft.get(id);
  if (draft && jobs) draft.job = jobView_(jobs[0], draft, jobs.length > 1);
  return draft;
}

function getDraft(request) {
  return api_(request, false, state => {
    checkDraftId_(request.draftId);
    const draft = draftView_(state, request.draftId);
    if (!draft) fail_('NOT_FOUND', '下書きが見つかりません。');
    return draft;
  });
}

function listDrafts(request) {
  return api_(request, false, state => {
    const {query, pageToken, pageSize} = request;
    if ((pageSize != null && (!Number.isInteger(pageSize) || pageSize < 1 || pageSize > 500)) ||
        (query != null && typeof query !== 'string') ||
        (pageToken != null && typeof pageToken !== 'string')) {
      fail_('VALIDATION', '検索条件またはページ指定が不正です。');
    }
    const options = {maxResults: pageSize || 50};
    if (query) options.q = query;
    if (pageToken) options.pageToken = pageToken;
    const page = Gmail.Users.Drafts.list('me', options);
    const items = (page.drafts || []).map(d => draftView_(state, d.id)).filter(Boolean);
    return {items, nextPageToken: page.nextPageToken || null};
  });
}

function listJobs(request) {
  return api_(request, false, state => {
    const drafts = new Map();
    const jobs = state.jobs.map(job => {
      const id = job.draftId;
      if (!drafts.has(id)) drafts.set(id, readDraft_(id));
      return jobView_(job, drafts.get(id), state.byDraft.get(id).length > 1);
    });
    return {jobs, invalidLabels: state.invalidLabels};
  });
}

function counts_(state) {
  const counts = {
    pending: 0, sending: 0, notify: 0, duplicate: 0, orphaned: 0, invalid: state.invalidLabels.length
  };
  const pending = new Set();
  for (const job of state.jobs) {
    counts[job.status]++;
    if (state.byDraft.get(job.draftId).length > 1) counts.duplicate++;
    else if (job.status === 'pending') pending.add(job.draftId);
  }
  // Checking existence only needs IDs, even with a large number of jobs.
  const options = {maxResults: 500};
  while (pending.size) {
    const page = Gmail.Users.Drafts.list('me', options);
    for (const draft of page.drafts || []) pending.delete(draft.id);
    if (!page.nextPageToken) break;
    options.pageToken = page.nextPageToken;
  }
  counts.orphaned = pending.size;
  return counts;
}
