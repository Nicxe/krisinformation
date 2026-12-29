import { css } from 'lit';

export const styles = css`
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
    min-inline-size: 0;
  }

  ha-card {
    display: block;
    container: kris-card / inline-size;
    overflow-wrap: anywhere;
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
  .source-statuses {
    display: grid;
    gap: 5px;
    margin-bottom: 10px;
    font-size: .86em;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  .source-status, .message-kind {
    display: flex;
    align-items: baseline;
    gap: 3px 8px;
    flex-wrap: wrap;
  }
  .source-status:not([data-status="available"]):not([data-status="empty"]) {
    border-inline-start: 3px solid var(--warning-color, #b45d00);
    padding-inline-start: 8px;
  }
  .environment, .message-kind { font-weight: 600; }
  .test, .unknown_environment {
    border: 1px solid currentColor;
    border-radius: 4px;
    padding-inline: 5px;
    text-transform: uppercase;
    font-size: .9em;
  }
  .checked, .issuer { color: var(--secondary-text-color); }
  .checked { margin-inline-start: auto; font-variant-numeric: tabular-nums; }
  .message-kind, .issuer { font-size: .88em; }
  .advice {
    border-inline-start: 3px solid var(--kris-accent);
    padding-inline-start: 8px;
    margin-block: 4px;
    line-height: 1.45;
  }
  .source-filter {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 0 0 10px;
  }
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
    max-inline-size: 100%;
    overflow-wrap: anywhere;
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
    grid-template-columns: auto minmax(0, 1fr);
    gap: 12px;
    align-items: start;
    padding: 12px;
    border-radius: var(--kris-alert-border-radius, 8px);
    border: 1px solid var(--divider-color);
    background: var(--card-background-color);
    position: relative;
    cursor: pointer;
    touch-action: manipulation;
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
    overflow-wrap: anywhere;
    align-self: stretch;
    -webkit-user-select: text;
    user-select: text;
  }
  .content:only-of-type { grid-column: 1 / -1; }
  /* In compact layout, don't stretch the content; let the grid center it precisely */
  .content.compact {
    align-self: center;
  }
  .title {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    min-width: 0;
  }
  .headline {
    font-weight: 600;
    white-space: normal;
    overflow-wrap: anywhere;
    flex: 1 1 11rem;
    min-width: 0;
  }
  .source-badge {
    flex: 0 0 auto;
    border: 1px solid color-mix(in srgb, var(--kris-accent) 42%, var(--divider-color));
    border-radius: 999px;
    color: var(--primary-text-color);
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
    line-height: 1.35;
  }
  .meta {
    color: var(--secondary-text-color);
    font-size: 0.9em;
    display: flex;
    flex-wrap: wrap;
    gap: 8px 12px;
  }
  /* The whole row handles pointer gestures. Keep the keyboard button in the
     top padding so the browser can still select the headline, advice and text. */
  .row-action {
    position: absolute;
    inset: 0 0 auto;
    width: 100%;
    height: 10px;
    padding: 0;
    cursor: pointer;
    border: 0;
    background: transparent;
  }
  .alert:has(> .row-action:focus-visible), .details-toggle:focus-visible, .source-link:focus-visible {
    outline: 2px solid var(--primary-color, currentColor);
    outline-offset: 2px;
  }
  .alert:has(> .row-action:focus-visible) > .row-action { outline: none; }
  .details-toggle {
    background: transparent;
    border: none;
    padding: 4px;
    font: inherit;
  }
  .action-error { color: var(--error-color, currentColor); padding: 8px; }
  .details { margin-top: 6px; overflow-wrap: anywhere; }
  .details-text { white-space: pre-line; }
  .source-link { display: block; width: fit-content; color: var(--primary-color); padding-block: 4px; }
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
    max-inline-size: 100%;
    margin-inline-start: auto;
  }
  .toggle-col.compact {
    align-items: center;
  }
  /* Compact toggle when placed in the right column (prevents it from consuming an extra line) */
  .details-toggle.compact {
    margin: 0;
    font-size: 0.9em;
    overflow-wrap: anywhere;
  }
  .item-limit { font-size: .9em; font-variant-numeric: tabular-nums; }
  .item-limit, .empty {
    color: var(--secondary-text-color);
    padding: 8px var(--kris-alert-outer-padding, 0px);
  }

  @container kris-card (max-width: 480px) {
    .title { align-items: baseline; }
    .headline { flex-basis: 100%; }
    .checked { margin-inline-start: 0; width: 100%; }
    .alert { gap: 9px; padding: 11px 10px; }
    .icon { width: 28px; height: 28px; }
    .source-chip { padding: 4px 9px; }
  }
  @container kris-card (max-width: 260px) {
    .alert { gap: 6px; }
    .icon { width: 24px; height: 24px; margin-inline-start: 0; }
  }
`;
