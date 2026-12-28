import type { Edge, Node } from '@xyflow/react';

export type Layout = {nodes: Node[]; edges: Edge[]};

// Canvas state comes from JSON or immutable React Flow updates. Unknown or
// deeply nested values get a fresh copy instead of guessing equivalence.
function sameShape(a: unknown, b: unknown, depth = 0): boolean {
  if (Object.is(a,b)) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object' || depth > 8) return false;
  const proto = Object.getPrototypeOf(a);
  if (proto !== Object.getPrototypeOf(b) || (proto !== Object.prototype && proto !== Array.prototype)) return false;
  if (Array.isArray(a) && a.length !== (b as unknown[]).length) return false;
  const keys = Object.keys(a);
  if (keys.length !== Object.keys(b).length) return false;
  for (const key of keys) {
    if (!Object.hasOwn(b,key) || !sameShape((a as Record<string,unknown>)[key], (b as Record<string,unknown>)[key], depth+1)) return false;
  }
  return true;
}

// Reopening a saved canvas replaces every object, even if only one folder
// moved. Reuse matching geometry from one adjacent undo step, never its text.
function shareRows<T extends {id: string}>(rows: T[], previous?: T[]): T[] {
  if (!previous || rows === previous) return rows;
  let byId: Map<string,T> | undefined;
  let unchanged = previous.length === rows.length;
  const shared = rows.map((row, index) => {
    const old = previous[index];
    if (old?.id === row.id && sameShape(row, old)) return old;
    unchanged = false;
    if (old?.id === row.id) return row;
    byId ??= new Map(previous.map(item => [item.id,item]));
    const match = byId.get(row.id);
    return match && sameShape(row, match) ? match : row;
  });
  return unchanged ? previous : shared;
}

export function canvasSnapshot(layout: Layout, previous: Layout | undefined, geometry: WeakMap<Node,Node>): Layout {
  const nodes = layout.nodes.map(node => {
    if (node.type !== 'memory') return node;
    const saved = geometry.get(node);
    return saved ?? {...node,data:{}};
  });
  const shared = shareRows(nodes, previous?.nodes);
  for (let i=0; i<shared.length; i++) {
    if (layout.nodes[i].type === 'memory') geometry.set(layout.nodes[i], shared[i]);
  }
  return {nodes:shared, edges:shareRows(layout.edges, previous?.edges)};
}
