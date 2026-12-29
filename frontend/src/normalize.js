export function normalizeContentItems(items, sourceType, entityId, t) {
  if (!Array.isArray(items)) return [];
  return items.map((item) => {
    const areas = Array.isArray(item?.areas) ? item.areas : [];
    const area = joinUnique(areas.map((entry) => entry?.description || entry?.Description)).join(', ');
    const links = Array.isArray(item?.links) ? item.links : [];
    const linkText = links
      .filter((link) => link?.url)
      .map((link) => `[${link.text || link.url}](${link.url})`)
      .join('\n');
    const body = item?.body_text || item?.mobile_body || '';
    const details = [body, linkText].filter(Boolean).join('\n\n');
    const isNews = sourceType === 'news';
    const noticeType = item?.notice_type != null ? ` ${item.notice_type}` : '';
    return {
      identifier: item?.identifier || String(item?.content_id || ''),
      severity: 'Unknown',
      event: isNews ? t('news') : `${t('notice')}${noticeType}`,
      area,
      areas: area,
      sent: item?.updated || item?.changed || item?.published || null,
      published: item?.published || item?.changed || null,
      headline: item?.headline || '',
      description: item?.preamble || item?.push_message || '',
      details,
      url: item?.web_url || links.find((link) => link?.url)?.url || null,
      source: item?.sender_name || 'Krisinformation.se',
      source_type: sourceType,
      _entity_id: entityId,
      _source_icon: contentIcon(sourceType, item),
    };
  }).filter((item) => item.identifier || item.headline || item.details);
}

function contentIcon(sourceType, item) {
  if (sourceType === 'news') return 'mdi:newspaper-variant-outline';
  const layoutIcon = String(item?.layout?.icon || '').toLowerCase();
  if (layoutIcon.includes('announcement')) return 'mdi:bullhorn-outline';
  if (layoutIcon.includes('warning')) return 'mdi:alert-outline';
  return 'mdi:message-alert-outline';
}

// Normalize alerts coming from CAP-like structure to the card's expected shape
export function normalizeCapAlerts(alerts, language) {
  if (!Array.isArray(alerts)) return [];
  const langPref = (language || 'sv').toLowerCase();
  return alerts
    .map((a) => {
      // If it's already in the expected shape (legacy), keep as-is with a small area normalization
      if (!isCapAlert(a)) {
        const area = a.area || a.areas || '';
        return { ...a, area, areas: area };
      }

      const info = pickInfo(a.info, langPref);
      const areaList = Array.isArray(info?.area) ? info.area : [];
      const areaNames = joinUnique(areaList.map((x) => stringOrEmpty(x?.areaDesc)));
      const areaStr = areaNames.join(', ');
      const headline = stringOrEmpty(info?.headline);
      const description = stringOrEmpty(info?.description);
      const instruction = stringOrEmpty(info?.instruction);
      const detailsParts = [];
      if (description) detailsParts.push(description);
      if (instruction) detailsParts.push(instruction);
      if (info?.web) detailsParts.push(String(info.web));

      return {
        // primary fields used by the card
        severity: stringOrEmpty(info?.severity) || 'Unknown',
        event: stringOrEmpty(info?.event),
        area: areaStr,
        areas: areaStr,
        sent: a.sent || info?.sent || info?.effective || info?.onset || null,
        published: a.sent || info?.effective || info?.onset || null,
        headline,
        description,
        details: detailsParts.join('\n\n'),
        // optional extras preserved for future use
        identifier: a.identifier,
        url: info?.web || null,
        source: a.sender || null,
        expires: info?.expires || null,
        urgency: info?.urgency || null,
        certainty: info?.certainty || null,
      };
    })
    .filter((x) => x && (x.severity || x.event || x.area || x.details || x.description));
}

function isCapAlert(a) {
  if (!a || typeof a !== 'object') return false;
  // Heuristic: CAP alert objects have top-level fields like 'identifier', 'sender', 'msgType', and nested 'info'
  return !!(a.info || a.msgType || a.sender || a.identifier);
}

function pickInfo(info, langPref) {
  if (!info) return {};
  if (Array.isArray(info)) {
    const lp = String(langPref || '').toLowerCase();
    const candidates = [lp, lp.split('-')[0], 'sv-se', 'sv', 'en-us', 'en'];
    for (const c of candidates) {
      const found = info.find((i) => String(i?.language || '').toLowerCase() === c);
      if (found) return found;
    }
    return info[0] || {};
  }
  return info || {};
}

function stringOrEmpty(v) {
  return v == null ? '' : String(v);
}

function joinUnique(list) {
  const set = new Set();
  for (const item of list || []) {
    const s = stringOrEmpty(item).trim();
    if (s) set.add(s);
  }
  return Array.from(set);
}
