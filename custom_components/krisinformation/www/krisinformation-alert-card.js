/*
 * Krisinformation Alert Card
 * @license MIT (c) 2025 Niklas V
 */

// Använd HA:s inbyggda Lit om tillgängligt, annars fallback till CDN
const getLit = async () => {
  // Home Assistant 2023.4+ exponerar Lit globalt
  if (window.LitElement && window.litHtml) {
    return {
      LitElement: window.LitElement,
      html: window.litHtml.html,
      css: window.litHtml.css,
    };
  }
  // Fallback för äldre HA-versioner eller fristående testning
  return import('https://unpkg.com/lit@3.1.0?module');
};

const { LitElement, html, css } = await getLit();

class KrisinformationAlertCard extends LitElement {
  static properties = {
    hass: {},
    config: {},
    _expanded: {},
    _activeSource: {},
  };

  static styles = css`
    :host {
      /* Strength of the severity-tinted background when enabled (used in color-mix) */
      --kris-alert-bg-strong: 22%;
      --kris-alert-bg-soft: 12%;
      /* Optical vertical adjustment for the title in compact (1-row) mode */
      --kris-alert-compact-title-offset: 2px;
      /* Outer horizontal padding for the list (set to 0 to align with other cards) */
      --kris-alert-outer-padding: 0px;
      /* Consistent separation between consecutive information items */
      --kris-alert-item-gap: 8px;
      display: block;
    }

    ha-card {
      /* Keep the container tight so stacking multiple transparent cards doesn't show "gaps" */
      padding: 0;
      background: transparent;
      box-shadow: none;
      border: none;
      --ha-card-background: transparent;
      --ha-card-border-width: 0;
      --ha-card-border-color: transparent;
    }
    .alerts {
      display: flex;
      flex-direction: column;
      gap: var(--kris-alert-item-gap, 8px);
      /* No vertical padding: otherwise it becomes visible whitespace between stacked cards */
      padding: 0 var(--kris-alert-outer-padding, 0px);
    }
    /* Group wrappers otherwise bypass the flex gap between individual items. */
    .area-group > .alert + .alert {
      margin-top: var(--kris-alert-item-gap, 8px);
    }
    .source-filter {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding: 0 0 10px;
      scrollbar-width: none;
    }
    .source-filter::-webkit-scrollbar { display: none; }
    .source-chip {
      appearance: none;
      border: 1px solid var(--divider-color);
      border-radius: 999px;
      background: color-mix(in srgb, var(--card-background-color) 92%, var(--primary-color));
      color: var(--secondary-text-color);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 7px;
      min-height: 32px;
      padding: 5px 11px;
      font: inherit;
      font-size: 0.82rem;
      font-weight: 600;
      letter-spacing: 0.015em;
      white-space: nowrap;
      transition: border-color 140ms ease, background 140ms ease, color 140ms ease, transform 140ms ease;
    }
    .source-chip:hover { transform: translateY(-1px); }
    .source-chip:focus-visible {
      outline: 2px solid var(--primary-color);
      outline-offset: 2px;
    }
    .source-chip.active {
      border-color: color-mix(in srgb, var(--primary-color) 65%, var(--divider-color));
      background: color-mix(in srgb, var(--primary-color) 14%, var(--card-background-color));
      color: var(--primary-text-color);
    }
    .source-count {
      min-width: 1.35em;
      padding: 1px 5px;
      border-radius: 999px;
      background: color-mix(in srgb, currentColor 10%, transparent);
      text-align: center;
      font-variant-numeric: tabular-nums;
    }
    .alert {
      display: grid;
      grid-template-columns: auto 1fr;
      gap: 12px;
      align-items: start;
      padding: 12px;
      border-radius: var(--kris-alert-border-radius, 8px);
      border: 1px solid var(--divider-color);
      background: var(--card-background-color);
      position: relative;
    }
    /* Compact (single-line) layout: vertically center the whole row */
    .alert.compact {
      align-items: center;
    }

    /* Optional severity-tinted background (keeps normal card background as base) */
    .alert.bg-severity {
      background: linear-gradient(
          90deg,
          color-mix(in srgb, var(--kris-accent) var(--kris-alert-bg-strong, 22%), var(--card-background-color)) 0%,
          color-mix(in srgb, var(--kris-accent) var(--kris-alert-bg-soft, 12%), var(--card-background-color)) 55%,
          var(--card-background-color) 100%
        );
    }
    .alert::before {
      content: '';
      position: absolute;
      left: 0;
      top: 0;
      bottom: 0;
      width: 4px;
      border-top-left-radius: inherit;
      border-bottom-left-radius: inherit;
      background: var(--kris-accent, var(--primary-color));
    }
    .alert.sev-minor { --kris-accent: var(--kris-alert-yellow, #f1c40f); }
    .alert.sev-moderate { --kris-accent: var(--kris-alert-orange, #e67e22); }
    .alert.sev-severe { --kris-accent: var(--kris-alert-red, var(--error-color, #e74c3c)); }
    .alert.sev-extreme { --kris-accent: var(--kris-alert-red, var(--error-color, #e74c3c)); }
    .alert.sev-unknown { --kris-accent: var(--primary-color); }
    .alert.source-news { --kris-accent: var(--kris-news-accent, #168aad); }
    .alert.source-notices { --kris-accent: var(--kris-notice-accent, #d39b00); }

    .icon {
      width: 32px;
      height: 32px;
      margin-inline-start: 4px;
      margin-top: 2px;
      color: var(--kris-icon-color, var(--primary-color));
    }
    .icon-col {
      display: flex;
      align-items: flex-start;
    }
    .icon-col.compact {
      align-items: center;
    }
    .content {
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }
    .content {
      align-self: stretch;
    }
    /* In compact layout, don't stretch the content; let the grid center it precisely */
    .content.compact {
      align-self: center;
    }
    .title {
      display: flex;
      gap: 8px;
      align-items: center;
      min-width: 0;
    }
    .headline {
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      flex: 1 1 auto;
      min-width: 0;
    }
    .source-badge {
      flex: 0 0 auto;
      border: 1px solid color-mix(in srgb, var(--kris-accent) 42%, var(--divider-color));
      border-radius: 999px;
      color: color-mix(in srgb, var(--kris-accent) 78%, var(--primary-text-color));
      font-size: 0.68rem;
      font-weight: 700;
      letter-spacing: 0.07em;
      line-height: 1;
      padding: 4px 7px 3px;
      text-transform: uppercase;
    }
    /* In compact mode, apply a tiny optical offset so the text looks centered */
    .headline.compact {
      transform: translateY(var(--kris-alert-compact-title-offset, 2px));
      line-height: 1;
    }
    .meta {
      color: var(--secondary-text-color);
      font-size: 0.9em;
      display: flex;
      flex-wrap: wrap;
      gap: 8px 12px;
    }
    .details { margin-top: 6px; }
    .details-toggle {
      color: var(--primary-color);
      cursor: pointer;
      user-select: none;
      font-size: 0.95em;
    }
    .toggle-col {
      display: flex;
      justify-content: flex-end;
      align-items: center;
      margin-left: auto;
    }
    .toggle-col.compact {
      align-items: center;
    }
    /* Compact toggle when placed in the right column (prevents it from consuming an extra line) */
    .details-toggle.compact {
      margin: 0;
      font-size: 0.9em;
      white-space: nowrap;
    }
    .empty {
      color: var(--secondary-text-color);
      padding: 8px var(--kris-alert-outer-padding, 0px);
    }

    @media (max-width: 480px) {
      .alert { gap: 9px; padding: 11px 10px; }
      .icon { width: 28px; height: 28px; }
      .source-filter { margin-inline: -2px; padding-inline: 2px; }
      .source-chip { min-height: 30px; padding: 4px 9px; }
    }
  `;

