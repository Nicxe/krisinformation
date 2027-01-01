import { LitElement, html, css } from 'lit';
import { confirmByDefault } from './actions.js';
import { migrateConfig } from './config.js';
import { areaFilter, wrongFields } from './status.js';

const editorText = {
  wrong_sensor: ['Wrong sensor. Check the source selected for', 'Fel sensor. Kontrollera vald källa för'],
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
  vma_first: ['Prioritize VMA alerts', 'Prioritera VMA'],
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
  confirm_target: ['Ask before running', 'Fråga före körning'],
  sent: ['Sent / updated', 'Skickat / uppdaterat'],
  text: ['Text', 'Text'],
  divider: ['Details', 'Detaljer'],
  fields: ['Fields and order', 'Fält och ordning'],
  details_help: ['Fields below the line appear in the details.', 'Fält under linjen visas i detaljerna.'],
  up: ['Move up', 'Flytta upp'],
  down: ['Move down', 'Flytta ned'],
  icon_help: ['Leave blank to use the source icon.', 'Lämna tomt för att använda källans ikon.'],
  max_items_help: ['Use 0 to show all matching items.', 'Ange 0 för att visa alla matchande poster.'],
  vma_first_help: [
    'The card selects VMA alerts that match your filters first, then applies the item limit. Your sort order applies separately to VMA and other items. Grouping still applies.',
    'Kortet väljer först VMA som matchar dina filter och begränsar sedan antalet poster. VMA och övriga poster sorteras var för sig enligt ditt val. Grupperingen gäller fortfarande.',
  ],
  filter_severities_help: [
    'Leave empty for all levels. Include Unknown to show news and notices.',
    'Lämna tomt för alla nivåer. Välj även Okänd för att visa nyheter och notiser.',
  ],
  filter_areas_help: [
    'Match part of an area name on this card only. Add each name separately. Leave empty for all areas in your sensors.',
    'Sök på en del av områdets namn på kortet. Lägg till ett namn i taget. Lämna tomt för alla områden i sensorerna.',
  ],
  filter_sources_help: ['Leave empty for all selected sensors.', 'Lämna tomt för att visa alla valda sensorer.'],
};

export class KrisinformationAlertCardEditor extends LitElement {
  static properties = {
    hass: {},
    _config: {},
    _areaDraft: { state: true },
  };

