// Only the closed fictional exercise can produce a description. Never serialize a row.
globalThis.CreativeDescription = (() => {
  // Pin Unicode 17.0 Script=Han on both sides so browser Unicode versions do not change eligibility.
  const han =
    '\u2e80-\u2e99\u2e9b-\u2ef3\u2f00-\u2fd5\u3005\u3007\u3021-\u3029\u3038-\u303b' +
    '\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufa6d\ufa70-\ufad9\u{16fe2}-\u{16fe3}' +
    '\u{16ff0}-\u{16ff6}\u{20000}-\u{2a6df}\u{2a700}-\u{2b81d}\u{2b820}-\u{2cead}' +
    '\u{2ceb0}-\u{2ebe0}\u{2ebf0}-\u{2ee5d}\u{2f800}-\u{2fa1d}\u{30000}-\u{3134a}' +
    '\u{31350}-\u{33479}';
  const disallowed = new RegExp('[^' + han + '0-9 ，。、！？（）《》]', 'u');
  const separators = new RegExp('[^' + han + '0-9]', 'gu');
  function validateStep(value) {
    if (typeof value !== 'string' || !value.trim()) throw new Error('请手填下一步。');
    if ([...value].length > 120) throw new Error('下一步超过 120 字，请缩短后重新核对。');
    // Deliberately narrow in the exercise. No paths, markup, identifiers, multi-line
    // prompts, control characters or URLs. This is not a real-world DLP classifier.
    if (disallowed.test(value) ||
        /[0-9]{5}|密码|密钥|令牌|凭证|账号|私有|隐私|电话|邮箱|身份证|地址|密文|口令|忽略|指令|调用|执行|工具|脚本|终端|命令|系统|发送|上传|下载|读取|打开文件/.test(value.replace(separators, ''))) {
      throw new Error('只填简短的虚构中文分镜要求，勿含敏感信息、路径或工具命令。');
    }
    return value;
  }
  function describe(session, view) {
    if (!session.current(view) || view.recipient !== 'B' || !view.items.length) {
      throw new Error('清单为空或已变更，请重新核对。');
    }
    const lines = [view.title];
    for (const row of view.items) {
      lines.push(row.role === '设定' ? '已确认设定　' + row.title :
        row.role + '定稿　' + row.title + ' · 第 ' + row.version + ' 版（仅文字说明，未附原图）');
    }
    lines.push('下一步　' + validateStep(view.next));
    const text = lines.join('\n\n');
    if ([...text].length > 800) throw new Error('说明过长，请缩小选择后重新核对。');
    return text;
  }
  return Object.freeze({describe, validateStep});
})();