  setConfig(config) {
    if (!config?.entity && !config?.news_entity && !config?.notices_entity) {
      throw new Error('You must specify at least one Krisinformation entity.');
    }
    const normalized = this._normalizeConfig(config);
    this.config = normalized;
    this._expanded = {};
    this._activeSource = 'all';
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    // Rensa timers för att undvika minnesläckor
    clearTimeout(this._holdTimer);
    clearTimeout(this._tapTimer);
  }

  getCardSize() {
    const header = this._showHeader() ? 1 : 0;
    const sourceFilter = this._showSourceFilter() ? 1 : 0;

    // Important: HA may call getCardSize() before hass is injected.
    // If we return 0 here, Lovelace can drop the card entirely from the editor UI.
    if (!this.hass) return header + sourceFilter + 1;

    const alerts = this._visibleAlerts();
    const count = Array.isArray(alerts) ? alerts.length : 0;

    // When empty (including in editor), reserve at least one row for the empty state.
    return header + sourceFilter + (count > 0 ? count : 1);
  }

  /**
   * Sections (grid) view support.
   * Home Assistant uses this to determine the default/min size and to enable the UI "Layout" tab resizing.
   * Each section is 12 columns wide.
   */
  getGridOptions() {
    // Provide only column sizing. Avoid returning `rows` here so Sections can auto-size height
    // based on content (prevents fixed-height behavior and overlap issues when expanding).
    return {
      columns: 12,
      min_columns: 1,
      max_columns: 12,
      // In edit mode + empty state, HA Sections can collapse cards to 0 height unless a min is provided.
      // This keeps the card selectable/movable even when there is no data.
      min_rows: 1,
    };
  }

  _alerts() {
    if (!this.hass || !this.config) return [];
    const combined = [];
    if (this.config.entity) {
      const stateObj = this.hass.states?.[this.config.entity];
      const raw = stateObj ? stateObj.attributes?.alerts || [] : [];
      combined.push(...this._normalizeCapAlerts(Array.isArray(raw) ? raw : []).map((item) => ({
        ...item,
        source_type: 'vma',
        _entity_id: this.config.entity,
      })));
    }
    if (this.config.news_entity) {
      const stateObj = this.hass.states?.[this.config.news_entity];
      const raw = stateObj ? stateObj.attributes?.items || [] : [];
      combined.push(...this._normalizeContentItems(raw, 'news', this.config.news_entity));
    }
    if (this.config.notices_entity) {
      const stateObj = this.hass.states?.[this.config.notices_entity];
      const raw = stateObj ? stateObj.attributes?.items || [] : [];
      combined.push(...this._normalizeContentItems(raw, 'notices', this.config.notices_entity));
    }
    return combined;
  }

