// Module tab Service: guided service functions (reset, calibrate, adapt) for this module, only from a recipe.
import { html } from '../../lib.js';
import { t } from '../../i18n.js';
import { RecipeList } from './recipe-list.js';

const explain = () => t('Servicefuncties zijn klusjes die een werkplaats met een tablet doet: een onderhoudsteller terugzetten, de parkeerrem openzetten voor nieuwe remblokken, de stuurhoek opnieuw aanleren. AutoCAN begeleidt je stap voor stap en controleert achteraf of het gelukt is.');

export function ServiceTab({ mod }) {
  return html`<${RecipeList} mod=${mod} kind="service" explain=${explain()} />`;
}
