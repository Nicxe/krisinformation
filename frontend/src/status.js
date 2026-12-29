const fields = { vma: 'entity', news: 'news_entity', notices: 'notices_entity' };

export const sourceId = (config, source) => config?.[fields[source]];

export function sourceStatus(state, source) {
  if (!state) return 'missing';
  if (state.state === 'unknown' || state.state === 'unavailable') return state.state;
  const items = state.attributes?.[source === 'vma' ? 'alerts' : 'items'];
  if (!Array.isArray(items) || items.some((item) =>
    !item || typeof item !== 'object' || Array.isArray(item))) return 'invalid';
  if (!items.length && (state.state === 'on' || Number(state.state) > 0)) return 'invalid';
  return items.length ? 'available' : 'empty';
}

// Local, read-only snapshots. Never send a location or poll a provider from a card.
export class HealthReader {
  #timer;
  #key;
  #unsupported = false;

  reset() {
    clearTimeout(this.#timer);
    this.#key = null;
    this.#unsupported = false;
  }

  update(card) {
    if (!card.isConnected || !card.config || !card.hass?.callWS || this.#unsupported) return;
    const ids = [...new Set(Object.values(fields).map((field) => card.config[field])
      .filter((id) => id && card.hass.states?.[id] && card.hass.entities?.[id]?.platform === 'krisinformation'))];
    const key = JSON.stringify([card.hass.user?.id, ids]);
    if (this.#key?.value === key) return;
    this.reset();
    card._health = {};
    const token = { value: key };
    this.#key = token;
    if (!ids.length) return;
    const refresh = async () => {
      if (!card.isConnected || this.#key !== token) return;
      if (!document.hidden) {
        try {
          const result = await card.hass.callWS({ type: 'krisinformation/card_health', entity_ids: ids });
          if (this.#key !== token) return;
          card._health = result || {};
        } catch (error) {
          if (this.#key !== token) return;
          card._health = {};
          if (error?.code === 'unknown_command') {
            this.#unsupported = true;
            return;
          }
        }
      }
      this.#timer = setTimeout(refresh, 60000);
    };
    void refresh();
  }
}
