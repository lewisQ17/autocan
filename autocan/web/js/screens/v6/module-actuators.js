// Module tab Actuatoren: tests that switch one part on for a moment (lamp, pump, fan), only from a recipe.
import { html } from '../../lib.js';
import { t } from '../../i18n.js';
import { RecipeList } from './recipe-list.js';

const explain = () => t('Een actuatortest laat de module één onderdeel even aansturen, bv. een lamp, een ventilator of de ABS-pomp. Zo zie of hoor je of het werkt. Het gebeurt alleen bij stilstand, met jouw goedkeuring en een tijdslimiet. Daarna krijgt de module altijd de controle terug.');

export function ActuatorsTab({ mod }) {
  return html`<${RecipeList} mod=${mod} kind="actuator" explain=${explain()} />`;
}
