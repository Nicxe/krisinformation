import { LitElement, html } from 'lit';
import { normalizeCapAlerts, normalizeContentItems } from './normalize.js';
import { performAction } from './actions.js';
import { RowGestures } from './gestures.js';
import { HealthReader, areaFilter, sensorEnvironment, sourceFilter, sourceId, sourceStatus, wrongSensor } from './status.js';
import { migrateConfig, selectEntities } from './config.js';
import { styles } from './styles.js';

const separateControl = (event) => event.target.closest('a, button:not(.row-action)');

export class KrisinformationAlertCard extends LitElement {
  static properties = {
    hass: {},
    config: {},
    _expanded: {},
    _activeSource: {},
    _actionError: { state: true },
    _health: { state: true },
  };

  static styles = styles;
  _gestures = new RowGestures();
  _reader = new HealthReader();

  connectedCallback() {
    super.connectedCallback();
    this._reader.update(this);
  }

  willUpdate(changed) {
    const user = this.hass?.user?.id;
    if (this._gestureUser !== user || changed.has('_activeSource')) this._gestures.clear();
    this._gestureUser = user;
    // Invalidate the previous source's timestamp before painting the new state.
    this._reader.update(this, changed.get('hass'));
  }

  updated() {
    // A row can change and return before release or a pending single tap.
    this._gestures.checkRows();
  }

