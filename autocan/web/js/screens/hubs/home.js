// Route "home": Thuis. The details of the last scan (the old Overzicht) are a folded section of Thuis, opened by #home?tab=details.
import { html } from '../../lib.js';
import { Tabbed } from '../tabs.js';
import { HomeScreen } from '../home.js';

const PARTS = { thuis: HomeScreen };
export function HomeHub({ go }) { return html`<${Tabbed} route="home" parts=${PARTS} go=${go} />`; }