  _normalizeContentItems(items, sourceType, entityId) {
    if (!Array.isArray(items)) return [];
    return items.map((item) => {
      const areas = Array.isArray(item?.areas) ? item.areas : [];
      const area = this._joinUnique(areas.map((entry) => entry?.description || entry?.Description)).join(', ');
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
        event: isNews ? this._t('news') : `${this._t('notice')}${noticeType}`,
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
        _source_icon: this._contentIcon(sourceType, item),
      };
    }).filter((item) => item.identifier || item.headline || item.details);
  }

  _contentIcon(sourceType, item) {
    if (sourceType === 'news') return 'mdi:newspaper-variant-outline';
    const layoutIcon = String(item?.layout?.icon || '').toLowerCase();
    if (layoutIcon.includes('announcement')) return 'mdi:bullhorn-outline';
    if (layoutIcon.includes('warning')) return 'mdi:alert-outline';
    return 'mdi:message-alert-outline';
  }

  _configuredSources() {
    const sources = [];
    if (this.config?.entity) sources.push('vma');
    if (this.config?.news_entity) sources.push('news');
    if (this.config?.notices_entity) sources.push('notices');
    return sources;
  }

  _showSourceFilter() {
    return this.config?.show_source_filter !== false && this._configuredSources().length > 1;
  }

  _visibleAlerts() {
    const alerts = this._alerts();
    if (!Array.isArray(alerts)) return [];
    const cfg = this.config || {};
    const filterSev = (cfg.filter_severities || []).map((s) => String(s).toLowerCase());
    const filterAreas = (cfg.filter_areas || []).map((s) => String(s).toLowerCase());
    const filterSources = (cfg.filter_sources || []).map((s) => String(s).toLowerCase());

    const filtered = alerts.filter((a) => {
      const sev = String(a.severity || '').toLowerCase();
      const area = String(a.area || a.areas || '').toLowerCase();
      const source = String(a.source_type || 'vma').toLowerCase();
      const sevOk = filterSev.length === 0 || filterSev.includes(sev);
      const areaOk = filterAreas.length === 0 || filterAreas.some((x) => area.includes(x));
      const sourceOk = filterSources.length === 0 || filterSources.includes(source);
      const activeOk = !this._activeSource || this._activeSource === 'all' || this._activeSource === source;
      return sevOk && areaOk && sourceOk && activeOk;
    });

    const sorted = [...filtered].sort((a, b) => {
      const order = cfg.sort_order || 'time_desc';
      if (order === 'severity_then_time') {
        const as = this._severityRank(a);
        const bs = this._severityRank(b);
        if (as !== bs) return bs - as; // higher first
      } else if (order === 'type_then_time') {
        const ae = String(a.event || '').toLowerCase();
        const be = String(b.event || '').toLowerCase();
        if (ae !== be) return ae.localeCompare(be);
      }
      const at = new Date(a.sent || a.updated || a.changed || a.published || 0).getTime();
      const bt = new Date(b.sent || b.updated || b.changed || b.published || 0).getTime();
      return bt - at;
    });

    const max = Number(cfg.max_items || 0);
    return max > 0 ? sorted.slice(0, max) : sorted;
  }

  _severityRank(item) {
    const sev = String(item?.severity || '').toLowerCase();
    switch (sev) {
      case 'extreme':
        return 4;
      case 'severe':
        return 3;
      case 'moderate':
        return 2;
      case 'minor':
        return 1;
      default:
        return 0;
    }
  }

  _severityClass(item) {
    const sev = String(item?.severity || '').toLowerCase();
    if (sev === 'minor') return 'sev-minor';
    if (sev === 'moderate') return 'sev-moderate';
    if (sev === 'severe') return 'sev-severe';
    if (sev === 'extreme') return 'sev-extreme';
    return 'sev-unknown';
  }

  _iconTemplate(item) {
    if (this.config.show_icon === false) return html``;
    const icon = this.config.icon || item?._source_icon || (item?.source_type === 'vma'
      ? 'mdi:alert-circle-outline'
      : 'mdi:information-outline');
    const color = this.config.icon_color || '';
    const style = color ? `color:${color}` : '';
    return html`<ha-icon class="icon" style="${style}" icon="${icon}" aria-hidden="true"></ha-icon>`;
  }

  render() {
    if (!this.hass || !this.config) return html``;
    const primaryEntity = this.config.entity || this.config.news_entity || this.config.notices_entity;
    const stateObj = this.hass.states?.[primaryEntity];
    const t = this._t.bind(this);
    const alerts = this._visibleAlerts();

    const header = this._showHeader()
      ? (this.config.title || stateObj?.attributes?.friendly_name || 'Krisinformation')
      : undefined;

    return html`
      <ha-card header=${header}>
        ${this._sourceFilterTemplate()}
        ${alerts.length === 0
          ? html`<div class="empty">${t('no_items')}</div>`
          : html`<div class="alerts">${this._renderGrouped(alerts)}</div>`}
      </ha-card>
    `;
  }

  _sourceFilterTemplate() {
    if (!this._showSourceFilter()) return html``;
    const configuredFilter = (this.config.filter_sources || []).map((source) => String(source).toLowerCase());
    const sources = this._configuredSources().filter(
      (source) => configuredFilter.length === 0 || configuredFilter.includes(source),
    );
    if (sources.length <= 1) return html``;
    const items = this._alerts();
    const buttons = ['all', ...sources];
    return html`
      <nav class="source-filter" aria-label="${this._t('filter_by_source')}">
        ${buttons.map((source) => {
          const count = source === 'all'
            ? items.filter((item) => sources.includes(item.source_type || 'vma')).length
            : items.filter((item) => (item.source_type || 'vma') === source).length;
          const active = (this._activeSource || 'all') === source;
          return html`
            <button
              type="button"
              class="source-chip ${active ? 'active' : ''}"
              aria-pressed=${active}
              @click=${() => { this._activeSource = source; }}
            >
              <span>${this._t(source)}</span>
              <span class="source-count">${count}</span>
            </button>
          `;
        })}
      </nav>
    `;
  }

  _renderGrouped(alerts) {
    const groupBy = this.config?.group_by || 'none';
    if (groupBy === 'none') {
      return alerts.map((item, idx) => this._renderAlert(item, idx));
    }

    // Build group map based on requested key
    const groups = {};
    const getKey = (a) => {
      if (groupBy === 'area') return a.area || a.areas || '—';
      if (groupBy === 'severity') return (a.severity || 'Unknown');
      if (groupBy === 'type') return (a.event || '—');
      if (groupBy === 'source') return this._t(a.source_type || 'vma');
      return '—';
    };
    for (const a of alerts) {
      const key = getKey(a);
      if (!groups[key]) groups[key] = [];
      groups[key].push(a);
    }

    // Sort group keys
    let keys = Object.keys(groups);
    if (groupBy === 'source') {
      const sourceOrder = ['vma', 'news', 'notices'].map((source) => this._t(source));
      keys.sort((a, b) => sourceOrder.indexOf(a) - sourceOrder.indexOf(b));
    } else if (groupBy === 'severity') {
      keys.sort((ka, kb) => {
        const ra = this._severityRank({ severity: ka });
        const rb = this._severityRank({ severity: kb });
        return rb - ra; // higher severity first
      });
    } else {
      keys.sort((a, b) => String(a).localeCompare(String(b)));
    }

    return keys.map((key) => html`
      <div class="area-group">
        <div class="meta" style="margin: 0;">${key}</div>
        ${groups[key].map((item, idx) => this._renderAlert(item, idx))}
      </div>
    `);
  }

  _renderAlert(item, idx) {
    const t = this._t.bind(this);
    const sevClass = this._severityClass(item);
    const expanded = !!this._expanded[this._alertKey(item, idx)];
    const showIcon = this.config.show_icon !== false;
    const sevBgClass = this.config?.severity_background ? 'bg-severity' : '';
    const sourceType = item.source_type || 'vma';

    const metaFields = {
      area: (this.config.show_area !== false && (item.area || item.areas))
        ? html`<span><b>${t('area')}:</b> ${item.area || item.areas}</span>`
        : null,
      type: (this.config.show_type !== false && item.event)
        ? html`<span><b>${t('type')}:</b> ${item.event}</span>`
        : null,
      severity: (this.config.show_severity !== false && item.severity)
        ? html`<span><b>${t('severity')}:</b> ${item.severity}</span>`
        : null,
      sent: (this.config.show_sent !== false && item.sent)
        ? html`<span><b>${sourceType === 'vma' ? t('sent') : t('updated')}:</b> ${this._fmtTs(item.sent)}</span>`
        : null,
    };

    const headline = item.headline || item.event || '';
    const description = item.description || '';
    const detailsText = String(item.details || description || '');
    metaFields.text = (this.config.show_details !== false && detailsText.trim().length > 0)
      ? this._markdown(detailsText)
      : null;

    // Divider-driven meta layout (same concept as smhi-alert-card)
    const defaultOrder = ['area', 'type', 'severity', 'sent', 'divider', 'text'];
    const rawOrder = Array.isArray(this.config.meta_order) && this.config.meta_order.length
      ? this.config.meta_order
      : defaultOrder;
    // Ensure divider and text exist exactly once
    let order = rawOrder.filter((k, i) => rawOrder.indexOf(k) === i);
    if (!order.includes('divider')) order = [...order, 'divider'];
    if (!order.includes('text')) order = [...order, 'text'];

    const dividerIndex = order.indexOf('divider');
    const inlineKeys = dividerIndex >= 0 ? order.slice(0, dividerIndex) : order.filter((k) => k !== 'divider');
    const detailsKeys = dividerIndex >= 0 ? order.slice(dividerIndex + 1) : [];

    const inlineParts = inlineKeys
      .filter((k) => k !== 'text')
      .map((key) => metaFields[key])
      .filter((node) => !!node);
    const inlineTextBlock = inlineKeys.includes('text') ? metaFields.text : null;

    const detailsParts = detailsKeys
      .filter((k) => k !== 'text')
      .map((key) => metaFields[key])
      .filter((node) => !!node);
    const detailsTextBlock = detailsKeys.includes('text') ? metaFields.text : null;

    const hasDetailsContent = (detailsParts.length > 0 || !!detailsTextBlock);
    const canCollapse = this.config.collapse_details !== false; // backward compat; if false, show details content without toggle
    const expandedEffective = canCollapse ? expanded : true;
    const showToggle = canCollapse && hasDetailsContent;
    const isCompact = !expandedEffective && inlineParts.length === 0 && !inlineTextBlock;

    return html`
      <div
        class="alert ${sevClass} source-${sourceType} ${sevBgClass} ${isCompact ? 'compact' : ''}"
        role="button"
        tabindex="0"
        aria-label="${item.headline || item.event || ''}"
        @pointerdown=${(e) => this._onPointerDown(e)}
        @pointerup=${(e) => this._onPointerUp(e, item)}
        @keydown=${(e) => this._onKeydown(e, item)}
      >
        ${showIcon ? html`<div class="icon-col ${isCompact ? 'compact' : ''}">${this._iconTemplate(item)}</div>` : html``}
        <div class="content ${isCompact ? 'compact' : ''}">
          <div class="title">
            ${this._configuredSources().length > 1
              ? html`<span class="source-badge">${t(sourceType)}</span>`
              : html``}
            <div class="headline ${isCompact ? 'compact' : ''}">${headline || description || (item.area || item.areas) || ''}</div>
            ${showToggle ? html`
              <div class="toggle-col ${isCompact ? 'compact' : ''}">
                <div
                  class="details-toggle compact"
                  role="button"
                  tabindex="0"
                  aria-expanded="${expandedEffective}"
                  title="${expandedEffective ? t('hide_details') : t('show_details')}"
                  @click=${(e) => this._toggleDetails(e, item, idx)}
                  @pointerdown=${(e) => e.stopPropagation()}
                  @pointerup=${(e) => e.stopPropagation()}
                  @keydown=${(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      this._toggleDetails(e, item, idx);
                    }
                    e.stopPropagation();
                  }}
                >
                  ${expandedEffective ? t('hide_details') : t('show_details')}
                </div>
              </div>
            ` : html``}
          </div>
          ${inlineParts.length > 0 ? html`<div class="meta">${inlineParts}</div>` : html``}
          ${inlineTextBlock ? html`<div class="details">${inlineTextBlock}</div>` : html``}
          ${hasDetailsContent
            ? html`
                <div class="details">
                  ${expandedEffective ? html`
                    ${detailsParts.length > 0 ? html`<div class="meta">${detailsParts}</div>` : html``}
                    ${detailsTextBlock ? html`${detailsTextBlock}` : html``}
                  ` : html``}
                </div>
              `
            : html``}
        </div>
      </div>`;
  }

  _toggleDetails(e, item, idx) {
    e.stopPropagation();
    const key = this._alertKey(item, idx);
    this._expanded = { ...this._expanded, [key]: !this._expanded[key] };
  }

  _onPointerDown(e) {
    if (e.button !== 0) return;
    clearTimeout(this._holdTimer);
    this._holdFired = false;
    this._holdTimer = setTimeout(() => {
      this._holdFired = true;
    }, 500);
  }

  _onPointerUp(e, item) {
    if (e.button !== 0) return;
    clearTimeout(this._holdTimer);
    if (this._holdFired) {
      this._runAction(this.config?.hold_action || this.config?.tap_action || { action: 'more-info' }, item);
      return;
    }
    const now = Date.now();
    if (this._lastTap && now - this._lastTap < 250) {
      this._lastTap = 0;
      this._runAction(this.config?.double_tap_action || this.config?.tap_action || { action: 'more-info' }, item);
    } else {
      this._lastTap = now;
      clearTimeout(this._tapTimer);
      this._tapTimer = setTimeout(() => {
        if (this._lastTap && Date.now() - this._lastTap >= 250) {
          this._lastTap = 0;
          this._runAction(this.config?.tap_action || { action: 'more-info' }, item);
        }
      }, 260);
    }
  }

  _onKeydown(e, item) {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      this._runAction(this.config?.tap_action || { action: 'more-info' }, item);
    }
  }

  _alertKey(item, idx) {
    return item.identifier
      ? `${String(item.source_type || 'vma')}-${String(item.identifier)}`
      : `${String(item.severity || '')}-${String(item.area || item.areas || '')}-${String(item.sent || item.published || idx)}`;
  }

  _fmtTs(value) {
    return this._formatDate(value);
  }

  _formatDate(value) {
    if (!value) return '';
    const date = this._parseDate(value);
    if (!date) return String(value);
    const locale = (this.hass?.language || this.hass?.locale?.language || 'en').toLowerCase();
    const format = this.config?.date_format || 'locale';
    if (format === 'weekday_time') {
      return this._formatDateParts(
        date,
        locale,
        { weekday: 'long' },
        { hour: '2-digit', minute: '2-digit' },
      );
    }
    if (format === 'day_month_time') {
      return this._formatDateParts(
        date,
        locale,
        { day: 'numeric', month: 'long' },
        { hour: '2-digit', minute: '2-digit' },
      );
    }
    if (format === 'day_month_time_year') {
      return this._formatDateParts(
        date,
        locale,
        { day: 'numeric', month: 'long', year: 'numeric' },
        { hour: '2-digit', minute: '2-digit' },
      );
    }
    if (!this.hass?.locale) return date.toLocaleString(locale);
    const key = this._dateProfileKey();
    if (this._dateFormatters?.key !== key) {
      const profile = this.hass.locale;
      const language = profile.language || locale;
      const timeZone = profile.time_zone === 'server' ? this.hass.config?.time_zone : undefined;
      const order = { YMD: ['year', 'month', 'day'], DMY: ['day', 'month', 'year'], MDY: ['month', 'day', 'year'] };
      const dateLocale = profile.date_format === 'system' ? undefined : language;
      const timeLocale = profile.time_format === 'system' ? undefined : language;
      const hourCycle = { '12': 'h12', '24': 'h23' }[profile.time_format]
        || (new Intl.DateTimeFormat(timeLocale, { hour: 'numeric' }).resolvedOptions().hour12 ? 'h12' : 'h23');
      this._dateFormatters = {
        key,
        order: order[profile.date_format],
        day: new Intl.DateTimeFormat(dateLocale, {
          timeZone, year: 'numeric', month: 'numeric', day: 'numeric',
        }),
        time: new Intl.DateTimeFormat(language, {
          timeZone, hourCycle, hour: hourCycle === 'h12' ? 'numeric' : '2-digit',
          minute: '2-digit', second: '2-digit',
        }),
      };
    }

    const { day, time, order } = this._dateFormatters;
    let dateText;
    if (order) {
      // Match HA's numeric date order while keeping the language's separators.
      const parts = day.formatToParts(date);
      const fields = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
      const separator = parts.find((part) => part.type === 'literal')?.value || '';
      const suffix = parts.at(-1);
      dateText = order.map((field) => fields[field]).join(separator);
      if (suffix.type === 'literal' && !(this.hass.locale.language === 'bg' && order[0] === 'year')) {
        dateText += suffix.value;
      }
    } else {
      dateText = day.format(date);
    }
    return `${dateText}, ${time.format(date)}`;
  }

  _dateProfileKey() {
    const { language, date_format, time_format, time_zone } = this.hass?.locale || {};
    return JSON.stringify([
      this.hass?.language, language, date_format, time_format, time_zone, this.hass?.config?.time_zone,
    ]);
  }

  _formatDateParts(date, locale, dateOptions, timeOptions) {
    const safeTimeOptions = timeOptions ? { ...timeOptions } : null;
    if (safeTimeOptions && !Object.prototype.hasOwnProperty.call(safeTimeOptions, 'hour12')) {
      safeTimeOptions.hour12 = false;
    }
    const dateStr = dateOptions
      ? new Intl.DateTimeFormat(locale, dateOptions).format(date)
      : '';
    const timeStr = safeTimeOptions
      ? new Intl.DateTimeFormat(locale, safeTimeOptions).format(date)
      : '';
    if (dateStr && timeStr) return `${dateStr} ${timeStr}`;
    return dateStr || timeStr || '';
  }

  _parseDate(value) {
    if (!value) return null;
    if (value instanceof Date) {
      return Number.isNaN(value.getTime()) ? null : value;
    }
    if (typeof value === 'number') {
      const numericDate = new Date(value);
      return Number.isNaN(numericDate.getTime()) ? null : numericDate;
    }
    const raw = String(value).trim();
    if (!raw) return null;
    let normalized = raw;
    if (/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(raw)) {
      normalized = raw.replace(' ', 'T');
    }
    const parsed = new Date(normalized);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  _showHeader() {
    return this.config?.show_header !== false;
  }

  shouldUpdate(changed) {
    if (changed.has('config')) return true;
    if (changed.has('hass')) {
      const alerts = this._alerts();
      const key = this._dateProfileKey() + JSON.stringify(
        alerts?.map((m) => [
          m.severity,
          m.area || m.areas,
          m.sent,
          m.published,
          m.event,
          m.headline,
          m.description,
          m.details,
          m.identifier,
          m.source_type,
        ])
      );
      if (this._lastKey !== key) {
        this._lastKey = key;
        return true;
      }
      return false;
    }
    return true;
  }

  _t(key) {
    const lang = (this.hass?.language || this.hass?.locale?.language || 'en').toLowerCase();
    const dict = {
      en: {
        no_alerts: 'No alerts',
        no_items: 'No current information',
        all: 'All',
        vma: 'VMA',
        news: 'News',
        notices: 'Notices',
        notice: 'Notice',
        area: 'Area',
        type: 'Type',
        severity: 'Severity',
        sent: 'Sent',
        updated: 'Updated',
        filter_by_source: 'Filter by source',
        show_details: 'Show details',
        hide_details: 'Hide details',
        unknown: 'Unknown',
      },
      sv: {
        no_alerts: 'Inga varningar',
        no_items: 'Ingen aktuell information',
        all: 'Alla',
        vma: 'VMA',
        news: 'Nyheter',
        notices: 'Notiser',
        notice: 'Notis',
        area: 'Område',
        type: 'Typ',
        severity: 'Allvarlighetsgrad',
        sent: 'Skickat',
        updated: 'Uppdaterat',
        filter_by_source: 'Filtrera efter källa',
        show_details: 'Visa detaljer',
        hide_details: 'Dölj detaljer',
        unknown: 'Okänt',
      },
    };
    return (dict[lang] || dict.en)[key] || key;
  }

  _markdown(content) {
    const text = String(content || '');
    try {
      // If ha-markdown is available, use it. Set both property and attribute to be safe.
      // eslint-disable-next-line no-undef
      if (customElements && customElements.get && customElements.get('ha-markdown')) {
        return html`<ha-markdown breaks .content=${text} content=${text}></ha-markdown>`;
      }
    } catch (_) {
      // ignore and fallback
    }
    return html`<div class="details-text">${text}</div>`;
  }

  // Normalize alerts coming from CAP-like structure to the card's expected shape
  _normalizeCapAlerts(alerts) {
    if (!Array.isArray(alerts)) return [];
    const langPref = (this.hass?.language || this.hass?.locale?.language || 'sv').toLowerCase();
    return alerts
      .map((a) => {
        // If it's already in the expected shape (legacy), keep as-is with a small area normalization
        if (!this._isCapAlert(a)) {
          const area = a.area || a.areas || '';
          return { ...a, area, areas: area };
        }

        const info = this._pickInfo(a.info, langPref);
        const areaList = Array.isArray(info?.area) ? info.area : [];
        const areaNames = this._joinUnique(areaList.map((x) => this._stringOrEmpty(x?.areaDesc)));
        const areaStr = areaNames.join(', ');
        const headline = this._stringOrEmpty(info?.headline);
        const description = this._stringOrEmpty(info?.description);
        const instruction = this._stringOrEmpty(info?.instruction);
        const detailsParts = [];
        if (description) detailsParts.push(description);
        if (instruction) detailsParts.push(instruction);
        if (info?.web) detailsParts.push(String(info.web));

        return {
          // primary fields used by the card
          severity: this._stringOrEmpty(info?.severity) || 'Unknown',
          event: this._stringOrEmpty(info?.event),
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

  _isCapAlert(a) {
    if (!a || typeof a !== 'object') return false;
    // Heuristic: CAP alert objects have top-level fields like 'identifier', 'sender', 'msgType', and nested 'info'
    return !!(a.info || a.msgType || a.sender || a.identifier);
  }

  _pickInfo(info, langPref) {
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

  _stringOrEmpty(v) {
    return v == null ? '' : String(v);
  }

  _joinUnique(list) {
    const set = new Set();
    for (const item of list || []) {
      const s = this._stringOrEmpty(item).trim();
      if (s) set.add(s);
    }
    return Array.from(set);
  }

  _normalizeConfig(config) {
    const normalized = { ...config };
    // Backwards compatibility
    if (normalized.show_areas !== undefined && normalized.show_area === undefined) {
      normalized.show_area = normalized.show_areas;
    }
    // Defaults
    if (normalized.show_header === undefined) normalized.show_header = true;
    if (normalized.show_source_filter === undefined) normalized.show_source_filter = true;
    if (normalized.show_icon === undefined) normalized.show_icon = true;
    if (normalized.severity_background === undefined) normalized.severity_background = false;
    if (normalized.max_items === undefined) normalized.max_items = 0;
    if (normalized.sort_order === undefined) normalized.sort_order = 'time_desc';
    if (normalized.date_format === undefined) normalized.date_format = 'locale';
    if (normalized.group_by === undefined) normalized.group_by = 'none';
    const allowedDateFormats = ['locale', 'day_month_time', 'weekday_time', 'day_month_time_year'];
    if (!allowedDateFormats.includes(normalized.date_format)) {
      normalized.date_format = 'locale';
    }
    if (!Array.isArray(normalized.filter_severities)) normalized.filter_severities = [];
    if (!Array.isArray(normalized.filter_areas)) normalized.filter_areas = [];
    if (!Array.isArray(normalized.filter_sources)) normalized.filter_sources = [];
    if (normalized.collapse_details === undefined) normalized.collapse_details = true;
    if (normalized.show_area === undefined) normalized.show_area = true;
    if (normalized.show_type === undefined) normalized.show_type = true;
    if (normalized.show_severity === undefined) normalized.show_severity = true;
    if (normalized.show_sent === undefined) normalized.show_sent = true;
    if (normalized.show_details === undefined) normalized.show_details = true;
    // Back-compat: if legacy show_description was set, treat it as show_details
    if (normalized.show_details === undefined && normalized.show_description !== undefined) {
      normalized.show_details = normalized.show_description;
    }
    // Remove legacy field from normalized config to avoid confusion
    if (Object.prototype.hasOwnProperty.call(normalized, 'show_description')) {
      delete normalized.show_description;
    }
    if (Object.prototype.hasOwnProperty.call(normalized, 'hide_when_empty')) delete normalized.hide_when_empty;
    if (normalized.show_border === undefined) normalized.show_border = true; // compat, but unused
    if (!Array.isArray(normalized.meta_order) || normalized.meta_order.length === 0) {
      // Default to putting text in the details section (after divider)
      normalized.meta_order = ['area', 'type', 'severity', 'sent', 'divider', 'text'];
    } else {
      // Ensure divider and text exist
      if (!normalized.meta_order.includes('divider')) normalized.meta_order = [...normalized.meta_order, 'divider'];
      if (!normalized.meta_order.includes('text')) normalized.meta_order = [...normalized.meta_order, 'text'];
    }
    return normalized;
  }

  static getConfigElement() {
    return document.createElement('krisinformation-alert-card-editor');
  }

  static getStubConfig(hass, entities) {
    const candidates = entities || Object.keys(hass?.states || {});
    const hasAttribute = (entityId, attribute) => Array.isArray(hass?.states?.[entityId]?.attributes?.[attribute]);
    const vmaEntity = candidates.find((entityId) => hasAttribute(entityId, 'alerts')) || '';
    const contentEntities = candidates.filter((entityId) => hasAttribute(entityId, 'items'));
    const newsEntity = contentEntities.find((entityId) => entityId.endsWith('_news')) || '';
    const noticesEntity = contentEntities.find((entityId) => entityId.endsWith('_notices')) || '';
    return {
      entity: vmaEntity || (!newsEntity && !noticesEntity
        ? candidates.find((entityId) => entityId?.startsWith('sensor.')) || ''
        : ''),
      news_entity: newsEntity,
      notices_entity: noticesEntity,
      title: '',
      show_header: true,
      show_source_filter: true,
      show_icon: true,
      severity_background: false,
      icon: '',
      max_items: 0,
      sort_order: 'time_desc',
      date_format: 'locale',
      group_by: 'none',
      filter_severities: [],
      filter_areas: [],
      filter_sources: [],
      collapse_details: true,
      show_area: true,
      show_type: true,
      show_severity: true,
      show_sent: true,
      show_details: true,
      // collapse inferred by divider; default puts text in details (after divider)
      meta_order: ['area', 'type', 'severity', 'sent', 'divider', 'text'],
    };
  }
}

if (!customElements.get('krisinformation-alert-card')) {
  customElements.define('krisinformation-alert-card', KrisinformationAlertCard);
}

const editorText = {
  entity: ['VMA sensor', 'VMA-sensor'],
  news_entity: ['News sensor', 'Nyhetssensor'],
  notices_entity: ['Notices sensor', 'Notissensor'],
  title: ['Title', 'Rubrik'],
  show_header: ['Show header', 'Visa rubrik'],
  show_source_filter: ['Show source filter', 'Visa källfilter'],
  show_icon: ['Show icon', 'Visa ikon'],
  severity_background: ['Use severity as background color', 'Färga bakgrunden efter allvarlighetsgrad'],
  icon: ['Custom icon', 'Egen ikon'],
  icon_color: ['Icon color (CSS)', 'Ikonfärg (CSS)'],
  max_items: ['Maximum items on the card', 'Maximalt antal poster på kortet'],
  sort_order: ['Sort order', 'Sortering'],
  time_desc: ['Newest first', 'Nyaste först'],
  severity_then_time: ['Severity, then time', 'Allvarlighetsgrad, sedan tid'],
  type_then_time: ['Type, then time', 'Typ, sedan tid'],
  date_format: ['Date format', 'Datumformat'],
  group_by: ['Group by', 'Gruppera efter'],
  none: ['No grouping', 'Ingen gruppering'],
  area: ['Area', 'Område'],
  type: ['Type', 'Typ'],
  severity: ['Severity', 'Allvarlighetsgrad'],
  source: ['Source', 'Källa'],
  filter_severities: ['Severity filter', 'Filtrera efter allvarlighetsgrad'],
  Minor: ['Minor', 'Lindrig'],
  Moderate: ['Moderate', 'Måttlig'],
  Severe: ['Severe', 'Allvarlig'],
  Extreme: ['Extreme', 'Extrem'],
  Unknown: ['Unknown', 'Okänd'],
  filter_areas: ['Area filter', 'Filtrera efter område'],
  filter_sources: ['Sources to include', 'Källor att visa'],
  vma: ['VMA', 'VMA'],
  news: ['News', 'Nyheter'],
  notices: ['Notices', 'Notiser'],
  collapse_details: ['Collapse details', 'Dölj detaljer från början'],
  tap_action: ['Tap action', 'Åtgärd vid tryck'],
  double_tap_action: ['Double tap action', 'Åtgärd vid dubbeltryck'],
  hold_action: ['Hold action', 'Åtgärd vid långt tryck'],
  sent: ['Sent / updated', 'Skickat / uppdaterat'],
  text: ['Text', 'Text'],
  divider: ['Details', 'Detaljer'],
  fields: ['Fields and order', 'Fält och ordning'],
  details_help: ['Fields below the line appear in the details.', 'Fält under linjen visas i detaljerna.'],
  up: ['Move up', 'Flytta upp'],
  down: ['Move down', 'Flytta ned'],
  icon_help: ['Leave blank to use the source icon.', 'Lämna tomt för att använda källans ikon.'],
  max_items_help: ['Use 0 to show all matching items.', 'Ange 0 för att visa alla matchande poster.'],
  filter_severities_help: [
    'Leave empty for all levels. Include Unknown to show news and notices.',
    'Lämna tomt för alla nivåer. Välj även Okänd för att visa nyheter och notiser.',
  ],
  filter_areas_help: [
    'Match part of an area name on this card only. Separate names with commas. Leave empty for all areas in your sensors.',
    'Sök på en del av områdets namn på kortet. Separera namn med kommatecken. Lämna tomt för alla områden i sensorerna.',
  ],
  filter_sources_help: ['Leave empty for all selected sensors.', 'Lämna tomt för att visa alla valda sensorer.'],
};

class KrisinformationAlertCardEditor extends LitElement {
  static properties = {
    hass: {},
    _config: {},
  };

  static styles = css`
    .container { padding: 8px 0 0 0; }
    .meta-fields { margin: 16px 0; }
    .meta-fields h3 { margin: 0; font-size: 1rem; }
    .meta-fields p { margin: 4px 0 8px; color: var(--secondary-text-color); }
    .meta-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 44px 44px 52px;
      align-items: center;
      min-height: 44px;
      overflow-wrap: anywhere;
    }
    .divider { border-top: 1px dashed var(--divider-color); color: var(--secondary-text-color); }
    .meta-row button {
      background: none;
      color: var(--primary-text-color);
      cursor: pointer;
      height: 44px;
      border: none;
      border-radius: 50%;
    }
    .meta-row button:hover:enabled { background: var(--secondary-background-color); }
    .meta-row button:focus-visible { outline: 2px solid var(--primary-color); }
    .meta-row button:disabled { color: var(--disabled-text-color); cursor: default; }
    ha-switch { position: relative; justify-self: end; }
    .switch-label {
      position: absolute;
      inset: 0;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }
  `;

  setConfig(config) {
    this._config = config;
  }

  render() {
    if (!this.hass || !this._config) return html``;
    const lang = (this.hass?.language || this.hass?.locale?.language || 'en').toLowerCase();
    const dateFormatOptions = lang.startsWith('sv')
      ? [
          { value: 'locale', label: 'Systemstandard' },
          { value: 'day_month_time', label: '14 januari 13:00' },
          { value: 'weekday_time', label: 'Onsdag 13:00' },
          { value: 'day_month_time_year', label: '14 januari 2026 13:00' },
        ]
      : [
          { value: 'locale', label: 'System default' },
          { value: 'day_month_time', label: '14 January 13:00' },
          { value: 'weekday_time', label: 'Wednesday 13:00' },
          { value: 'day_month_time_year', label: '14 January 2026 13:00' },
        ];
    const options = (...values) => values.map((value) => ({ value, label: this._text(value) }));
    const schemaTop = [
      { name: 'entity', selector: { entity: { domain: 'sensor' } } },
      { name: 'news_entity', selector: { entity: { domain: 'sensor' } } },
      { name: 'notices_entity', selector: { entity: { domain: 'sensor' } } },
      { name: 'title', selector: { text: {} } },
      { name: 'show_header', selector: { boolean: {} } },
      { name: 'show_source_filter', selector: { boolean: {} } },
      { name: 'show_icon', selector: { boolean: {} } },
      { name: 'severity_background', selector: { boolean: {} } },
      { name: 'icon', selector: { text: {} } },
      { name: 'icon_color', selector: { text: {} } },
      { name: 'max_items', selector: { number: { min: 0, mode: 'box' } } },
      { name: 'sort_order', selector: { select: {
        mode: 'dropdown', options: options('time_desc', 'severity_then_time', 'type_then_time'),
      } } },
      { name: 'date_format', selector: { select: { mode: 'dropdown', options: dateFormatOptions } } },
      { name: 'group_by', selector: { select: {
        mode: 'dropdown', options: options('none', 'area', 'severity', 'type', 'source'),
      } } },
      { name: 'filter_severities', selector: { select: {
        multiple: true, options: options('Minor', 'Moderate', 'Severe', 'Extreme', 'Unknown'),
      } } },
      { name: 'filter_areas', selector: { text: {} } },
      { name: 'filter_sources', selector: { select: {
        multiple: true, options: options('vma', 'news', 'notices'),
      } } },
      { name: 'collapse_details', selector: { boolean: {} } },
    ];
    const schemaActions = ['tap_action', 'double_tap_action', 'hold_action']
      .map((name) => ({ name, selector: { ui_action: {} } }));

    const data = {
      entity: this._config.entity || '',
      news_entity: this._config.news_entity || '',
      notices_entity: this._config.notices_entity || '',
      title: this._config.title || '',
      show_header: this._config.show_header !== undefined ? this._config.show_header : true,
      show_source_filter: this._config.show_source_filter !== undefined ? this._config.show_source_filter : true,
      show_icon: this._config.show_icon !== undefined ? this._config.show_icon : true,
      severity_background: this._config.severity_background !== undefined ? this._config.severity_background : false,
      icon: this._config.icon || '',
      icon_color: this._config.icon_color || '',
      max_items: this._config.max_items ?? 0,
      sort_order: this._config.sort_order || 'time_desc',
      date_format: this._config.date_format || 'locale',
      group_by: this._config.group_by || 'none',
      filter_severities: this._config.filter_severities || [],
      filter_areas: (this._config.filter_areas || []).join(', '),
      filter_sources: this._config.filter_sources || [],
      collapse_details: this._config.collapse_details !== undefined ? this._config.collapse_details : true,
      show_area: this._config.show_area !== undefined ? this._config.show_area : true,
      show_type: this._config.show_type !== undefined ? this._config.show_type : true,
      show_severity: this._config.show_severity !== undefined ? this._config.show_severity : true,
      show_sent: this._config.show_sent !== undefined ? this._config.show_sent : true,
      show_details: this._config.show_details !== undefined ? this._config.show_details : true,
      tap_action: this._config.tap_action || {},
      double_tap_action: this._config.double_tap_action || {},
      hold_action: this._config.hold_action || {},
    };

    const filledOrder = this._metaOrder();

    return html`
      <div class="container">
        <ha-form
          .hass=${this.hass}
          .data=${data}
          .schema=${schemaTop}
          .computeHelper=${this._computeHelper}
          .computeLabel=${this._computeLabel}
          @value-changed=${this._valueChanged}
        ></ha-form>
        <div class="meta-fields">
          <h3>${this._text('fields')}</h3>
          <p>${this._text('details_help')}</p>
          ${filledOrder.map((key, index) => {
            const label = this._labelForMeta(key);
            return html`
              <div class=${key === 'divider' ? 'meta-row divider' : 'meta-row'}>
                <span aria-hidden=${key !== 'divider'}>${label}</span>
                <button type="button" aria-label="${this._text('up')} · ${label}"
                  ?disabled=${index === 0} @click=${() => this._moveMeta(key, -1)}>
                  <ha-icon icon="mdi:chevron-up" aria-hidden="true"></ha-icon>
                </button>
                <button type="button" aria-label="${this._text('down')} · ${label}"
                  ?disabled=${index === filledOrder.length - 1} @click=${() => this._moveMeta(key, 1)}>
                  <ha-icon icon="mdi:chevron-down" aria-hidden="true"></ha-icon>
                </button>
                ${key !== 'divider' ? html`
                  <ha-switch .checked=${this._isMetaShown(key)}
                    @change=${(e) => this._toggleMeta(key, e)}>
                    <span class="switch-label">${label}</span>
                  </ha-switch>
                ` : ''}
              </div>`;
          })}
        </div>
        <ha-form
          .hass=${this.hass}
          .data=${data}
          .schema=${schemaActions}
          .computeLabel=${this._computeLabel}
          @value-changed=${this._valueChanged}
        ></ha-form>
      </div>
    `;
  }

  _valueChanged = (ev) => {
    if (!this._config || !this.hass) return;
    const value = ev.detail?.value || {};
    const next = { ...this._config, ...value };
    if (typeof next.filter_areas === 'string') {
      next.filter_areas = next.filter_areas
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
    }
    this._config = next;
    this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: next } }));
  };

  _isMetaShown(key) {
    if (key === 'area') return this._config.show_area !== false;
    if (key === 'type') return this._config.show_type !== false;
    if (key === 'severity') return this._config.show_severity !== false;
    if (key === 'sent') return this._config.show_sent !== false;
    if (key === 'text') return this._config.show_details !== false;
    if (key === 'divider') return true;
    return true;
  }

  _toggleMeta(key, ev) {
    const on = ev?.target?.checked ?? true;
    let next = { ...this._config };
    if (key === 'area') next.show_area = on;
    else if (key === 'type') next.show_type = on;
    else if (key === 'severity') next.show_severity = on;
    else if (key === 'sent') next.show_sent = on;
    else if (key === 'text') next.show_details = on;
    this._config = next;
    this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: next } }));
  }

  _metaOrder() {
    const defaults = ['area', 'type', 'severity', 'sent', 'divider', 'text'];
    const order = Array.isArray(this._config.meta_order)
      ? this._config.meta_order.filter((key) => defaults.includes(key))
      : [];
    if (!order.length) return defaults;
    return [...new Set([...order, 'divider', 'text', ...defaults])];
  }

  _moveMeta(key, delta) {
    const filled = this._metaOrder();
    const idx = filled.indexOf(key);
    if (idx < 0) return;
    const newIdx = Math.max(0, Math.min(filled.length - 1, idx + delta));
    if (newIdx === idx) return;
    const next = [...filled];
    next.splice(idx, 1);
    next.splice(newIdx, 0, key);
    this._config = { ...this._config, meta_order: next };
    this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: this._config } }));
  }

  _text(key) {
    const language = this.hass?.language || this.hass?.locale?.language || 'en';
    return editorText[key]?.[language.toLowerCase().startsWith('sv') ? 1 : 0] || '';
  }

  _labelForMeta(key) {
    return this._text(key) || key;
  }

  _computeLabel = (schema) => this._text(schema.name) || schema.label || schema.name;
  _computeHelper = (schema) => this._text(`${schema.name}_help`);
}

