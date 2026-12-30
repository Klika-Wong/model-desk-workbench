(() => {
  const $ = id => document.getElementById(id);
  const preview = CreativePreview.session();
  let sample, page = 1, started, measured;
  function discardDescription() {
    $('description').hidden = true;
    $('description').replaceChildren();
  }
  function reset() {
    discardDescription();
    preview.close();
    sample = null;
    $('exercise').hidden = true;
    for (const id of ['files','selection','rules','title','brief','result','reason','status']) $(id).replaceChildren();
    $('search').value = $('next').value = '';
    $('start').disabled = false;
  }
  function start() {
    reset();
    started = performance.now();
    measured = null;
    const project = Number($('project').value);
    const who = $('recipient').value;
    const mode = $('mode').value;
    preview.open(project, who, mode, $('linked').checked);
    if (who !== 'B') {
      $('status').textContent = '接收方没有样本授权，清单为空。';
      preview.close();
      return;
    }
    sample = CreativeSamples.sample(project);
    $('exercise').hidden = false;
    $('start').disabled = true;
    $('title').textContent = sample.title + ' · 交给 ' + who;
    $('brief').textContent = '为下一镜选出服装、场景定稿和生效设定。' +
      (mode === 'manual' ? '请按目录标记手选，并自行撰写交接说明。' : '核对版本后可逐项取消。');
    $('next').value = preview.describe().next;
    page = 1;
    files();
    renderSelection();
  }
  function checkbox(row, checked, caption) {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = checked;
    input.dataset.id = row.id;
    input.addEventListener('change', () => {
      preview.choose(row.id, input.checked);
      renderSelection();
    });
    label.append(input, ' ' + caption);
    return label;
  }
  function files() {
    const results = CreativeSamples.page(sample.images, $('search').value, page);
    const {available, items} = preview.describe();
    page = results.number;
    $('page').textContent = page + ' / ' + results.pages + ' 页 · ' + results.total + ' 项';
    $('previous').disabled = page === 1;
    $('following').disabled = page === results.pages;
    $('files').replaceChildren();
    $('files').scrollTop = 0;
    for (const row of results.rows) {
      const li = document.createElement('li');
      const label = row.title + ' · 第 ' + row.version + ' 版 · ' + row.mark;
      if (available.some(item => item.id === row.id)) {
        li.append(checkbox(row, items.some(item => item.id === row.id), label));
      } else li.textContent = label;
      $('files').append(li);
    }
    $('rules').replaceChildren();
    for (const row of available.filter(row => row.role === '设定')) {
      $('rules').append(checkbox(row, items.some(item => item.id === row.id), '生效设定 · ' + row.title));
    }
  }
  function renderSelection(focus) {
    discardDescription();
    const {items} = preview.describe();
    $('result').replaceChildren();
    $('selection').replaceChildren();
    $('reason').textContent = items.length ? '' : '当前为空。请手选已采用的图片或生效设定。';
    $('confirm').disabled = !items.length || !$('next').value.trim();
    document.querySelectorAll('[data-id]').forEach(input => {
      input.checked = items.some(row => row.id === input.dataset.id);
    });
    for (const [i, row] of items.entries()) {
      const li = document.createElement('li');
      li.append(row.role + ' · ' + row.title + ' · 第 ' + row.version + ' 版', document.createElement('br'));
      for (const [label, step] of [['上移', -1], ['下移', 1], ['取消', 0]]) {
        const button = document.createElement('button');
        button.textContent = label;
        button.setAttribute('aria-label', label + row.title);
        button.disabled = !!step && !items[i + step];
        button.onclick = () => {
          if (step) preview.move(row.id, step);
          else preview.choose(row.id, false);
          renderSelection(step ? i + step : i);
        };
        li.append(button);
      }
      $('selection').append(li);
    }
    if (focus !== undefined) {
      ($('selection').children[Math.min(focus, items.length-1)]?.lastChild || $('clear')).focus();
    }
  }
  $('start').onclick = start;
  $('close').onclick = () => { reset(); $('start').focus(); };
  for (const id of ['project', 'recipient', 'mode', 'linked']) $(id).onchange = reset;
  $('previous').onclick = () => { page--; files(); };
  $('following').onclick = () => { page++; files(); };
  $('search').oninput = () => { page = 1; files(); };
  $('clear').onclick = () => { preview.clear(); renderSelection(); };
  $('next').oninput = () => { preview.setNext($('next').value); renderSelection(); };
  $('confirm').onclick = () => {
    const view = preview.describe();
    if (!preview.current(view) || !view.items.length || !view.next.trim()) return;
    discardDescription();
    if ($('mode').value !== 'manual') {
      try {
        $('description').textContent = CreativeDescription.describe(preview, view);
        $('description').hidden = false;
      } catch (error) {
        $('result').textContent = error.message;
        return;
      }
    }
    measured ??= ((performance.now() - started) / 1000).toFixed(1);
    $('result').textContent = '首次核对用时 ' + measured + ' 秒。本次清单共 ' + view.items.length + ' 项，未发送。';
  };
  window.addEventListener('pagehide', reset);
  window.addEventListener('pageshow', reset);
})();
