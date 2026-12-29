// A classic script so the exercise also works directly from a local file on macOS.
globalThis.CreativeSamples = (() => {
  const projects = [
    ['《潮汐来信》第三集', '灯塔', '灯塔只在日落后亮起。', '为夜景列出六个分镜。'],
    ['《归航日记》第四集', '栈桥', '栈桥上的钟停在午夜。', '为渡船靠岸列出六个分镜。'],
  ];

  function sample(project) {
    if (project !== 0 && project !== 1) throw new Error('请选择虚构项目');
    const [title, scene, rule, next] = projects[project];
    // The order is newest first. Deliberately keep the costume off page one.
    const images = Array.from({length: 51}, (_, i) => ({
      id: 'draft-' + i, title: '构图练习 ' + (51 - i), version: 1,
      role: '构图', mark: '未标记', markRevision: 0, identity: 'study-' + i,
    }));
    images[0] = {id: 'alternative', title: '黄雨衣', version: 3, role: '服装',
      mark: '备选', markRevision: 1, identity: 'yellow'};
    images[1] = {id: 'scene', title: scene, version: 1, role: '场景',
      mark: '已采用', markRevision: 2, identity: 'place-' + project};
    images[2].mark = '废弃';
    images[50] = {id: 'coat', title: '红外套', version: 2, role: '服装',
      mark: '已采用', markRevision: 1, identity: 'red-' + project};
    const settings = [
      {id: 'rule', title: rule, version: 2, stage: 'active', evidence: true, auto: true},
      {id: 'proposal', stage: 'candidate'},
      {id: 'personal', stage: 'active', private: true},
      {id: 'stale', stage: 'needs_review'},
    ];
    const task = {id: 'sample-' + project, revision: 3};
    for (const row of [...images, ...settings]) {
      row.project = project;
      row.task = task.id;
      row.purpose = '分镜';
      row.share = row.id === 'personal' ? [] : ['B'];
      row.read = !row.private;
      row.valid = true;
      if (row.mark === '已采用') {
        row.adoptedIdentity = row.identity;
        row.auto = true;
      }
    }
    return {project, title, scene, next, images, settings, task};
  }

  function page(images, search, pageNumber) {
    const query = search.trim();
    const results = images.filter(row => (row.title + ' ' + row.mark).includes(query));
    const pages = Math.max(1, Math.ceil(results.length / 50));
    const number = Math.min(pages, Math.max(1, pageNumber));
    return {number, pages, total: results.length, rows: results.slice((number-1)*50, number*50)};
  }
  return Object.freeze({sample, page});
})();
