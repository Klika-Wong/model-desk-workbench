import { useEffect, useRef } from 'react';

// The WebEngine host can keep the last detached chat panel alive until it
// opens another one. Drop only its already-unmounted message rows; never
// touch a hidden live page, an editor, the draft store or a StrictMode replay.
export function useTranscriptOutput() {
  const output = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = output.current;
    return () => {
      if (element && !element.isConnected) element.replaceChildren();
    };
  }, []);
  return output;
}
