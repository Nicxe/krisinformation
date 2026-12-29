const fields = { vma: 'entity', news: 'news_entity', notices: 'notices_entity' };

export const sourceId = (config, source) => config?.[fields[source]];

export function wrongSensor(hass, config, source) {
  const id = sourceId(config, source);
  if (!id) return false;
  const entry = hass?.entities?.[id];
  if (entry?.platform === 'krisinformation') {
    if (['news', 'notices'].includes(entry.translation_key)) {
      return source !== entry.translation_key;
    }
    const data = hass?.states?.[id]?.attributes;
    if (Array.isArray(data?.alerts) && !Array.isArray(data?.items)) return source !== 'vma';
    if (source === 'vma' && Array.isArray(data?.items) && !Array.isArray(data?.alerts)) return true;
  }
  // Older registries may omit translation keys. Keep the first content slot
  // when both slots refer to the same entity, without guessing from its name.
  return source === 'notices' && id === config.news_entity;
}

export function wrongFields(hass, config) {
  return Object.keys(fields).filter((source) => wrongSensor(hass, config, source))
    .map((source) => fields[source]);
}

export function sensorEnvironment(state) {
  if (!state || ['unavailable', 'unknown'].includes(state.state)) return undefined;
  const value = state.attributes?.environment;
  return ['production', 'test'].includes(value) ? value : undefined;
}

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

  reset() {
    clearTimeout(this.#timer);
    this.#key = null;
  }

  update(card) {
    if (!card.isConnected || !card.config) return;
    const ids = !card.hass?.callWS ? [] : [...new Set(Object.values(fields).map((field) => card.config[field])
      .filter((id) => id && card.hass.states?.[id] && card.hass.entities?.[id]?.platform === 'krisinformation'))];
    // The registry can keep an entity id across reloads, edits and replacements.
    // Do not include message contents or counts: normal state updates must not poll.
    const key = JSON.stringify([card.hass?.user?.id, ids.map((id) => [
      id, card.hass.entities[id].config_entry_id, card.hass.entities[id].device_id,
      sensorEnvironment(card.hass.states[id]),
    ])]);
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
          card._health = Object.fromEntries(ids.flatMap((id) => {
            const observation = result?.[id];
            const current = sensorEnvironment(card.hass.states?.[id]);
            if (!observation || (current && observation.environment !== current)) return [];
            return [[id, observation]];
          }));
        } catch (error) {
          if (this.#key !== token) return;
          card._health = {};
          if (error?.code === 'unknown_command') return;
        }
      }
      this.#timer = setTimeout(refresh, 60000);
    };
    void refresh();
  }
}
