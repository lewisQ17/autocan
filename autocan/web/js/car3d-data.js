// Car3D, part 1: the finished car as data. scripts/car3d/ models, paints and lights the car once, on the developer's computer; here two small
// files are fetched and unpacked next to each other (gzip, off the main thread). Nothing is modelled or painted while the user waits.
const url = (name) => new URL(`../assets/${name}`, import.meta.url).href;

async function unpack(res) {
  if (!res.ok) throw new Error(`3D-auto: ${res.status} ${res.url}`);
  const buf = await res.arrayBuffer(), u = new Uint8Array(buf);
  if (u[0] !== 0x1f || u[1] !== 0x8b) return buf;                                // a server that unpacked it already
  return new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
}
function open(buf) {
  const n = new DataView(buf).getUint32(0, true);
  return { head: JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))), buf, base: 4 + n };
}

/** Both downloads, started at once; call early (car3d.js does, while the scripts load) and await the parts later. */
let files = null;
export function loadCarData() {
  if (!files) {
    const get = (name) => fetch(url(name), { credentials: 'same-origin' }).then(unpack).then(open), f = { model: get('car3d-model.bin'), masks: get('car3d-masks.bin') };
    files = f; const again = () => { if (files === f) files = null; };             // a failed download may be tried again; after use the memory is given back
    f.model.catch(again); f.masks.catch(again); Promise.allSettled([f.model, f.masks]).then(() => setTimeout(again, 30000));
  }
  return files;
}
/** Can this browser unpack the files? (Safari 16.4, Chrome 80, Firefox 113 and later) Otherwise the drawing in 2D stays. */
export const canUnpack = () => typeof DecompressionStream === 'function';
