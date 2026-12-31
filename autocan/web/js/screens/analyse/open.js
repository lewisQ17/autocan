// Opening a recording: the server builds its index once; this waits for it.
import { useState, useEffect } from '../../lib.js';
import { get, post, errText } from '../../api.js';

export const rec = (name, what) => `/api/v8/analyse/rec/${encodeURIComponent(name)}/${what}`;

export function useOpen(name) {
  const [st, setSt] = useState({ name: null, state: 'busy', frames: 0, error: null });
  useEffect(() => {
    if (!name) return undefined;
    let alive = true, timer = null;
    const poll = async (first) => {
      try {
        const r = first ? await post('/api/v8/analyse/open', { name }) : await get(`/api/v8/analyse/open?name=${encodeURIComponent(name)}`);
        if (!alive) return;
        setSt({ ...r, name });
        if (r.state === 'busy') timer = setTimeout(() => poll(false), 700);
      } catch (e) { if (alive) setSt({ name, state: 'error', error: errText(e) }); }
    };
    setSt({ name, state: 'busy', frames: 0, error: null });
    poll(true);
    return () => { alive = false; clearTimeout(timer); };
  }, [name]);
  return st.name === name ? st : { state: 'busy', frames: 0, error: null };
}

/** Load a view whenever `url` changes; keeps the last answer while the next one is under way. */
export function useView(url) {
  const [st, setSt] = useState({ data: null, error: null });
  useEffect(() => {
    if (!url) return undefined;
    let alive = true;
    get(url, { timeout: 120000 }).then((data) => alive && setSt({ data, error: null }), (e) => alive && setSt({ data: null, error: errText(e) }));
    return () => { alive = false; };
  }, [url]);
  return st;
}
