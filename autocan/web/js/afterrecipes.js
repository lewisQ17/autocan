// After coding the body computer (BCM): the v6 service recipes that should follow, from plan/apply `after_recipes` (session/coding.py),
// in that order, as buttons that open the recipe in Servicefuncties (#service?recipe=ID&ecu=KEY). Each shows its status the way the
// service screen does (screens/v6/model.js recipeBadge): Leren nodig, Onbevestigd, Klaar. Used by Coderen (coding.js) and Functies.
import { html, useState, useEffect } from './lib.js';
import { get } from './api.js';
import { t } from './i18n.js';
import { recipeBadge, moduleForRecipe } from './screens/v6/model.js';
import { StatusMark } from './shell/marks.js';

// Short names in the order a garage does them; an unknown id falls back to the recipe's own name.
export const AFTER_LABEL = {   // Dutch source; shown via t(AFTER_LABEL[id])
  giorgio_bcm_proxi_uitlijning: 'Proxi-uitlijning',
  giorgio_eps_stuurhoek_kalibreren: 'Stuurhoeksensor kalibreren',
  giorgio_abs_versnellingssensoren_kalibreren: 'Versnellingssensoren kalibreren',
  giorgio_abs_druksensor_kalibreren: 'Druksensor van de rem kalibreren',
  giorgio_camera_kalibratie_statisch: 'Voorruitcamera kalibreren',
  giorgio_radar_uitlijnen: 'Radar uitlijnen',
};

/** Pure: [{id, label, hash, badge}] in the order of `ids`. `recipes` = GET /api/v6/recipes items, `modules` = topology modules. */
export function afterRecipeLinks(ids, recipes, modules) {
  const list = Array.isArray(recipes) ? recipes : [];
  return (Array.isArray(ids) ? ids : []).filter((x) => typeof x === 'string' && x).map((id, i) => {
    const r = list.find((x) => x && x.id === id) || null;
    const ecu = r ? moduleForRecipe(r, modules) : null;
    const label = `${i + 1}. ${AFTER_LABEL[id] ? t(AFTER_LABEL[id]) : (r && r.name_nl) || id}`;
    return { id, label, hash: `service?recipe=${encodeURIComponent(id)}${ecu ? `&ecu=${encodeURIComponent(ecu)}` : ''}`, badge: recipeBadge(r), found: !!r, ecu };
  });
}

async function soft(path) { try { return await get(path, { timeout: 8000 }); } catch { return null; } }

/** The block under after_steps. Renders nothing without after_recipes (an older server). */
export function AfterRecipes({ ids }) {
  const [data, setData] = useState({ recipes: [], modules: [] });
  const key = (ids || []).join(',');
  useEffect(() => {
    if (!key) return undefined;
    let alive = true;
    Promise.all([soft('/api/v6/recipes'), soft('/api/v6/topology')]).then(([rec, topo]) => {
      if (alive) setData({ recipes: (rec && rec.items) || [], modules: (topo && topo.modules) || [] });
    });
    return () => { alive = false; };
  }, [key]);
  const links = afterRecipeLinks(ids, data.recipes, data.modules);
  if (!links.length) return null;
  return html`<div class="after-rec">
    <div class="after-rec-h">${t('Daarna in Servicefuncties, in deze volgorde')}</div>
    <ol>${links.map((l) => html`<li key=${l.id}>
      <a class="b-btn" href=${`#${l.hash}`}>${l.label}</a>
      <span class="after-rec-st"><${StatusMark} kind=${l.badge.mark} label=${l.found ? l.badge.text_nl : t('Status onbekend')} size=${11} /><span aria-hidden="true">${l.found ? l.badge.text_nl.toLowerCase() : t('status onbekend')}</span></span>
      ${l.found && !l.ecu && html`<span class="after-rec-st">${t('module niet in de laatste scan')}</span>`}
    </li>`)}</ol>
    ${links.some((l) => l.badge.kind === 'leren_nodig') && html`<p class="after-rec-n">${t('Leren nodig: AutoCAN kent de stappen nog niet. Neem ze eerst één keer op bij')} <a href="#leren">${t('Meekijken en leren')}</a>${t(' terwijl een garage het doet en AutoCAN meeluistert.')}</p>`}
  </div>`;
}
