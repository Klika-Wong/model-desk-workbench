import type { ReactNode } from 'react';
function inline(text: string) {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g).map((part, i) => {
    const link = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (link) return <span className="doc-reference" title={link[2]} key={i}>{link[1]}</span>;
    return part.startsWith('`') ? <code key={i}>{part.slice(1, -1)}</code>
      : part.startsWith('**') ? <strong key={i}>{part.slice(2, -2)}</strong> : part;
  });
}
export default function ProjectDocument({ content }: { content: string }) {
  const lines = content.split('\n'), nodes: ReactNode[] = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith('<!--') || !line.trim()) continue;
    if (line.startsWith('```')) {
      const start = i + 1;
      while (++i < lines.length && !lines[i].startsWith('```')) { /* find the closing fence */ }
      nodes.push(<pre key={start}><code>{lines.slice(start, i).join('\n')}</code></pre>);
    } else if (line.startsWith('|')) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith('|')) {
        if (!/^\|[\s:|-]+\|$/.test(lines[i])) rows.push(lines[i].split('|').slice(1, -1).map(s => s.trim()));
        i++;
      }
      i--;
      nodes.push(<div className="document-table" key={i}><table><thead><tr>{rows[0]?.map((s, j) => <th key={j}>{inline(s)}</th>)}</tr></thead><tbody>{rows.slice(1).map((r, j) => <tr key={j}>{r.map((s, k) => <td key={k}>{inline(s)}</td>)}</tr>)}</tbody></table></div>);
    } else if (line.startsWith('### ')) nodes.push(<h4 key={i}>{inline(line.slice(4))}</h4>);
    else if (line.startsWith('## ')) nodes.push(<h3 key={i}>{inline(line.slice(3))}</h3>);
    else if (line.startsWith('# ')) nodes.push(<h2 key={i}>{inline(line.slice(2))}</h2>);
    else nodes.push(<p key={i} className={line.startsWith('- ') ? 'doc-bullet' : undefined}>{inline(line.startsWith('- ') ? '• ' + line.slice(2) : line)}</p>);
  }
  return <article className="project-document select-text">{nodes}</article>;
}
