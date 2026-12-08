// Read only the metering fields exposed by the installed Agy PowerTools.
import { readFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const plugin = process.argv[2];
const { readDatabase } = await import(pathToFileURL(join(plugin, 'database.mjs')));
const { requestEvents } = await import(pathToFileURL(join(plugin, 'analytics.mjs')));
const paths = JSON.parse(readFileSync(0, 'utf8'));
const result = paths.map(path => {
  const id = basename(path, '.db');
  const db = readDatabase(dirname(dirname(path)), id);
  if (!db) return null;
  return requestEvents(db, id).map(e => [e.id, e.timestampMs, e.projectPath, e.model,
    e.inputTokens, e.outputTokens, e.cacheReadTokens, e.thinkingTokens, e.durationMs, e.status]);
});
process.stdout.write(JSON.stringify(result));
