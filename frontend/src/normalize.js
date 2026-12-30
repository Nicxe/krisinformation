import { normalizeLinks } from './links.js';

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function text(value) {
  if (typeof value === 'string') return value;
  return Number.isFinite(value) ? String(value) : '';
}

function timestamp(...values) {
  return values.find((value) => Number.isFinite(value) || (typeof value === 'string' && value.trim())) ?? null;
}

function readableText(value) {
  const content = text(value);
  return content.trim() ? content : '';
}

function areaText(areas) {
  if (!Array.isArray(areas)) return text(areas);
  const names = areas.map((area) => {
    const label = isRecord(area) ? area.areaDesc || area.description || area.Description : area;
    return text(label).trim();
  });
  return [...new Set(names.filter(Boolean))].join(', ');
}

export function normalizeContentItems(items, sourceType, entityId, t) {
  if (!Array.isArray(items)) return [];
  return items.filter(isRecord).map((item) => {
    const area = areaText(item.areas);
    const noticeType = text(item.notice_type);
    return {
      identifier: text(item.identifier) || text(item.content_id),
      revision: text(item.revision),
      severity: 'Unknown',
      event: sourceType === 'news' ? t('news') : [t('notice'), noticeType].filter(Boolean).join(' '),
      area,
      areas: area,
      sent: timestamp(item.updated, item.changed, item.published),
      published: timestamp(item.published, item.changed),
      headline: readableText(item.headline),
      description: readableText(item.preamble) || readableText(item.push_message),
      details: readableText(item.body_text) || readableText(item.mobile_body),
      ...normalizeLinks(item.links, item.web_url),
      source: text(item.sender_name) || 'Krisinformation.se',
      source_type: sourceType,
      _entity_id: entityId,
      _source_icon: contentIcon(sourceType, item),
    };
  }).filter((item) => item.headline || item.details || item.description || item.links.length);
}

function contentIcon(sourceType, item) {
  if (sourceType === 'news') return 'mdi:newspaper-variant-outline';
  const layoutIcon = text(item.layout?.icon).toLowerCase();
  if (layoutIcon.includes('announcement')) return 'mdi:bullhorn-outline';
  if (layoutIcon.includes('warning')) return 'mdi:alert-outline';
  return 'mdi:message-alert-outline';
}

export function normalizeCapAlerts(alerts, language) {
  if (!Array.isArray(alerts)) return [];
  const langPref = text(language).toLowerCase() || 'sv';
  return alerts.filter(isRecord).map((alert) => {
    // Older integrations put the fields directly on the alert, even when
    // an identifier or sender is present.
    const info = pickInfo(alert.info, langPref) || alert;
    const area = areaText(info.area || info.areas);
    const description = text(info.description);
    const instruction = text(info.instruction);
    return {
      severity: text(info.severity) || 'Unknown',
      event: text(info.event),
      area,
      areas: area,
      sent: timestamp(alert.sent, info.sent, info.effective, info.onset),
      published: timestamp(alert.published, alert.sent, info.effective, info.onset),
      headline: text(info.headline),
      description,
      instruction,
      environment: text(alert.environment),
      details: text(info.details),
      identifier: text(alert.identifier),
      revision: text(alert.revision),
      incident_id: text(alert.incident_id),
      ...normalizeLinks(info.links || alert.links, info.web || info.web_url || alert.url),
      source: text(alert.sender) || text(alert.source) || null,
      senderName: text(info.senderName),
      status: text(alert.status),
      msgType: text(alert.msgType),
      expires: text(info.expires) || null,
      urgency: text(info.urgency) || null,
      certainty: text(info.certainty) || null,
    };
  }).filter((item) => item.identifier || item.headline || item.event || item.area || item.details || item.description || item.instruction ||
    item.severity !== 'Unknown' || item.links.length);
}

function pickInfo(info, langPref) {
  if (!Array.isArray(info)) return isRecord(info) ? info : null;
  const entries = info.filter(isRecord);
  for (const candidate of [langPref, langPref.split('-')[0], 'sv-se', 'sv', 'en-us', 'en']) {
    const found = entries.find((entry) => text(entry.language).toLowerCase() === candidate);
    if (found) return found;
  }
  return entries[0];
}
