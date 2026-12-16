const REASONS_ = {
  'draft-not-found': 'The draft was not found. It may have been sent or deleted manually, or moved to Gmail scheduled send. hatoq did not send it.',
  'too-late': 'The allowed delay was exceeded. The draft was not sent. Check the trigger and schedule it again.',
  'send-rejected': 'The draft was not sent. Check the recipients and draft in Gmail.',
  'send-unknown': 'The draft may have been sent. Check Sent in Gmail before scheduling again.',
  'stale-sending': 'The previous run was interrupted. The draft may have been sent. Check Sent in Gmail before scheduling again.',
  'duplicate': 'Multiple reservations refer to this draft. The duplicate reservation was not sent.',
  'invalid-label': 'This label is not a reservation. Inspect it with hatoq doctor.'
};

// Keep untrusted draft text out of MIME headers. Fold UTF-8 encoded words
// without splitting a Unicode code point.
function encodedSubject_(subject) {
  const chars = Array.from(subject);
  const words = [];
  for (let i = 0; i < chars.length; i += 11) {
    const chunk = chars.slice(i, i + 11).join('');
    words.push('=?UTF-8?B?' + Utilities.base64Encode(chunk, Utilities.Charset.UTF_8) + '?=');
  }
  return words.join('\r\n ');
}

function mailOwner_(title, lines) {
  const owner = Gmail.Users.getProfile('me').emailAddress;
  if (!owner || /[\r\n]/.test(owner)) throw new Error('Gmail profile unavailable');
  const body = Utilities.base64Encode(lines.join('\r\n'), Utilities.Charset.UTF_8);
  const raw = [
    'From: ' + owner,
    'To: ' + owner,
    'Subject: [hatoq] ' + title,
    'MIME-Version: 1.0',
    'Content-Type: text/plain; charset=UTF-8',
    'Content-Transfer-Encoding: base64',
    '', body.match(/.{1,76}/g).join('\r\n'), ''
  ].join('\r\n');
  Gmail.Users.Messages.send({raw: Utilities.base64EncodeWebSafe(raw, Utilities.Charset.UTF_8)}, 'me');
}

function notifyFailure_(job, draft, timeZone) {
  const subject = draft && draft.subject.replace(/[\r\n]+/g, ' ');
  const local = Utilities.formatDate(new Date(job.sendAt), timeZone, 'yyyy-MM-dd (EEE) HH:mm Z')
    .replace(/([+-]\d\d)(\d\d)$/, '$1:$2');
  const lines = ['Draft ID: ' + job.draftId];
  if (subject) lines.push('Subject: ' + subject);
  lines.push('Scheduled time: ' + local + ' (' + job.sendAt + ')',
             'Reason: ' + job.reason, REASONS_[job.reason]);
  if (draft && draft.threadId) {
    lines.push('Thread: https://mail.google.com/mail/#all/' + encodeURIComponent(draft.threadId));
  }
  lines.push('Please check Gmail before scheduling again.');
  const suffix = subject ? ': ' + encodedSubject_(subject) : '';
  mailOwner_('Scheduled send failed' + suffix, lines);
}

function notifyInvalid_(ref) {
  mailOwner_('Invalid reservation label', [
    'Label: ' + ref.labelName.replace(/[\r\n]+/g, ' '),
    'Reason: invalid-label',
    REASONS_['invalid-label']
  ]);
}
