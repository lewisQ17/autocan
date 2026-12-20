// Module tab Identificatie: what the module says about itself (part number, hardware, software, supplier).
import { html, useState } from '../../lib.js';
import { useProps } from '../../shell/props.js';
import { t, tn } from '../../i18n.js';
import { didLabel, identRows, identSummary } from './model.js';
import { api, Sec, ErrorLine, enc } from './common.js';

const explain = () => t('Elke module kan vertellen wie ze is: onderdeelnummer, versie van de hardware en de software, en wie ze gemaakt heeft. Een werkplaats gebruikt dit om te zien of er een update bestaat of om een vervangmodule te bestellen. Het nummer links (bv. 0xF195) is het vakje waar de module die waarde bewaart.');

export function IdentTab({ mod }) {
  const [rows, setRows] = useState(identRows(mod));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState(null);
  const row = rows.find((r) => r.did === sel) || null;

  useProps({
    title: row ? row.name : t('{name}: identificatie', { name: mod.name }),
    subtitle: row ? didLabel(row.did) : mod.short,
    explain_nl: row ? t('{name} van deze module. {extra}', { name: row.name, extra: row.value == null ? t('De module gaf hier geen antwoord op; dat is normaal voor sommige modules.') : t('Zo staat het in de module zelf.') }) : explain(),
    groups: row ? [{ h: t('Waarde'), rows: [[t('Vakje'), didLabel(row.did), { mono: true }], [t('Waarde'), row.value == null ? t('geen antwoord') : String(row.value), { mono: true }]] }]
      : (identSummary(mod.ident).length ? [{ h: t('Samenvatting'), rows: identSummary(mod.ident) }] : []),
  }, [mod.key, sel, rows]);

  const read = async () => {
    setBusy(true); setErr(null);
    try { const r = await api.post(`/api/v6/modules/${enc(mod.key)}/ident/read`, {}); if (r && Array.isArray(r.ident)) setRows(r.ident); } catch (e) { setErr(e); }
    setBusy(false);
  };
  return html`<div class="v6-pane">
    <${Sec} title=${t('Identificatie')} right=${html`<button class="b-btn" disabled=${busy} onClick=${read}>${busy ? t('Lezen…') : t('Opnieuw lezen')}</button>`}><span>${tn('{n} waarde', '{n} waarden', rows.length)}</span></${Sec}>
    <${ErrorLine} err=${err} />
    ${rows.length ? html`<div class="b-scroll"><table class="b-t">
      <thead><tr><th>${t('Vakje')}</th><th>${t('Naam')}</th><th>${t('Waarde')}</th></tr></thead>
      <tbody>${rows.map((r) => html`<tr key=${r.did} class=${sel === r.did ? 'on' : ''} tabindex="0" onClick=${() => setSel(r.did)} onKeyDown=${(e) => { if (e.key === 'Enter') setSel(r.did); }}>
        <td class="m">${didLabel(r.did)}</td><td>${r.name}</td><td class=${r.value == null ? 'd' : 'm'}>${r.value == null ? t('geen antwoord') : String(r.value)}</td></tr>`)}</tbody>
    </table></div>` : html`<div class="b-empty">${t('Nog niets gelezen. Kies')} <b>${t('Opnieuw lezen')}</b>.</div>`}
  </div>`;
}
