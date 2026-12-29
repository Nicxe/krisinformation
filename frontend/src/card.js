import { LitElement, html } from 'lit';
import { normalizeCapAlerts, normalizeContentItems } from './normalize.js';
import { styles } from './styles.js';

export class KrisinformationAlertCard extends LitElement {
  static properties = {
    hass: {},
    config: {},
    _expanded: {},
    _activeSource: {},
  };

  static styles = styles;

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
      combined.push(...normalizeCapAlerts(raw, this.hass.language || this.hass.locale?.language).map((item) => ({
        ...item,
        source_type: 'vma',
        _entity_id: this.config.entity,
      })));
    }
    if (this.config.news_entity) {
      const stateObj = this.hass.states?.[this.config.news_entity];
      const raw = stateObj ? stateObj.attributes?.items || [] : [];
      combined.push(...normalizeContentItems(raw, 'news', this.config.news_entity, (key) => this._t(key)));
    }
    if (this.config.notices_entity) {
      const stateObj = this.hass.states?.[this.config.notices_entity];
      const raw = stateObj ? stateObj.attributes?.items || [] : [];
      combined.push(...normalizeContentItems(raw, 'notices', this.config.notices_entity, (key) => this._t(key)));
    }
    return combined;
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

  _onRowAction(e, item) {
    const tag = (e.composedPath?.()[0]?.tagName || '').toLowerCase();
    if (tag === 'ha-markdown' || (e.target && e.target.classList && e.target.classList.contains('details-toggle'))) {
      return;
    }
    const action = this.config?.tap_action || { action: 'more-info' };
    this._runAction(action, item);
  }

  _runAction(action, item) {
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
  }
}
