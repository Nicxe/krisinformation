import { KrisinformationAlertCard } from './card.js';
import { KrisinformationAlertCardEditor } from './editor.js';

if (!customElements.get('krisinformation-alert-card')) {
  customElements.define('krisinformation-alert-card', KrisinformationAlertCard);
}

if (!customElements.get('krisinformation-alert-card-editor')) {
  customElements.define('krisinformation-alert-card-editor', KrisinformationAlertCardEditor);
}

window.customCards ??= [];
if (!window.customCards.some((card) => card?.type === 'krisinformation-alert-card')) {
  window.customCards.push({
    type: 'krisinformation-alert-card',
    name: 'Krisinformation Alert Card',
    description: 'Displays VMA, Krisinformation news, and notices in one source-aware feed',
    preview: true,
  });
}
