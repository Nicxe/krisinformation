// Only dashboard configuration can request an action. Source fields never enter
// service names, service data, targets, navigation paths or confirmation text.
const record = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const nonempty = (value) => typeof value === 'string' && value.trim().length > 0;
const identifier = /^[a-z0-9_]+\.[a-z0-9_]+$/;
const entityId = /^[a-z0-9]+(?:_[a-z0-9]+)*\.[a-z0-9]+(?:_[a-z0-9]+)*$/;
const targetKeys = ['entity_id', 'device_id', 'area_id', 'floor_id', 'label_id'];

function requireValid(value) {
  if (!value) throw new TypeError('Invalid dashboard action');
}

function validateTarget(target, legacyData = false) {
  requireValid(record(target) && Object.keys(target).length > 0);
  for (const [key, value] of Object.entries(target)) {
    // Core splits and trims scalar legacy IDs, but only lowercases list
    // entries. Check every ID without modifying the saved or sent payload.
    const legacyEntity = legacyData && key === 'entity_id';
    const ids = legacyEntity && typeof value === 'string'
      ? value.split(',').map((part) => part.trim())
      : Array.isArray(value) ? value : [value];
    if (key === 'entity_id' && value === 'all') {
      requireValid(Object.keys(target).length === 1);
      continue;
    }
    requireValid(targetKeys.includes(key) && ids.length && ids.every((id) =>
      nonempty(id) && id === id.trim() &&
      (key !== 'entity_id' || entityId.test(legacyEntity ? id.toLowerCase() : id))
    ));
  }
}

export function confirmByDefault(action) {
  // 2.6.0 ignored perform-action and required service for call-service.
  return action?.action === 'perform-action' ||
    (action?.action === 'call-service' && action.service === undefined && nonempty(action.perform_action));
}

function confirmAction(action, user, label) {
  const confirm = action.confirmation;
  if (confirm === undefined) return !confirmByDefault(action) || window.confirm(label) === true;
  if (confirm === false) return true;
  if (confirm === true) return window.confirm(label) === true;
  requireValid(record(confirm) && Object.keys(confirm).every((key) =>
    ['text', 'title', 'exemptions'].includes(key)
  ));
  for (const key of ['text', 'title']) {
    if (key in confirm) requireValid(nonempty(confirm[key]));
  }
  if ('exemptions' in confirm) {
    requireValid(Array.isArray(confirm.exemptions) &&
      confirm.exemptions.every((item) => record(item) && nonempty(item.user)));
    if (confirm.exemptions.some((item) => item.user === user?.id)) return true;
  }
  return window.confirm([confirm.title, confirm.text || label].filter(Boolean).join('\n\n')) === true;
}

function serviceCall(hass, action) {
  requireValid(Object.keys(action).every((key) => [
    'action', 'confirmation', 'perform_action', 'service', 'data', 'service_data', 'target',
  ].includes(key)));
  const name = action.perform_action ?? action.service;
  requireValid(typeof hass.callService === 'function' && nonempty(name) && identifier.test(name));
  if ('perform_action' in action && 'service' in action) {
    requireValid(action.perform_action === action.service);
  }
  const [domain, service] = name.split('.');
  const data = action.data ?? action.service_data ?? {};
  requireValid(record(data));
  if ('data' in action) requireValid(record(action.data) && !('service_data' in action));
  if ('service_data' in action) requireValid(record(action.service_data));
  // HA's editor can write target: {} when there is no separate destination.
  if ('target' in action) requireValid(record(action.target));
  const target = action.target && Object.keys(action.target).length ? action.target : undefined;
  const description = hass.services?.[domain]?.[service];
  const embedded = Object.fromEntries(Object.entries(data).filter(([key]) => targetKeys.includes(key)));
  const destinations = Object.keys(embedded);
  if ('target' in action && !target) {
    requireValid(Object.getPrototypeOf(action.target) === Object.prototype &&
      record(description) && !description.target);
    if (destinations.length) {
      // Some services (e.g. homeassistant.update_entity) require concrete
      // entity IDs in data instead of a target. Validate the IDs below.
      requireValid(action.action === 'perform-action' && 'data' in action &&
        !('target' in description) && description.fields?.entity_id?.required === true &&
        destinations.length === 1 && destinations[0] === 'entity_id' && embedded.entity_id !== 'all');
    }
  }
  if (target) {
    validateTarget(target);
    // Merging two destinations can silently replace a narrower target.
    requireValid(destinations.length === 0);
  } else if (destinations.length) {
    validateTarget(embedded, action.action === 'call-service' && 'service_data' in action);
  } else {
    requireValid(record(description) && !description.target);
  }
  if (!description?.target) {
    for (const key of targetKeys) {
      if (description?.fields?.[key]?.required) requireValid(target?.[key] ?? embedded[key]);
    }
  }
  return () => hass.callService(domain, service, data, target);
}

function localPath(value) {
  return nonempty(value) && /^\/(?!\/)/.test(value) && !/[\\\u0000-\u001f]/.test(value) &&
    new URL(value, window.location.href).origin === window.location.origin;
}

export async function performAction(card, action, entityId, label) {
  requireValid(record(action));
  let run;
  switch (action.action) {
    case 'none':
      return;
    case 'call-service':
    case 'perform-action':
      run = serviceCall(card.hass, action);
      break;
    case 'more-info': {
      const entity = action.entity ?? entityId;
      requireValid(nonempty(entity) && identifier.test(entity));
      run = () => card.dispatchEvent(new CustomEvent('hass-more-info', {
        bubbles: true, composed: true, detail: { entityId: entity },
      }));
      break;
    }
    case 'navigate': {
      const path = action.navigation_path;
      const fragment = nonempty(path) && path.startsWith('#') && nonempty(path.slice(1)) &&
        !/[\\\u0000-\u001f\u007f]/.test(path);
      requireValid(fragment || localPath(path));
      requireValid(!('navigation_replace' in action) || typeof action.navigation_replace === 'boolean');
      run = () => {
        const replace = action.navigation_replace === true;
        if (!card.dispatchEvent(new CustomEvent('hass-navigate', {
          bubbles: true, composed: true, cancelable: true, detail: { path, replace },
        }))) return;
        history[replace ? 'replaceState' : 'pushState'](null, '', path);
        card.dispatchEvent(new Event('location-changed', { bubbles: true, composed: true }));
      };
      break;
    }
    case 'url': {
      const url = action.url_path;
      if (!localPath(url)) {
        requireValid(nonempty(url) && /^https?:\/\//i.test(url) && !/[\\\u0000-\u001f]/.test(url));
        const parsed = new URL(url);
        requireValid(!parsed.username && !parsed.password);
      }
      run = () => { window.open(url, '_blank', 'noopener,noreferrer'); };
      break;
    }
    default:
      throw new TypeError('Unsupported dashboard action');
  }
  const name = action.perform_action || action.service || action.action;
  if (!confirmAction(action, card.hass?.user, label + ' ' + name + '?')) return;
  await run();
}
