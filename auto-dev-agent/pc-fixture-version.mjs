// Native Windows candidate: one read-only operation, no shell or network.
// Takes no user instruction, filename or operation from Slack/Pixel.
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

const revision = 'c3d851e0a37c1334314beea7f86ba7bea693e458';
const expected = '480d04a36b967ee90710b8bfd1a53cc0f3f2ae0ee11c9af23a136b742246708b';
if (process.argv.length !== 2) throw new Error('Unexpected argument');
if (process.platform !== 'win32') throw new Error('Native Windows worker required');
const manifest = await readFile(new URL('../SOURCE_MANIFEST.json', import.meta.url));
const hash = createHash('sha256').update(manifest).digest('hex');
if (hash !== expected) throw new Error('Unexpected source manifest');
process.stdout.write(JSON.stringify({
  fixture:'source-version-v1', revision, manifest_sha256:hash,
  platform:process.platform, node:process.version,
}) + '\n');
