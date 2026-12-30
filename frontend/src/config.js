// Read saved aliases before applying defaults. Never modify the dashboard object.
export function migrateConfig(config) {
  const next = { ...config };
  for (const [legacy, current] of [['show_areas', 'show_area'], ['show_description', 'show_details']]) {
    if (next[current] === undefined && next[legacy] !== undefined) next[current] = next[legacy];
  }
  return next;
}

function sourceField(entry, attributes) {
  const alerts = Array.isArray(attributes?.alerts);
  const items = Array.isArray(attributes?.items);
  if (alerts === items) return null;
  if (alerts) return entry.translation_key ? null : 'entity';
  if (entry.translation_key === 'news') return 'news_entity';
  if (entry.translation_key === 'notices') return 'notices_entity';

  // Older registries may omit translation keys. An empty list or a renamed
  // sensor ID cannot distinguish the two feeds.
  const item = attributes.items[0];
  if (!item || typeof item !== 'object') return null;
  const news = 'published' in item || 'sender_name' in item;
  const notice = 'notice_type' in item || 'is_smhi_weather_warning' in item;
  if (news === notice) return null;
  return news ? 'news_entity' : 'notices_entity';
}

export function selectEntities(hass, entities, entitiesFallback) {
  const empty = { entity: '', news_entity: '', notices_entity: '' };
  const selected = { ...empty };
  const lists = [entities, entitiesFallback].filter(Array.isArray);
  const ids = new Set(lists.length ? lists.flat() : Object.keys(hass?.states || {}));
  const owners = new Set();
  for (const id of ids) {
    if (typeof id !== 'string' || !id.startsWith('sensor.')) continue;
    const entry = hass?.entities?.[id];
    if (entry?.platform !== 'krisinformation' || entry.hidden || entry.disabled_by) continue;
    // VMA and content use separate devices under one config entry. Account
    // for other locations even when a temporarily unavailable feed has no data.
    const device = hass.devices?.[entry.device_id];
    const entries = [
      entry.config_entry_id, device?.config_entry_id,
      ...(Array.isArray(device?.config_entries) ? device.config_entries : []),
    ].filter((value) => typeof value === 'string' && value.length);
    if (!entries.length) owners.add(`device:${entry.device_id || id}`);
    for (const owner of entries) owners.add(`entry:${owner}`);
    if (owners.size > 1) return empty;

    const field = sourceField(entry, hass.states?.[id]?.attributes);
    if (!field) continue;
    if (selected[field]) return empty;
    selected[field] = id;
  }
  return selected;
}