  static styles = css`
    .container { padding: 8px 0 0 0; }
    .confirm-target {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      min-height: 44px;
      overflow-wrap: anywhere;
    }
    .meta-fields { margin: 16px 0; }
    .meta-fields h3 { margin: 0; font-size: 1rem; }
    [role=alert] { color: var(--error-color, currentColor); overflow-wrap: anywhere; }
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
    // Keep an unfinished row when HA echoes our other edits.
    if (JSON.stringify(this._config?.filter_areas) !== JSON.stringify(config?.filter_areas)) {
      this._areaDraft = undefined;
    }
    this._config = migrateConfig(config);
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
      { name: 'vma_first', selector: { boolean: {} } },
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
      { name: 'filter_areas', selector: { text: { multiple: true } } },
      { name: 'filter_sources', selector: { select: {
        multiple: true, options: options('vma', 'news', 'notices'),
      } } },
      { name: 'collapse_details', selector: { boolean: {} } },
    ];
    const actionNames = ['tap_action', 'double_tap_action', 'hold_action'];
    const schemaActions = actionNames
      .map((name) => ({ name, selector: { ui_action: {
        actions: ['none', 'more-info', 'navigate', 'url', 'perform-action'],
      } } }));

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
      vma_first: this._config.vma_first === true,
      sort_order: this._config.sort_order || 'time_desc',
      date_format: this._config.date_format || 'locale',
      group_by: this._config.group_by || 'none',
      filter_severities: this._config.filter_severities || [],
      filter_areas: this._areaDraft ? [...this._areaDraft] : areaFilter(this._config.filter_areas),
      filter_sources: this._config.filter_sources || [],
      collapse_details: this._config.collapse_details !== undefined ? this._config.collapse_details : true,
      show_area: this._config.show_area !== undefined ? this._config.show_area : true,
      show_type: this._config.show_type !== undefined ? this._config.show_type : true,
      show_severity: this._config.show_severity !== undefined ? this._config.show_severity : true,
      show_sent: this._config.show_sent !== undefined ? this._config.show_sent : true,
      show_details: this._config.show_details !== undefined ? this._config.show_details : true,
    };
    // Keep an omitted action distinct from a saved empty object. Only the
    // action form receives action values, without filling in missing keys.
    const actions = Object.fromEntries(actionNames
      .filter((name) => Object.hasOwn(this._config, name))
      .map((name) => [name, this._config[name]]));

    const filledOrder = this._metaOrder();
    const wrong = wrongFields(this.hass, this._config);

    return html`
      <div class="container">
        ${wrong.length ? html`<div role="alert">${this._text('wrong_sensor')} ${wrong.map((field) => this._text(field)).join(', ')}.</div>` : null}
        <ha-form
          .hass=${this.hass}
          .data=${data}
          .schema=${schemaTop}
          .computeHelper=${this._computeHelper}
          .computeLabel=${this._computeLabel}
          @value-changed=${(ev) => this._valueChanged(ev, data, schemaTop)}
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
          .data=${actions}
          .schema=${schemaActions}
          .computeLabel=${this._computeLabel}
          @value-changed=${(ev) => this._valueChanged(ev, actions, schemaActions)}
        ></ha-form>
        ${actionNames.map((name) => {
          const action = actions[name];
          if (!confirmByDefault(action) ||
              (action.confirmation !== undefined && typeof action.confirmation !== 'boolean')) return null;
          const label = `${this._text('confirm_target')} · ${this._text(name)}`;
          return html`<div class="confirm-target">
            <span>${label}</span>
            <ha-switch data-confirm-action=${name} aria-label=${label}
              .checked=${action.confirmation !== false}
              @change=${(event) => this._setConfirmation(name, event.currentTarget.checked)}
            ></ha-switch>
          </div>`;
        })}
      </div>
    `;
  }

  _setConfirmation(name, checked) {
    const action = this._config[name];
    if (!confirmByDefault(action) || typeof checked !== 'boolean' ||
        (action.confirmation !== undefined && typeof action.confirmation !== 'boolean')) return;
    this._config = { ...this._config, [name]: { ...action, confirmation: checked } };
    this.dispatchEvent(new CustomEvent('config-changed', { detail: { config: this._config } }));
  }

  _valueChanged = (ev, displayed, schema) => {
    if (!this._config || !this.hass) return;
    const value = ev.detail?.value || {};
    const changes = {};
    let editedAreas = false;
    for (const [name, field] of Object.entries(value)) {
      // ha-form can send its full data object for a single-field edit. Keep
      // absent fields absent and never apply defaults from the other form.
      if (schema && !schema.some((entry) => entry.name === name)) continue;
      if (displayed && JSON.stringify(displayed[name]) === JSON.stringify(field)) continue;
      if (name === 'filter_areas') {
        if (field != null && typeof field !== 'string' && !Array.isArray(field)) continue;
        editedAreas = true;
        // Only the legacy single text input splits on commas.
        const values = typeof field === 'string' ? field.split(',').map((s) => s.trim()) : field;
        const areas = areaFilter(values);
        this._areaDraft = Array.isArray(field) && areas.length !== field.length ? [...field] : undefined;
        if (JSON.stringify(areas) !== JSON.stringify(this._config.filter_areas ?? [])) {
          changes.filter_areas = areas;
        }
      } else {
        changes[name] = field;
      }
    }
    if (editedAreas && !Object.keys(changes).length) return;
    const next = { ...this._config, ...changes };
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
