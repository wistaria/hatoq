const DEFAULT_INTERVAL_ = 5;
const INVALID_KEY_ = 'hatoq.invalid.';

function workerTriggers_() {
  return ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'runWorker_');
}

function health_(state) {
  const settings = PropertiesService.getScriptProperties().getProperties();
  const desiredInterval = Number(settings['hatoq.desiredInterval']) || DEFAULT_INTERVAL_;
  const active = Number(settings['hatoq.interval']);
  const triggerCount = workerTriggers_().length;
  const duration = settings['hatoq.lastRunDurationMs'];
  return {
    lastRunAt: settings['hatoq.lastRunAt'] || null,
    lastRunDurationMs: duration == null ? null : Number(duration),
    timeZone: settings['hatoq.timeZone'] || null,
    interval: active || desiredInterval, desiredInterval, triggerCount,
    needsTriggerInstall: triggerCount !== 1 || active !== desiredInterval,
    invalidLabels: state.invalidLabels,
    notifyCount: state.jobs.filter(job => job.status === 'notify').length
  };
}

function setTrigger_(interval) {
  const props = PropertiesService.getScriptProperties();
  const previous = workerTriggers_();
  if (previous.length === 1 && Number(props.getProperties()['hatoq.interval']) === interval) return;
  // Do not accumulate more triggers if an earlier replacement was interrupted.
  if (previous.length > 1) {
    for (const extra of previous.slice(1)) ScriptApp.deleteTrigger(extra);
    // Apps Script cannot report the interval of the remaining trigger.
    props.deleteProperty('hatoq.interval');
  }
  // Keep the current trigger if execution via scripts.run cannot create one.
  ScriptApp.newTrigger('runWorker_').timeBased().everyMinutes(interval).create();
  props.setProperties({'hatoq.interval': String(interval)});
  if (previous.length) ScriptApp.deleteTrigger(previous[0]);
}

// Run these from the Apps Script editor if trigger management via the API is blocked.
function installTrigger_() {
  locked_(() => {
    const settings = PropertiesService.getScriptProperties().getProperties();
    setTrigger_(Number(settings['hatoq.desiredInterval']) || DEFAULT_INTERVAL_);
  });
}

function removeTrigger_() {
  locked_(() => {
    for (const trigger of workerTriggers_()) ScriptApp.deleteTrigger(trigger);
    PropertiesService.getScriptProperties().deleteProperty('hatoq.interval');
  });
}

function missingParents_(state) {
  return PARENTS_.filter(name => !state.labels.some(label => label.name === name));
}

function setup(request) {
  return api_(request, true, state => {
    const interval = request.interval == null ? DEFAULT_INTERVAL_ : request.interval;
    const zone = request.timeZone;
    if (![1, 5, 10, 15, 30].includes(interval)) {
      fail_('VALIDATION', '実行間隔は 1、5、10、15、30 分のいずれかを指定してください。');
    }
    if (typeof zone !== 'string' || !/^[A-Za-z0-9_+\/-]+$/.test(zone)) {
      fail_('VALIDATION', 'タイムゾーンを指定してください。');
    }
    try {
      if (typeof Intl !== 'undefined') new Intl.DateTimeFormat('en', {timeZone: zone});
      else Utilities.formatDate(new Date(), zone, 'yyyy-MM-dd (EEE) HH:mm Z');
    } catch (error) {
      fail_('VALIDATION', 'IANA タイムゾーンを指定してください。');
    }
    for (const name of missingParents_(state)) createLabel_(name);
    PropertiesService.getScriptProperties().setProperties({
      'hatoq.desiredInterval': String(interval), 'hatoq.timeZone': zone
    });
    try {
      setTrigger_(interval);
    } catch (error) {
      // health_.needsTriggerInstall directs the user to the editor fallback.
    }
    state.health = health_(state);
    const {triggerCount, desiredInterval, needsTriggerInstall, timeZone} = state.health;
    return {
      apiVersion: API_VERSION_, triggerCount, interval: state.health.interval,
      desiredInterval, needsTriggerInstall, timeZone
    };
  });
}

function statusView_(state) {
  const health = state.health;
  const estimatedDailyMs = health.lastRunDurationMs == null ? null :
    health.lastRunDurationMs * (1440 / health.interval);
  return {...health, estimatedDailyMs, counts: counts_(state)};
}

function status(request) {
  return api_(request, false, statusView_);
}

function doctor(request) {
  const fix = request && request.fix === true;
  return api_(request, fix, state => {
    const removedLabels = [];
    if (fix) {
      const props = PropertiesService.getScriptProperties();
      for (const ref of state.invalidLabels) {
        if (!currentLabel_(ref)) continue;
        removeLabel_(ref);
        props.deleteProperty(INVALID_KEY_ + ref.labelId);
        removedLabels.push(ref);
      }
      Object.assign(state, readLabels_());
      state.health = health_(state);
    }
    const missingParents = missingParents_(state);
    return {
      ...statusView_(state), missingParents, removedLabels,
      checks: {
        gmail: true, trigger: !state.health.needsTriggerInstall,
        parents: missingParents.length === 0, timeZone: Boolean(state.health.timeZone)
      }
    };
  });
}

function teardown(request) {
  return api_(request, true, state => {
    const labels = state.labels
      .filter(l => l.name === 'hatoq' || l.name.startsWith('hatoq/'))
      .sort((a, b) => b.name.length - a.name.length);
    let deletedLabels = 0, deletedTriggers = 0;
    for (const label of labels) {
      const ref = {labelId: label.id, labelName: label.name};
      if (!currentLabel_(ref)) continue;
      removeLabel_(ref);
      deletedLabels++;
    }
    for (const trigger of workerTriggers_()) {
      try {
        ScriptApp.deleteTrigger(trigger);
        deletedTriggers++;
      } catch (error) {
        // Deletion may require editor access, as with installation.
        break;
      }
    }
    const props = PropertiesService.getScriptProperties();
    for (const key of Object.keys(props.getProperties())) {
      if (key.startsWith('hatoq.')) props.deleteProperty(key);
    }
    state.health = health_(readLabels_());
    return {deletedLabels, deletedTriggers, needsTriggerRemoval: state.health.triggerCount !== 0};
  });
}