if (!customElements.get('krisinformation-alert-card-editor')) {
  customElements.define('krisinformation-alert-card-editor', KrisinformationAlertCardEditor);
}

// Register the card so it appears in the "Add card" dialog
window.customCards = window.customCards || [];
window.customCards.push({
  type: 'krisinformation-alert-card',
  name: 'Krisinformation Alert Card',
  description: 'Displays VMA, Krisinformation news, and notices in one source-aware feed',
  preview: true,
});


// Actions support (same behavior as SMHI card)
KrisinformationAlertCard.prototype._onRowAction = function (e, item) {
  const tag = (e.composedPath?.()[0]?.tagName || '').toLowerCase();
  if (tag === 'ha-markdown' || (e.target && e.target.classList && e.target.classList.contains('details-toggle'))) {
    return;
  }
  const action = this.config?.tap_action || { action: 'more-info' };
  this._runAction(action, item);
};

KrisinformationAlertCard.prototype._runAction = function (action, item) {
  const a = action?.action || 'more-info';
  if (a === 'none') return;
  if (a === 'more-info') {
    const entityId = item?._entity_id || this.config.entity || this.config.news_entity || this.config.notices_entity;
    const ev = new CustomEvent('hass-more-info', { bubbles: true, composed: true, detail: { entityId } });
    this.dispatchEvent(ev);
    return;
  }
  if (a === 'navigate' && action.navigation_path) {
    history.pushState(null, '', action.navigation_path);
    const ev = new Event('location-changed', { bubbles: true, composed: true });
    this.dispatchEvent(ev);
    return;
  }
  if (a === 'url' && action.url_path) {
    window.open(action.url_path, '_blank');
    return;
  }
  if (a === 'call-service' && action.service) {
    const [domain, service] = action.service.split('.');
    this.hass.callService(domain, service, action.service_data || {});
    return;
  }
};
