import { readFileSync } from 'node:fs';
import { match } from '../../autocan/web/mock_v8.js';

const { answers } = JSON.parse(readFileSync(new URL('../../autocan/web/mock_v8_data.json', import.meta.url), 'utf8'));
const paths = JSON.parse(readFileSync(0, 'utf8'));
console.log(JSON.stringify(Object.fromEntries(paths.map((p) => [p, match(answers, 'GET', p.replace(/^\/api/, '')) !== undefined]))));
