import { useSyncExternalStore } from 'react';

const profiles = {
  balanced: { multiplier: 1, overscan: 6, virtualAbove: 100 },
  economy: { multiplier: 2, overscan: 3, virtualAbove: 70 },
  constrained: { multiplier: 4, overscan: 1, virtualAbove: 40 },
};
let active = profiles.balanced;
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
export function applyResourcePolicy({profile}: {profile: string}) {
  if (!Object.prototype.hasOwnProperty.call(profiles,profile)) return;
  const next = profiles[profile as keyof typeof profiles];
  if (active === next) return;
  active = next;
  listeners.forEach(listener => listener());
}
export const resourcePolicy = () => active;
export const useResourcePolicy = () => useSyncExternalStore(subscribe, resourcePolicy, resourcePolicy);
