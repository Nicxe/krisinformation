// Reject input the URL parser would silently repair, including malformed
// schemes, empty credentials, backslashes and embedded control characters.
export function safeLink(value) {
  if (typeof value !== 'string' || !/^https:\/\/[^/\\?#@]+(?:[/?#]|$)/i.test(value) ||
      /[\s\u0000-\u001f\u007f\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || !url.hostname || url.username || url.password) return null;
    return url.href;
  } catch {
    return null;
  }
}

export function normalizeLinks(entries, primary) {
  const links = new Map();
  if (Array.isArray(entries)) {
    for (const entry of entries) {
      const url = safeLink(entry?.url);
      if (!url || links.has(url)) continue;
      const label = typeof entry.text === 'string' ? entry.text.trim() : '';
      links.set(url, { url, text: label || url });
    }
  }
  const url = safeLink(primary);
  if (url && !links.has(url)) links.set(url, { url, text: url });
  const result = [...links.values()];
  return { links: result, url: url || result[0]?.url || null };
}
