// Closed set of fixtures only. No caller-provided catalog, permission or task data.
globalThis.CreativePreview = (() => {
  function eligible(data, recipient) {
    const allowed = row => row.project === data.project && row.valid === true &&
      row.read === true && Array.isArray(row.share) && row.share.includes(recipient) && !row.private && row.purpose === '分镜';
    const assets = data.images.filter(row => allowed(row) && row.mark === '已采用' &&
      row.identity && row.identity === row.adoptedIdentity);
    const rules = data.settings.filter(row => allowed(row) && row.stage === 'active' && row.evidence === true);
    return [...assets.sort((a,b) => a.role === b.role ? 0 : a.role === '服装' ? -1 : 1), ...rules];
  }

  function session() {
    const snapshots = new WeakSet();
    let data, recipient, task, selected = [], next, epoch = 0, revision = 0;
    function close() {
      data = task = null;
      selected = [];
      recipient = next = '';
      epoch++;
      revision++;
    }
    function open(project, who, mode, linked = true) {
      close();
      data = CreativeSamples.sample(project);
      recipient = who;
      task = linked ? data.task : null;
      next = task ? data.next : '';
      if (task && mode === 'auto') {
        selected = eligible(data, recipient)
          .filter(row => row.task === task.id && row.auto === true).map(row => row.id);
      }
    }
    function choose(id, on) {
      if (!data || !eligible(data, recipient).some(row => row.id === id)) return false;
      selected = selected.filter(value => value !== id);
      if (on) selected.push(id);
      revision++;
      return true;
    }
    function move(id, step) {
      const i = selected.indexOf(id);
      if (i < 0 || ![-1,1].includes(step) || !selected[i + step]) return;
      [selected[i], selected[i + step]] = [selected[i + step], selected[i]];
      revision++;
    }
    function describe() {
      if (!data) return null;
      const available = eligible(data, recipient).map(row => ({
        id: row.id, title: row.title, role: row.role || '设定', version: row.version,
        ...(row.identity ? {identity: row.identity, markRevision: row.markRevision} : {}),
      }));
      const items = selected.map(id => available.find(row => row.id === id));
      if (items.some(row => !row)) return null;
      const view = {project: data.project, title: data.title, epoch, recipient, purpose: '分镜',
        task: task && {...task}, revision, next, available, items};
      snapshots.add(view);
      return view;
    }
    // Retain only the current in-memory revision. Even matching labels after A → B → A are stale.
    function current(snapshot) {
      return snapshots.has(snapshot) && !!data && snapshot.epoch === epoch && snapshot.revision === revision &&
        JSON.stringify(snapshot) === JSON.stringify(describe());
    }
    return {open, close, choose, move, describe, current,
      setNext(value) { next = value; revision++; },
      clear() { selected = []; revision++; },
    };
  }
  return Object.freeze({eligible, session});
})();