  setConfig(config) {
    const emptyStub = ['entity', 'news_entity', 'notices_entity'].every((key) => config?.[key] === '');
    if (!config?.entity && !config?.news_entity && !config?.notices_entity && !emptyStub) {
      throw new Error('You must specify at least one Krisinformation entity.');
    }
    const normalized = this._normalizeConfig(config);
    this._reader.reset();
    this._gestures.clear();
    this._actionError = null;
    this._health = {};
    this.config = normalized;
    this._expanded = {};
    this._activeSource = 'all';
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this._reader.reset();
    this._gestures.clear();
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

  _alerts(statuses = {}) {
    if (!this.hass || !this.config) return [];
    return this._configuredSources().flatMap((source) => {
      const id = sourceId(this.config, source);
      const state = this.hass.states?.[id];
      statuses[source] = wrongSensor(this.hass, this.config, source)
        ? 'wrong_sensor' : sourceStatus(state, source);
      if (statuses[source] !== 'available') return [];
      const raw = source === 'vma' ? state.attributes.alerts : state.attributes.items;
      const rows = source === 'vma'
        ? normalizeCapAlerts(raw, this.hass.language || this.hass.locale?.language)
          .map((item) => ({ ...item, source_type: source, _entity_id: id }))
        : normalizeContentItems(raw, source, id, (key) => this._t(key));
      // Assess the same normalized rows we render, before user filters and limits.
      if (rows.length < raw.length) statuses[source] = rows.length ? 'partial' : 'invalid';
      return rows;
    });
  }

  _configuredSources() {
    const sources = [];
    if (this.config?.entity) sources.push('vma');
    if (this.config?.news_entity) sources.push('news');
    if (this.config?.notices_entity) sources.push('notices');
    return sources;
  }

  _includedSources() {
    const allowed = sourceFilter(this.config);
    return this._configuredSources().filter((s) => !allowed.length || allowed.includes(s));
  }

  _showSourceFilter() {
    return this.config?.show_source_filter !== false && this._includedSources().length > 1;
  }

  _visibleAlerts() {
    return this._feed().visible;
  }

  _feed() {
    const statuses = {};
    const alerts = this._alerts(statuses);
    const cfg = this.config || {};
    for (const source of this._configuredSources()) {
      if (['available', 'empty', 'partial'].includes(statuses[source])) {
        const state = this.hass.states[sourceId(cfg, source)];
        statuses[source] = this._reader.staleStatus(state) ?? statuses[source];
      }
    }
    const sources = this._includedSources();
    const active = this._showSourceFilter() && sources.includes(this._activeSource)
      ? this._activeSource : 'all';
    const inView = (item) => active === 'all' || active === item.source_type;
    const severities = (cfg.filter_severities || []).map((s) => String(s).toLowerCase());
    const areas = areaFilter(cfg.filter_areas).map((s) => String(s).toLowerCase());

    // Counts describe what selecting each chip would show before the row limit.
    const matches = alerts.filter((item) => {
      const area = String(item.area || item.areas || '').toLowerCase();
      return sources.includes(item.source_type)
        && (!severities.length || severities.includes(item.severity.toLowerCase()))
        && (!areas.length || areas.some((name) => area.includes(name)));
    });
    const sorted = matches.filter(inView).sort((a, b) => {
      if (cfg.vma_first === true) {
        const priority = Number(b.source_type === 'vma') - Number(a.source_type === 'vma');
        if (priority) return priority;
      }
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
    return {
      sources, active, matches, statuses,
      total: sorted.length,
      filteredOut: !sorted.length && alerts.some((item) => inView(item) &&
        !['offline', 'waiting'].includes(statuses[item.source_type])),
      visible: max >= 1 ? sorted.slice(0, max) : sorted,
    };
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
    if (!this._configuredSources().length) {
      return html`<ha-card><div class="empty">${this._t('configure')}</div></ha-card>`;
    }
    const primaryEntity = this.config.entity || this.config.news_entity || this.config.notices_entity;
    const stateObj = this.hass.states?.[primaryEntity];
    const t = this._t.bind(this);
    const feed = this._feed();
    const alerts = feed.visible;

    const header = this._showHeader()
      ? (this.config.title || stateObj?.attributes?.friendly_name || 'Krisinformation')
      : undefined;

    return html`
      <ha-card header=${header}>
        ${this._actionError ? html`<div class="action-error" role="alert">${this._actionError}</div>` : null}
        <div class="source-statuses" role="status">
          ${this._configuredSources().map((source) => this._sourceStatus(source, feed.statuses[source]))}
        </div>
        ${this._sourceFilterTemplate(feed)}
        ${alerts.length < feed.total
          ? html`<div class="item-limit" role="status">${t('showing')} ${alerts.length} ${t('of')} ${feed.total}</div>`
          : null}
        ${alerts.length === 0
          ? feed.filteredOut
            ? html`<div class="empty filtered">${t('filtered')}</div>`
            : null
          : html`<div class="alerts">${this._renderGrouped(alerts)}</div>`}
      </ha-card>
    `;
  }

  _environment(source, item) {
    const id = sourceId(this.config, source);
    const env = sensorEnvironment(this.hass.states?.[id]);
    const observed = this._health?.[id]?.environment;
    const row = item?.environment;
    if (env && row && env !== row) return 'unknown_environment';
    if (item?.status === 'Test') return env === 'production' ? 'unknown_environment' : 'test';
    const value = env || row || observed;
    return ['test', 'production'].includes(value) ? value : 'unknown_environment';
  }

  _sourceStatus(source, status) {
    const t = (key) => this._t(key);
    const success = status === 'wrong_sensor' ? null : this._health?.[sourceId(this.config, source)]?.last_success_at;
    const env = source === 'vma' && status !== 'wrong_sensor' ? this._environment(source) : null;
    return html`
      <div class="source-status" data-source=${source} data-status=${status}>
        <strong>${t(source)}</strong>
        ${env ? html`<span class="environment ${env}">${t(env)}</span>` : null}
        <span>${t(status === 'empty' && source === 'vma' ? 'no_alerts' : status)}</span>
        ${this._parseDate(success) ? html`<span class="checked">${t('checked')} ${this._fmtTs(success)}</span>` : null}
      </div>
    `;
  }

  _sourceFilterTemplate({ sources, active, matches, statuses }) {
    if (!this._showSourceFilter()) return html``;
    const readable = (source) => ['available', 'partial', 'empty'].includes(statuses[source]);
    const buttons = ['all', ...sources];
    return html`
      <nav class="source-filter" aria-label="${this._t('filter_by_source')}">
        ${buttons.map((source) => {
          const known = source === 'all' ? sources.some(readable) &&
            !sources.some((s) => ['offline', 'waiting'].includes(statuses[s])) : readable(source);
          const count = source === 'all' ? matches.length : matches.filter((item) => item.source_type === source).length;
          const selected = active === source;
          return html`
            <button
              type="button"
              class="source-chip ${selected ? 'active' : ''}"
              aria-pressed=${selected}
              @click=${() => { this._activeSource = source; }}
            >
              <span>${this._t(source)}</span>
              <span class="source-count">${known ? count : '—'}</span>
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
    const groups = Object.create(null);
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
    const key = this._alertKey(item, idx);
    const rowIdentity = () => this._rowIdentity(item);
    const expanded = !!this._expanded[key];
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
    const vma = sourceType === 'vma';
    const advice = vma && this.config.show_details !== false
      ? item.instruction || description : '';
    const detailsText = vma
      ? [...new Set([description, item.details].filter((text) => text && text !== advice && text !== headline))].join('\n\n')
      : item.details || description || '';
    const kind = { Alert: 'alert_kind', Update: 'update_kind', Cancel: 'cancel_kind' }[item.msgType];
    metaFields.text = (this.config.show_details !== false && (detailsText.trim() || item.links?.length))
      ? html`
          ${detailsText ? html`<div class="details-text">${detailsText}</div>` : null}
          ${item.links?.map((link) => html`
            <a class="source-link" href=${link.url} target="_blank" rel="noopener noreferrer">${link.text}</a>
          `)}
        `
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
        data-row=${key}
        .rowIdentity=${rowIdentity}
        @pointerdown=${(e) => { if (!separateControl(e)) this._gestures.start(e); }}
        @pointermove=${(e) => this._gestures.move(e)}
        @pointercancel=${(e) => this._gestures.cancel(e)}
        @pointerleave=${(e) => this._gestures.cancel(e)}
        @lostpointercapture=${(e) => this._gestures.cancel(e)}
        @pointerup=${(e) => {
          if (separateControl(e)) this._gestures.cancel(e);
          else this._gestures.finish(e, (kind) => this._activate(kind, item));
        }}
      >
        <button type="button" class="row-action"
          aria-label=${headline || description || t(sourceType)}
          .rowIdentity=${rowIdentity}
          @keydown=${(e) => this._gestures.keyDown(e)}
          @keyup=${(e) => this._gestures.keyUp(e, (kind) => this._activate(kind, item))}
          @blur=${(e) => this._gestures.blur(e)}
          @click=${(e) => { if (e.detail === 0 && !e.pointerType) this._activate('tap', item); }}
        ></button>
        ${showIcon ? html`<div class="icon-col ${isCompact ? 'compact' : ''}">${this._iconTemplate(item)}</div>` : html``}
        <div class="content ${isCompact ? 'compact' : ''}">
          ${vma ? html`
            <div class="message-kind">
              <strong>${t(this._environment('vma', item))}</strong>
              ${item.status === 'Exercise' ? html`<strong>${t('exercise')}</strong>` : null}
              <span>${kind ? t(kind) : t('unknown_kind')}</span>
            </div>
          ` : null}
          <div class="title">
            ${this._configuredSources().length > 1
              ? html`<span class="source-badge">${t(sourceType)}</span>`
              : html``}
            <div class="headline ${isCompact ? 'compact' : ''}">${headline || (advice === description ? t('vma') : description) || (item.area || item.areas) || ''}</div>
            ${showToggle ? html`
              <div class="toggle-col ${isCompact ? 'compact' : ''}">
                <button type="button" class="details-toggle compact"
                  aria-expanded="${expandedEffective}"
                  @click=${(e) => this._toggleDetails(e, item, idx)}
                >${expandedEffective ? t('hide_details') : t('show_details')}</button>
              </div>
            ` : html``}
          </div>
          ${vma ? html`<div class="issuer">${t('issuer')} ${item.senderName || item.source || t('unknown')}</div>` : null}
          ${advice ? html`<div class="advice"><strong>${t(item.instruction ? 'advice' : 'message')}</strong> ${advice}</div>` : null}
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

  async _activate(kind, item) {
    const config = this.config;
    const action = config[kind + '_action'];
    const empty = action === undefined || (action && typeof action === 'object' &&
      !Array.isArray(action) && !Object.keys(action).length);
    // Older versions of the editor saved {} for unset actions.
    if (empty && kind === 'hold') return;
    if (action === undefined && kind === 'double_tap') return this._activate('tap', item);
    this._actionError = null;
    try {
      await performAction(this, empty ? { action: 'more-info' } : action,
        item._entity_id, this._t('confirm_action'));
    } catch {
      if (this.config === config) this._actionError = this._t('action_failed');
    }
  }

  _rowIdentity(item) {
    // Only snapshot the row during a gesture. An unidentified row is valid
    // for a single render, even when two rows have identical text.
    return {
      connection: this.hass?.connection,
      anonymous: item.identifier ? undefined : item,
      key: JSON.stringify([item, this._environment(item.source_type, item),
        this._activeSource, this.hass?.user?.id, this.hass?.connected,
        this.config.tap_action, this.config.hold_action, this.config.double_tap_action]),
    };
  }

  _alertKey(item, idx) {
    return JSON.stringify([item._entity_id, item.incident_id, item.identifier || null,
      item.identifier ? null : [item.headline, item.area, item.sent, idx]]);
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

  _dateProfileKey(hass = this.hass) {
    const { language, date_format, time_format, time_zone } = hass?.locale || {};
    return JSON.stringify([
      hass?.language, language, date_format, time_format, time_zone, hass?.config?.time_zone,
    ]);
  }

  _formatDateParts(date, locale, dateOptions, timeOptions) {
    const timeZone = this.hass?.locale?.time_zone === 'server' ? this.hass.config?.time_zone : undefined;
    const safeTimeOptions = timeOptions ? { ...timeOptions, timeZone } : null;
    if (safeTimeOptions && !Object.prototype.hasOwnProperty.call(safeTimeOptions, 'hour12')) {
      safeTimeOptions.hour12 = false;
    }
    const dateStr = dateOptions
      ? new Intl.DateTimeFormat(locale, { ...dateOptions, timeZone }).format(date)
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
    if (!changed.has('hass') || changed.size > 1) return true;
    const previous = changed.get('hass');
    if (!previous || !this.hass) return true;
    if (this._dateProfileKey(previous) !== this._dateProfileKey() ||
        previous.user?.id !== this.hass.user?.id ||
        previous.connected !== this.hass.connected ||
        previous.connection !== this.hass.connection ||
        Boolean(previous.callWS) !== Boolean(this.hass.callWS)) return true;
    // HA replaces state objects on changes. Skip normalization for unrelated updates.
    return this._configuredSources().some((source) => {
      const id = sourceId(this.config, source);
      return previous.states?.[id] !== this.hass.states?.[id] ||
        previous.entities?.[id] !== this.hass.entities?.[id];
    });
  }

  _t(key) {
    const lang = (this.hass?.language || this.hass?.locale?.language || 'en').toLowerCase();
    const dict = {
      en: {
        wrong_sensor: 'Wrong sensor. Check card settings.',
        confirm_action: 'Run action',
        action_failed: 'Action failed. Check the action, target, confirmation settings and your permissions.',
        no_alerts: 'No matching active alerts',
        offline: 'Disconnected. Showing last known information.',
        waiting: 'Waiting for updated information. Showing last known information.',
        test: 'Test feed', production: 'Live feed', unknown_environment: 'Unknown environment',
        available: 'Available', empty: 'No items', missing: 'Sensor missing. Check card settings.',
        unavailable: 'Cannot check this feed', invalid: 'Invalid sensor data',
        partial: 'Some items could not be displayed',
        filtered: 'No matches. Clear filters in card settings to see all items.',
        showing: 'Showing', of: 'of',
        configure: 'Choose a sensor in the card editor.',
        checked: 'Last successful check', exercise: 'Exercise', alert_kind: 'Alert',
        update_kind: 'Update', cancel_kind: 'Cancellation', unknown_kind: 'Unknown message type',
        issuer: 'Issued by', advice: 'Advice', message: 'Message',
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
        wrong_sensor: 'Fel sensor. Kontrollera kortets inställningar.',
        confirm_action: 'Kör åtgärden',
        action_failed: 'Åtgärden misslyckades. Kontrollera åtgärd, mål, bekräftelse och behörigheter.',
        no_alerts: 'Inga aktiva VMA i urvalet',
        offline: 'Frånkopplad. Visar senast kända uppgifter.',
        waiting: 'Väntar på uppdatering. Visar senast kända uppgifter.',
        test: 'Testflöde', production: 'Ordinarie flöde', unknown_environment: 'Okänd miljö',
        available: 'Tillgänglig', empty: 'Inga poster', missing: 'Sensorn saknas. Kontrollera kortets inställningar.',
        unavailable: 'Källan kan inte kontrolleras', invalid: 'Ogiltiga sensordata',
        partial: 'Vissa poster kunde inte visas',
        filtered: 'Inga träffar. Rensa filtren i kortets inställningar för att visa alla poster.',
        showing: 'Visar', of: 'av',
        configure: 'Välj en sensor i kortets redigerare.',
        checked: 'Senaste lyckade kontroll', exercise: 'Övning', alert_kind: 'Varning',
        update_kind: 'Uppdatering', cancel_kind: 'Avlysning', unknown_kind: 'Okänd meddelandetyp',
        issuer: 'Utfärdare', advice: 'Råd', message: 'Meddelande',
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
    return (dict[lang.split('-')[0]] || dict.en)[key] || key;
  }

  _normalizeConfig(config) {
    const normalized = migrateConfig(config);
    // Defaults
    if (normalized.show_header === undefined) normalized.show_header = true;
    if (normalized.show_source_filter === undefined) normalized.show_source_filter = true;
    if (normalized.show_icon === undefined) normalized.show_icon = true;
    if (normalized.severity_background === undefined) normalized.severity_background = false;
    if (normalized.vma_first === undefined) normalized.vma_first = false;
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

  static getStubConfig(hass, entities, entitiesFallback) {
    return {
      ...selectEntities(hass, entities, entitiesFallback),
      title: '',
      show_header: true,
      show_source_filter: true,
      show_icon: true,
      severity_background: false,
      icon: '',
      max_items: 0,
      vma_first: false,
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
