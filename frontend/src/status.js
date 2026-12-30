const fields = { vma: 'entity', news: 'news_entity', notices: 'notices_entity' };

export const sourceId = (config, source) => config?.[fields[source]];

// Preserve punctuation and spacing in saved names. A blank selector row
// is an editor draft and would match every area as an empty substring.
export function areaFilter(values) {
  return Array.isArray(values) ? values.filter((name) => String(name ?? '').trim()) : [];
}

export function sourceFilter(config) {
  return Array.isArray(config?.filter_sources)
    ? config.filter_sources.map((value) => String(value).toLowerCase())
    : [];
}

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
  // With no verified identity, honor the saved filter before falling back to
  // the first content field. Switching chips must never reclassify a sensor.
  if (source !== 'vma' && config.news_entity === config.notices_entity) {
    const allowed = sourceFilter(config);
    const noticesOnly = allowed.includes('notices') && !allowed.includes('news');
    return source !== (noticesOnly ? 'notices' : 'news');
  }
  return false;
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
  if (!Array.isArray(items)) return 'invalid';
  if (!items.length && (state.state === 'on' || Number(state.state) > 0)) return 'invalid';
  return items.length ? 'available' : 'empty';
}

// Local, read-only snapshots. Never send a location or poll a provider from a card.
export class HealthReader {
  #key;
  #stop;
  #lost;
  #cached = new WeakSet();

  // The socket may be ready before HA replaces its cached entity states.
  // A health reply only contains a timestamp, not a fresh list of messages.
  staleStatus(state) {
    if (this.#key?.offline) return 'offline';
    return this.#cached.has(state) ? 'waiting' : null;
  }

  #remember(config, hass) {
    for (const field of Object.values(fields)) {
      const state = hass.states?.[config[field]];
      if (state && typeof state === 'object') this.#cached.add(state);
    }
  }

  reset() {
    this.#stop?.();
    this.#stop = null;
    this.#key = null;
  }

  update(card, previous) {
    if (!card.isConnected || !card.config) return;
    const connection = card.hass?.connection;
    // A detached card may miss the corresponding ready event.
    if (this.#lost !== connection || (!this.#key && connection?.connected === true)) this.#lost = undefined;
    const offline = card.hass?.connected === false || connection?.connected === false || Boolean(this.#lost);
    if (offline) this.#remember(card.config, card.hass);
    else if (previous?.connection && previous.connection !== connection) {
      this.#remember(card.config, previous);
    }
    const ids = !card.hass?.callWS ? [] : [...new Set(Object.values(fields).map((field) => card.config[field])
      .filter((id) => id && card.hass.states?.[id] && card.hass.entities?.[id]?.platform === 'krisinformation'))];
    // The registry can keep an entity id across reloads, edits and replacements.
    // Do not include message contents or counts: normal state updates must not poll.
    const key = JSON.stringify([card.hass?.user?.id, ids.map((id) => [
      id, card.hass.entities[id].config_entry_id, card.hass.entities[id].device_id,
      sensorEnvironment(card.hass.states[id]),
    ])]);
    if (this.#key?.value === key && this.#key.connection === connection && this.#key.offline === offline) return;
    this.reset();
    card._health = {};
    const token = { value: key, connection, offline };
    this.#key = token;
    let timer;
    let request;
    const cancel = () => {
      request = null;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
    const refresh = async () => {
      if (!card.isConnected || this.#key !== token) return;
      cancel();
      if (document.hidden) {
        document.addEventListener('visibilitychange', refresh);
        timer = setTimeout(refresh, 60000);
        return;
      }
      // callWS has no cancellation handle. Retire this particular reply even
      // if the next check uses the same IDs and connection.
      const current = {};
      request = current;
      timer = setTimeout(() => {
        request = null;
        card._health = {};
        timer = setTimeout(refresh, 60000);
      }, 10000);
      try {
        const result = await card.hass.callWS({ type: 'krisinformation/card_health', entity_ids: ids });
        if (request !== current) return;
        card._health = Object.fromEntries(ids.flatMap((id) => {
          const observation = result?.[id];
          const environment = sensorEnvironment(card.hass.states?.[id]);
          if (!observation || (environment && observation.environment !== environment)) return [];
          return [[id, observation]];
        }));
      } catch (error) {
        if (request !== current) return;
        card._health = {};
        if (error?.code === 'unknown_command') return;
      } finally {
        if (request === current) cancel();
      }
      timer = setTimeout(refresh, 60000);
    };
    const disconnected = () => {
      if (this.#key !== token) return;
      this.#lost = connection;
      // Disconnected and ready can both fire before Lit renders again.
      token.offline = true;
      this.#remember(card.config, card.hass);
      card._gestures.clear();
      cancel();
      card._health = {};
    };
    const ready = () => {
      if (this.#key !== token) return;
      this.#lost = undefined;
      card.requestUpdate();
    };
    const listen = connection?.addEventListener && connection?.removeEventListener;
    if (listen) {
      connection.addEventListener('disconnected', disconnected);
      connection.addEventListener('ready', ready);
    }
    this.#stop = () => {
      cancel();
      if (listen) {
        connection.removeEventListener('disconnected', disconnected);
        connection.removeEventListener('ready', ready);
      }
    };
    if (!offline && ids.length) void refresh();
  }
}
