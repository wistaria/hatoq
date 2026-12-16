const API_VERSION_ = '0.1.0';
const BATCH_LIMIT_ = 50;

function fail_(code, message, details) {
  throw new Error('hatoq:' + JSON.stringify({code, message, details: details || {}}));
}

function locked_(operation) {
  const lock = LockService.getScriptLock();
  try {
    lock.waitLock(30000);
  } catch (error) {
    fail_('BUSY', 'ロックを取得できません。しばらく待ってから再試行してください。');
  }
  try {
    return operation();
  } finally {
    lock.releaseLock();
  }
}

function api_(request, write, operation) {
  if (!request || typeof request.apiVersion !== 'string' ||
      request.apiVersion.split('.')[0] !== API_VERSION_.split('.')[0]) {
    fail_('VERSION_MISMATCH', 'API バージョンが異なります。GAS を再デプロイしてください。',
          {apiVersion: API_VERSION_});
  }
  const run = () => {
    const state = readLabels_();
    state.health = health_(state);
    const result = operation(state);
    return {apiVersion: API_VERSION_, health: state.health, result};
  };
  try {
    return write ? locked_(run) : run();
  } catch (error) {
    const message = String(error.message);
    if (message.startsWith('hatoq:')) throw error;
    // Do not forward Google errors verbatim: they may contain private data.
    if (/not been used|disabled|accessNotConfigured|Gmail is not defined/i.test(message)) {
      fail_('INTERNAL', 'Gmail API を有効化し、GAS の拡張サービス Gmail v1 を確認してください。',
            {stage: 'gmail-api'});
    }
    if (/scope|authorization|permission/i.test(message)) {
      fail_('INTERNAL', 'GAS の OAuth スコープを確認し、hatoq setup で再認証してください。',
            {stage: 'scopes'});
    }
    fail_('INTERNAL', 'GAS で処理に失敗しました。hatoq doctor で設定と予約を確認してください。');
  }
}

function checkFuture_(sendAt) {
  const time = parseMinute_(minuteStamp_(sendAt));
  if (Date.parse(time.sendAt) <= Date.now()) fail_('VALIDATION', '過去の日時は指定できません。');
  return time.sendAt;
}

function createJob_(draft, sendAt) {
  const label = createLabel_(pendingName_(draft.draftId, sendAt), 'pending');
  if (draft.threadId) {
    try {
      Gmail.Users.Threads.modify({addLabelIds: [label.id]}, 'me', draft.threadId);
    } catch (error) {
      // Draft-only threads may not accept labels. The reservation is already valid.
    }
  }
  return jobView_(parseLabel_(label), draft, false);
}

function schedule(request) {
  return api_(request, true, state => {
    const {draftId, sendAt} = request;
    checkDraftId_(draftId);
    const utc = checkFuture_(sendAt);
    const jobs = state.byDraft.get(draftId) || [];
    if (jobs.length) {
      if (jobs.length === 1 && jobs[0].status === 'pending' && jobs[0].sendAt === utc) {
        return jobView_(jobs[0], readDraft_(draftId), false);
      }
      fail_('CONFLICT', '既に予約があります。hatoq drafts --scheduled で確認してください。');
    }
    if (associatedInvalid_(state, draftId)) {
      fail_('CONFLICT', '関連する不正ラベルがあります。hatoq doctor で確認してください。');
    }
    const draft = readDraft_(draftId);
    if (!draft) fail_('NOT_FOUND', '下書きが見つかりません。');
    return createJob_(draft, sendAt);
  });
}

function checkRef_(ref) {
  if (!ref || typeof ref.labelId !== 'string' || !ref.labelId ||
      typeof ref.labelName !== 'string' || !ref.labelName) {
    fail_('VALIDATION', 'ラベル ID と名前を指定してください。');
  }
}

// Expected values are only compared against validated jobs. Never delete a
// caller-supplied label ID directly.
function matchJob_(state, draftId, ref, force) {
  const jobs = state.byDraft.get(draftId) || [];
  if (jobs.length !== 1) return null;
  const job = jobs[0];
  if (job.labelId !== ref.labelId || job.labelName !== ref.labelName ||
      (!force && job.status !== 'pending') || !currentLabel_(job)) return null;
  return job;
}

function expectedJob_(state, request, force) {
  checkDraftId_(request.draftId);
  checkRef_(request.expectedLabel);
  const job = matchJob_(state, request.draftId, request.expectedLabel, force);
  if (!job) fail_('CONFLICT', '予約が変更されたか、現在の状態では操作できません。');
  return job;
}

function reschedule(request) {
  return api_(request, true, state => {
    checkFuture_(request.sendAt);
    const job = expectedJob_(state, request, false);
    const draft = readDraft_(job.draftId);
    if (!draft) fail_('NOT_FOUND', '下書きが見つかりません。');
    const name = pendingName_(job.draftId, request.sendAt);
    const updated = name === job.labelName ? job : renameJob_(job, name, 'pending');
    return jobView_(updated, draft, false);
  });
}

function cancel(request) {
  return api_(request, true, state => {
    const job = expectedJob_(state, request, request.force === true);
    removeLabel_(job);
    if (job.status === 'notify') state.health.notifyCount--;
    return {labelId: job.labelId, labelName: job.labelName};
  });
}

function checkBatch_(items) {
  if (!Array.isArray(items) || items.length > BATCH_LIMIT_) {
    fail_('VALIDATION', '一括操作は1回につき50件までです。');
  }
}

function batch_(targets, apply) {
  const result = {items: [], success: 0, skipped: 0, failed: 0};
  const seen = new Set();
  for (const target of targets) {
    const draftId = target.draftId;
    let outcome, reason;
    try {
      reason = seen.has(draftId) ? 'conflict' : apply(target);
      outcome = reason ? 'skipped' : 'success';
    } catch (error) {
      outcome = 'failed';
      reason = 'internal';
    }
    seen.add(draftId);
    result.items.push({draftId, outcome, reason});
    result[outcome]++;
  }
  return result;
}

function scheduleAll(request) {
  return api_(request, true, state => {
    checkBatch_(request.draftIds);
    checkFuture_(request.sendAt);
    const targets = request.draftIds.map(draftId => {
      if (typeof draftId !== 'string') fail_('VALIDATION', 'Draft ID は文字列で指定してください。');
      return {draftId};
    });
    return batch_(targets, ({draftId}) => {
      if (!DRAFT_ID_.test(draftId)) return 'invalid-draft-id';
      if (associatedInvalid_(state, draftId)) return 'invalid-label';
      const jobs = state.byDraft.get(draftId) || [];
      if (jobs.length) return jobs.length === 1 ? 'already-scheduled' : 'duplicate';
      const draft = readDraft_(draftId);
      if (!draft) return 'draft-not-found';
      if (!hasRecipient_(draft)) return 'missing-recipient';
      createJob_(draft, request.sendAt);
      return null;
    });
  });
}

function cancelAll(request) {
  return api_(request, true, state => {
    checkBatch_(request.expectedLabels);
    const targets = request.expectedLabels.map(ref => {
      checkRef_(ref);
      const expected = parseLabel_({id: ref.labelId, name: ref.labelName});
      if (!expected) fail_('VALIDATION', '予約ラベルを指定してください。');
      return expected;
    });
    return batch_(targets, expected => {
      const job = matchJob_(state, expected.draftId, expected, false);
      if (!job) return 'conflict';
      removeLabel_(job);
      return null;
    });
  });
}
