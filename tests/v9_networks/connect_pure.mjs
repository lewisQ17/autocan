// node tests/v9_networks/connect_pure.mjs : the speed fields of the connect screen, loaded with the stubs of the obdx screens.
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
register(pathToFileURL(path.join(here, 'stubs.mjs')).href);
const { speedOptions, BITRATES, kbit } = await import(pathToFileURL(path.join(here, '../../autocan/web/js/screens/v9/networks_connect.js')).href);
assert.deepEqual(speedOptions({ bitrate: '33333' }), { bitrate: 33333 });
assert.deepEqual(speedOptions({ bitrate: '500000', fd: '5000000' }), { bitrate: 500000, fd: true, data_bitrate: 5000000, isotp_fd: true });
assert.deepEqual(speedOptions({ bitrate: '500000', fd: 'x' }), { bitrate: 500000 });
assert.deepEqual(BITRATES.map(kbit).slice(0, 5), ['33.3', '50', '83.3', '95.2', '125']);
