# Krisinformation

![HACS](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=)
![Maintenance](https://img.shields.io/maintenance/yes/2026)
![GitHub last commit](https://img.shields.io/github/last-commit/Nicxe/krisinformation)
![GitHub stars](https://img.shields.io/github/stars/Nicxe/krisinformation)
![GitHub downloads](https://img.shields.io/github/downloads/nicxe/krisinformation/latest/total)

Krisinformation brings verified Swedish crisis information into Home Assistant. VMA alerts come from [Sveriges Radio (SR)](https://vmaapi.sr.se/index.html?urls.primaryName=v3). News and notices come from [Krisinformation.se’s open data API](https://www.krisinformation.se/om-krisinformation.se/oppen-data/).

The repository contains both the Home Assistant integration and the bundled `krisinformation-alert-card.js` Lovelace card.

[![GitHub Sponsors](https://img.shields.io/badge/Support-GitHub%20Sponsors-30363d?logo=github)](https://github.com/sponsors/Nicxe) [![Buy Me a Coffee](https://img.shields.io/badge/Alternative-Buy%20Me%20a%20Coffee-fdd734?logo=buy-me-a-coffee)](https://buymeacoffee.com/niklasv)

## Data sources

| Content | Source | Default refresh | Home Assistant output |
| --- | --- | --- | --- |
| VMA | Sveriges Radio VMA API v3 | 60 seconds | Count sensor, active binary sensor, lifecycle events |
| News | Krisinformation API v3 `/news` | 10 minutes | Count sensor, normalized items, lifecycle events |
| Notices | Krisinformation API v3 `/notices` | 5 minutes | Count sensor, normalized items, lifecycle events |

Each source accepts complete HTTP 200 responses from its configured HTTPS endpoint, up to 4 MiB after decompression. A redirect, partial response or larger body makes that source unavailable until a valid response arrives. Its previous data remains available for comparison.

News marked as test content is excluded locally even if the server ignores the request filter. News and notices with the same identifier within one feed count once. The newest update wins, using the publication date for news without an update date. Conflicting latest versions, ambiguous dates or inconsistent test flags invalidate the response for that source.

If a later poll returns changed content with an earlier edit time, the integration keeps the current article for one poll. The same older edit on the next successful poll is accepted as a possible correction. This can delay a correction by one refresh interval. No extra request is made. See [content comparison details](docs/compatibility.md#automation-events-and-payloads).

If a previously public news ID appears only as a test, its removal event uses `filtered_out` and `confirmed: false`. It carries the previous public revision without any exercise text. If the ID is absent from the response, the reason is `not_in_feed`.

For HTTP 429 or 503, each source honors `Retry-After` in seconds or as an HTTP date. A short wait never speeds up polling. Missing or unusable instructions trigger an increasing delay of up to 15 minutes. A valid longer wait takes precedence. Manual refresh and reloading the same entry respect the pause. The pause is held in memory until a successful request, entry removal or a full Home Assistant restart.

The integration deliberately does not use Krisinformation's editorial `/notifications` endpoint because Krisinformation is retiring it on 21 September 2026. The supported `/notices` endpoint is used instead.

## Installation

### HACS (recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Nicxe&repository=krisinformation&category=integration)

You can also add `https://github.com/Nicxe/krisinformation` manually in HACS as an integration.

Select **Download** in HACS, restart Home Assistant and refresh the browser. When upgrading, take a full backup first. Keep the existing integration entry and dashboard cards.

### Manual installation

1. Download the **krisinformation.zip** asset from the [release](https://github.com/Nicxe/krisinformation/releases). The source code download has a different layout.
2. Take a full backup before upgrading. Extract the files to an empty staging directory. The archive has `manifest.json`, `__init__.py`, `translations/` and `www/` at its root.
3. Put the complete contents in `config/custom_components/krisinformation/`. On an upgrade, move the previous component directory outside `custom_components` first. Check that the manifest is directly at `config/custom_components/krisinformation/manifest.json`.
4. Restart Home Assistant and refresh the browser. For an existing installation, check the [migration notes](MIGRATION.md) before enabling alert automations again.

Add the integration with this button:

<p>
  <a href="https://my.home-assistant.io/redirect/config_flow_start?domain=krisinformation" class="my badge" target="_blank">
    <img src="https://my.home-assistant.io/badges/config_flow_start.svg" alt="Add Krisinformation to Home Assistant">
  </a>
</p>

You can also use **Settings > Devices & services > Add integration** and search for Krisinformation.

## Configuration and filtering

The location selection has source-specific precision:

- VMA continues to use the selected municipality or county directly against the SR API.
- Krisinformation news and notices use county-level filtering. A selected municipality is automatically mapped to its county.
- **Include national content** controls items tagged for all of Sweden.
- **Include content without a geographic tag** controls items where Krisinformation supplies no area. This is enabled by default because geographic tagging is not complete for every item.

The integration options also control whether news and notices are enabled, the number of news-history days, the maximum displayed items per source, language, VMA severity, the separate list of VMA updates and cancellations, and the SR production/test environment. Polling intervals are managed by the integration and are not user configurable.

Krisinformation also republishes SMHI weather warnings as notices. **Include SMHI weather warnings in notices** is enabled by default so the integration remains complete when used on its own. Turn it off during setup or later under **Settings > Devices & services > Krisinformation > Configure** when the dedicated SMHI Alerts integration supplies your weather warnings. The filter is applied before sensor state and lifecycle events are created, so disabling it removes duplicates from dashboards, templates, and automations rather than only hiding them in the bundled card.

Only notices explicitly identified by Krisinformation with an SMHI warning layout are filtered. Weather-related editorial news remains available in the news sensor. If Krisinformation changes the layout metadata, an unrecognized item remains visible instead of being silently discarded.

Existing installations migrate automatically. The original VMA entity IDs are retained, even if the configured location changes.

## Entities

Entity IDs depend on your configured name and location. Use the state in automations and the attributes to read the messages.

| Entity | State | Attributes |
| --- | --- | --- |
| VMA count | Number of active VMA incidents matching your settings | `alerts` contains the current revision of each incident |
| Active VMA | `off` (Safe) for zero matches, `on` (Unsafe) for one or more | Same `alerts` list |
| News and notices | One count per enabled source, limited by your filters and maximum items | `items` contains the list, `latest` the newest item or `null` |
| Any of these | `unavailable` means Home Assistant cannot confirm the current state | Treat any previous messages as potentially out of date |

Both VMA entities count an updated warning while it remains active. Cancellations and control messages never count. When the option to show updates and cancellations is enabled, `messages` contains the selected updates and cancellations in the current response. Otherwise it is an empty list. Use `incident_id` to distinguish incidents and `identifier` for the individual CAP message. See the [migration guide](MIGRATION.md#vma-incident-counting) for older templates.

The order of `alerts` is not a priority or recency guarantee. Avoid using `alerts[0]` as the newest or most severe warning. Loop over all active incidents or select the intended `incident_id`. One CAP message can describe more than one incident.

A malformed feed makes both VMA entities unavailable. A repeated SR timestamp is valid. Check for `unavailable` before using a zero count in an automation.

If SR alternates between two empty lists a few seconds apart, the integration can keep a previously confirmed zero and `off` for up to two polls within 150 seconds. The timestamp may go back by at most six seconds. Both lists must be empty before filtering. The dashboard keeps the original confirmation time. This cannot clear an active warning or restore availability after an error.

An isolated regression of up to three seconds with unchanged data and warnings still uses the usual confirmation request. A new public Actual alert, update or cancellation in a response up to six seconds behind can also trigger a confirmation. This extra request waits three seconds and is limited to once every five minutes per entry and VMA environment. Only a valid response at or after the last accepted SR time can change a warning. If confirmation fails, both entities become unavailable. [Timing limits and recovery](docs/compatibility.md) explain the details.

The last accepted SR time follows the same entry, area and environment across reloads and normal restarts. If VMA is the only enabled source and the first response is older, Home Assistant retries setup. If another source works, it stays available while VMA recovers. [Storage and restart behavior](docs/compatibility.md) explains the limits after a power loss.

News can include several days of history. An item in the list does not necessarily mean an emergency is ongoing. If one feed is down at startup, the other enabled feeds can still load. The affected entities remain unavailable until their source recovers. Home Assistant retries setup automatically if every enabled feed fails. Disabled news or notice feeds make no API requests.

A problem loading saved article history starts a silent comparison in memory. Sensors can still update. Check local storage before reloading the entry, since changes while offline may be unavailable when history cannot be read.

News and notice items include text, dates, areas and links. Notices also include `is_smhi_weather_warning`. The lists and `latest` are available in dashboards and templates but excluded from recorder history.

### Troubleshoot a missing feed

Download diagnostics from the integration entry under **Settings → Devices & services**. Under `data.sources`, check `enabled`, `environment` and `last_success` before using `count`. A failed request retains the last known count. An unknown count is null. Each source reports attempt, success and failure times in UTC since the entry loaded. These times stay out of entity attributes so unchanged polls do not generate state changes.

- `older_snapshot` means SR supplied a timestamp older than the accepted response. Recovery is automatic on the next valid current response. A repeated timestamp is valid. If SR's clock runs ahead, a correction still at or ahead of Home Assistant's time is allowed only when both the data and the resulting warnings are unchanged since the last successful check. This never lowers the saved time.
- VMA diagnostics under `older_snapshots` show the total, current and longest runs of older responses since the entry loaded. `different` counts those whose known CAP fields differed from the last accepted feed, across all languages. `last_lag_seconds` and `last_content_changed` describe the most recent older response, including an empty response that left the entities available. If only a stored time was available for that comparison, `last_content_changed` is null and `different` does not increase.
- `rechecks` counts extra requests and `confirmed` counts those that returned a valid current response. If both responses are older, they count as two older responses and one failed check. The dashboard keeps showing the time of the last successful check until a response is accepted.
- `rate_limited` or `unavailable` can include a `retry_at` deadline. This is the earliest permitted request. The actual poll may run later.
- `retry_over_24h` means more than a day remains. Compare the UTC deadline with the provider's service information and check the Home Assistant clock. Even a mistaken but valid deadline can keep that feed unavailable for a long time. The integration checks the remaining wait locally in steps of at most one day and sends no early requests. Dates outside the UTC range use the normal fallback delay.
- The VMA version fields and warning flag describe the last HTTP response. No warning text is copied. A false `storage_healthy` means content history may be incomplete on restart.
- Under VMA, `revision_storage_healthy` covers the saved incident history and `source_time_storage_healthy` covers the feed clock. If either is false, check local storage. Reloading retains accepted boundaries in memory. A restart can recover only what was successfully saved and is still readable.

The integration omits settings, location and article text from its diagnostic data. Home Assistant adds system information, component versions, identifiers and repair details to the download. Review the complete file before sharing.

## Lovelace card

The card and visual editor include Lit in [one local module](frontend/README.md). They can load without an external script host. The integration copies its bundled card to `config/www/krisinformation-alert-card.js` and maintains a cache-busted Lovelace module resource automatically. Reload the browser once after installing or updating.

Add **Custom: Krisinformation Alert Card** in the dashboard editor. The original single VMA entity configuration remains supported. To create a combined source-aware feed, select the VMA, news, and notices entities in the visual editor or use YAML:

```yaml
type: custom:krisinformation-alert-card
entity: sensor.krisinformation_hela_sverige
news_entity: sensor.krisinformation_hela_sverige_news
notices_entity: sensor.krisinformation_hela_sverige_notices
title: Krisinformation
show_source_filter: true
filter_sources:
  - vma
  - news
  - notices
group_by: none
max_items: 10
```

The source chips switch the visible feed without changing the integration settings. Each count includes items that match the card's source, severity and area filters before the display limit. A dash means a count is unavailable. **All** counts the readable sources. The card indicates when additional matches are hidden. Set `max_items: 0` to see every match.

With **Prioritize VMA alerts** (`vma_first: true`), matching VMA alerts get the available slots first. For example, with one slot an older VMA can appear ahead of a newer article. Your chosen sort order still applies within VMA and within the other items. Filters and the selected chip always apply. Leave priority off to keep the previous behavior.

Grouping applies to the selected rows. Source groups appear in the order **VMA, News, Notices**. Leaving the icon override blank uses a source-specific icon.

### Reading the feed status

Each configured source has a status. An empty VMA feed means no active alerts matched the integration settings. A missing sensor, unavailable feed, unknown state, invalid data and a card filter with no matches have separate messages. Other working feeds remain visible. If the editor cannot identify one installation unambiguously, select the sensors yourself.

If only some items are readable, the card shows them with a warning and counts only readable matches. A news article or notice needs text or a usable link to take a place on the card. Sensor counts and automation events are unaffected. A dash means the card cannot determine a count for that source.

If you see **Wrong sensor**, check each field in the card editor. A sensor selected for both news and notices appears at most once. The card uses the source identified by Home Assistant, even if a filter hides it. If that information is missing and `filter_sources` allows only one of the two, the card uses that field. If both are allowed it uses News. Switching chips leaves the source and your saved settings intact.

The VMA label distinguishes the test feed, live feed and an unknown environment. An exercise also has its own label. With details enabled, instructions stay visible when the row is collapsed. If there are no separate instructions the card displays the message. Times follow the Home Assistant profile and its selected time zone.

**Last successful check** shows when the integration last fetched that source successfully. Item times describe the messages themselves. While the dashboard is open and visible, the card asks Home Assistant for in-memory timestamps about once per minute. This does not refresh the remote feeds or write to Recorder. Only readable, registered Krisinformation sensors qualify. If timestamps are unavailable, including with an older integration, the card still works from sensor states.

If the dashboard disconnects, the card marks existing rows as last known information and replaces counts with a dash. After reconnecting, it waits for Home Assistant to refresh each sensor before showing its status as current. A timestamp alone cannot confirm which warnings are active.

The card clears old timestamps when the connection drops or a local check takes more than ten seconds. It checks again after reconnecting when the dashboard is visible.

### What the card looks like

These screenshots use fictional data. The first shows all three sources with details expanded. The second shows the same card on a phone after selecting **VMA**.

![Demo card with one VMA exercise, one news article and one notice](docs/images/card-sources.png)

![Mobile demo card with only the VMA exercise visible](docs/images/card-vma-mobile.png)

### Choose what appears

- **At setup**, choose the municipality or county that supplies your sensors. For example, Lund selects local VMA messages and county-level content for Skåne. A minimum VMA severity of **Severe** includes **Severe** and **Extreme** in the sensors. The test feed replaces live VMA messages. It uses separate events, but sensor state automations can still run. Alerts with unknown severity remain visible because they cannot be ranked safely.
- **On the card**, leave a filter empty to include all values. The area filter matches part of the area text already in the sensors, so entering `Lund` can hide items labelled only `Skåne`. News and notices use **Unknown** for severity. Include it when filtering if you want to keep those sources visible.
- **In the area filter**, add one value per area. Empty rows are ignored. Remove all values to show every area. A comma inside a name stays part of that value. In YAML, `filter_areas: ["Testby, South"]` matches one phrase, while `filter_areas: ["Testby", "South"]` matches either part.
- **Under Fields and order**, use the switches to choose which fields appear. Move a field below the **Details** line to put it in the expandable part of each item.

Consecutive items have a consistent 8-pixel gap, including items inside the same group. Advanced themes or card styling can override this through the `--kris-alert-item-gap` CSS variable.

### Card actions and links

Tap a row or use Enter or Space to open the corresponding entity. The visual editor can also configure navigation, a URL, an action or no action. A hold requires a configured hold action. Expanding details and following links are separate controls.

| Saved `double_tap_action` | Result of a double tap on one row |
| --- | --- |
| Omitted | Runs the single tap once |
| `{}` or `{action: more-info}` | Opens the row's entity once |
| `{action: none}` | Does nothing |
| A configured double-tap action | Runs only that action, subject to its own confirmation |

Drag across text to copy it without triggering the row action. In Chromium, double-clicking a word may both select the word and run the double-tap action. Rows wrap to fit the card, including narrow columns on a wide dashboard.

For a dashboard popup, use `action: navigate` with a quoted fragment such as `navigation_path: "#vma-popup"`. This keeps the current dashboard path and query. The second press of a double tap must start within 250 ms of the first release. A press lasting at least 500 ms counts as a hold.

For service actions use `perform-action`, `perform_action`, `data` and `target`. Older `call-service`, `service` and `service_data` configurations remain supported. Specify a single, unambiguous destination. For a service that requires a target, omitting it or combining conflicting destinations blocks the call. For a service without a target, Home Assistant must provide its service description.

Legacy `call-service` supports a list or a comma-separated string such as
`light.hall, light.desk` in `service_data.entity_id`. Each ID must be valid.
Home Assistant accepts mixed case in both formats. Only a string can
have spaces around the IDs. The card sends the original values.
Leave out `target` when the IDs are in the service data. Empty entries,
mixing `all` with individual IDs and unsupported `target.exclude` settings
block the entire action.

Home Assistant's editor can save an empty `target: {}` for a service that
has no target. The card checks the service description before accepting it.
If the service requires `data.entity_id`, as `homeassistant.update_entity`
does, a `perform-action` can include one entity ID or a list of IDs there.
Other destinations in the data block the call when `target: {}` is present.
For legacy `service_data.entity_id`, omit the empty `target` field.

```yaml
tap_action:
  action: more-info
hold_action:
  action: perform-action
  perform_action: light.turn_on
  target:
    entity_id: light.hall
  confirmation:
    text: Turn on the hall light?
```

The card uses a browser confirmation for `true` or a configuration with text, title and optional user exemptions. Unsupported confirmation fields such as custom button labels prevent execution. If an action fails, check your permissions and the saved action. News and alerts appear as plain text with separate HTTPS links. The notification example uses the fixed official site.

Every `perform-action` asks before running by default, including scripts without a target. The same default applies to a saved `call-service` that uses `perform_action` without `service`. After checking the service, data and any targets, you can turn off **Ask before running** for that action in the card editor or explicitly set `confirmation: false`. Existing confirmation rules and user exemptions take precedence.

### Card installation and recovery

Sensor setup continues if the card cannot be installed. For a missing card, check the Home Assistant logs, the bundled file and write access to `config/www`. The directory serves public files. Keep private information out of it. If a custom file already uses this name, back it up and move it before retrying. Restart Home Assistant after fixing file access.

When the integration creates `www` for the first time, it can serve the single bundled module at `/krisinformation-static/krisinformation-alert-card.js` for that boot. The next normal start uses `/local/krisinformation-alert-card.js`. In storage mode, review **Dashboard resources** if the log warns about duplicate modules. Keep one current module. The integration leaves extra resources in place.

If you manage resources in YAML, keep your resource list and add this single item under `lovelace.resources` after confirming the file is available under `/local`. Restart first if the directory was just created. Update the version query when installing a new build.

```yaml
- url: /local/krisinformation-alert-card.js?v=1
  type: module
```

### Show the card only when a source has items

Edit the card and open **Visibility > Add condition**. Choose the sources you want to check:

- **VMA only** — choose **Entity state** and check whether the active VMA binary sensor is `on`. You can also check whether the VMA count is above `0`.
- **News or notices only** — choose **Entity numeric state**, select the news or notices count and set **Above** to `0`.
- **Any of several sources** — add one **Or** group with a numeric condition above `0` for each count. Separate conditions outside the group must all match.

This example shows the card when any of the three counts is positive. Replace the entity IDs in both places and remove any unused sources and their conditions.

```yaml
type: custom:krisinformation-alert-card
entity: sensor.krisinformation_hela_sverige
news_entity: sensor.krisinformation_hela_sverige_news
notices_entity: sensor.krisinformation_hela_sverige_notices
visibility:
  - condition: or
    conditions:
      - condition: numeric_state
        entity: sensor.krisinformation_hela_sverige
        above: 0
      - condition: numeric_state
        entity: sensor.krisinformation_hela_sverige_news
        above: 0
      - condition: numeric_state
        entity: sensor.krisinformation_hela_sverige_notices
        above: 0
```

Save and exit edit mode to test. Inside a stack or grid, wrap the card in a [Conditional card](https://www.home-assistant.io/dashboards/conditional/) and use the same conditions.

Counts reflect the integration's filters. The card's own filters can still hide items. News and notices can remain after an incident ends. An `unavailable` sensor does not satisfy the condition, so a hidden card cannot confirm that there are no alerts.

## Events and notifications

Sensors show what is available now. Events tell automations what changed. To receive a notification, create an automation that listens for the event you want.

| Source | New | Updated | Removed/cancelled |
| --- | --- | --- | --- |
| VMA | `krisinformation_new_alert` | `krisinformation_updated_alert` | `krisinformation_canceled_alert` |
| News | `krisinformation_new_news` | `krisinformation_updated_news` | `krisinformation_removed_news` |
| Notices | `krisinformation_new_notice` | `krisinformation_updated_notice` | `krisinformation_removed_notice` |

Keep at least one VMA entity enabled for scheduled VMA updates, even when your automation listens only to events. You can hide the entity from your dashboard. A listener on the event bus alone does not keep the feed polling.

### Match a particular installation

All lifecycle events carry `config_entry_id`, `source` (`vma`, `news`, `notices`), `environment` (`production` or `test`), `identifier`, `incident_id` (null for content), `revision`, `reason` and `confirmed`. Test VMA has [separate event names](#try-the-sensors-and-card-with-srs-test-feed). The two content feeds always use `production`.

A national warning can reach multiple entries. To notify for just one entry, copy its `config_entry_id` from the event in **Developer Tools → Events** and match it in the trigger. Replace the sample ID below. The queued mode lets two different incidents run in sequence if the first action is still busy.

```yaml
alias: "Krisinformation warnings for one entry"
mode: queued
max: 20
triggers:
  - trigger: event
    event_type:
      - krisinformation_new_alert
      - krisinformation_updated_alert
    event_data:
      config_entry_id: "REPLACE_WITH_YOUR_ENTRY_ID"
      source: vma
      environment: production
      confirmed: true
actions:
  - action: persistent_notification.create
    data:
      notification_id: "vma_{{ trigger.event.data.config_entry_id }}_{{ trigger.event.data.incident_id }}"
      title: "{{ trigger.event.data.info.event or 'VMA' }}"
      message: "{{ trigger.event.data.info.description }}"
```

The notification ID keeps one visible notification per entry and incident. An update can be the first message you receive. This example replaces the visible text on an update. It does not dismiss a notification automatically.

To detect repeated deliveries within a short time window, remember the combination of `config_entry_id`, `source`, `environment`, event type, `reason`, incident or content ID and `revision`. Use `incident_id` for VMA and `identifier` for news and notices. Treat revisions as opaque. Omit the entry ID only if you deliberately combine identical national messages across entries. A crash or failed save after publication may repeat an event. Delivery to the event bus cannot guarantee that an automation or phone received a message.

| VMA event in production | Reason | Meaning |
| --- | --- | --- |
| `krisinformation_new_alert`, `krisinformation_updated_alert`, `krisinformation_canceled_alert` | `new`, `updated`, `canceled` | Confirmed CAP message |
| `krisinformation_translated_alert` | `translated` | Requested translation arrived for the same message. The selected language changed without a second new alert. |
| `krisinformation_missing_alert` | `missing` | Previous active incident no longer present in the eligible feed |
| `krisinformation_expired_alert` | `expired` | Validity ended |

The last two events carry the previous message with `confirmed: false`. Never use them as an official all-clear. In test mode the corresponding names are `krisinformation_test_translated_alert`, `krisinformation_test_missing_alert` and `krisinformation_test_expired_alert`.

**After startup or reload**, the first successful VMA check shows matching alerts in the sensors without announcing them as new. Check the sensors if you need to know about an incident already in progress. For news and notices, the integration remembers previously seen items, so changes made while Home Assistant was offline can trigger events. Changing the area or enabling a source starts a fresh comparison.

During startup, news and notices wait for Home Assistant to finish starting before publishing changes. Only the latest successful snapshot per source is compared. Reloading keeps the comparison history. Permanently removing the entry clears it. [Read about the one-time history upgrade](MIGRATION.md#news-and-notice-history).

### Track the end of a period with active warnings

Replace the binary sensor ID with your own. This records a direct transition from active to inactive in the production feed. A transition from `unavailable` to `off` after a network error will not trigger it. A zero count can also result from expiry, a changed filter or a missing warning. Only an explicit cancellation confirms that an authority canceled a particular incident.

```yaml
alias: "Krisinformation active count returned to zero"
mode: queued
triggers:
  - trigger: state
    entity_id: binary_sensor.krisinformation_aktiva_vma_hela_sverige
    from: "on"
    to: "off"
conditions:
  - condition: template
    value_template: >-
      {{ trigger.from_state.attributes.get('environment') == 'production'
         and trigger.to_state.attributes.get('environment') == 'production' }}
actions:
  - action: persistent_notification.create
    data:
      title: "Krisinformation"
      message: "No active warnings currently match this sensor. Check the official status."
```

### Mobile notification for a new VMA

In the automation editor, choose **Manual event received** and enter `krisinformation_new_alert` as the event type. To use either mobile example below, create a new automation, choose **Edit in YAML**, paste the example and replace both `REPLACE_WITH_YOUR_ENTRY_ID` and `notify.mobile_app_your_phone`.

Each mobile example has its own [Home Assistant queue](https://www.home-assistant.io/docs/automation/modes/). The limit of 50 includes the running notification and up to 49 waiting. If a call takes five seconds, the last of 50 may wait over four minutes. When the queue is full, Home Assistant logs a warning and drops the incoming run. Other automations can still receive the event. The integration does not replay it on the next poll.

An accepted run does not confirm delivery to a phone. For frequent news bursts or a slow service, consider a single summary of current articles. Keep urgent warnings in a separate automation. To apply these limits to existing copies, edit each automation yourself.

SR uses the Common Alerting Protocol (CAP) for VMA messages. The automation reads the alert text from `trigger.event.data.info.description`. Other useful fields under `info` are `headline`, `instruction` and `severity`. Some fields can be empty, so the example provides fallback text.

```yaml
alias: "Krisinformation new VMA"
mode: queued
max: 50
max_exceeded: warning
triggers:
  - trigger: event
    event_type: krisinformation_new_alert
    event_data:
      config_entry_id: "REPLACE_WITH_YOUR_ENTRY_ID"
      source: vma
      environment: production
      confirmed: true
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ trigger.event.data.info.headline | default('VMA', true) }}"
      message: >-
        {{ trigger.event.data.info.description
           | default('Check Krisinformation.se for details.', true) }}
```

VMA events cover the selected area regardless of minimum sensor severity and the optional `messages` list. Only an explicit SR cancellation triggers `krisinformation_canceled_alert`. An incident can also expire or disappear from the feed without an official cancellation. To limit notifications by severity, add a condition on `trigger.event.data.info.severity`.

### Mobile notification for a news article

New and updated news and notice events include `source` (`news` or `notices`) and fields such as `headline`, `preamble` and `body_text`. They follow the integration’s content filters before the item limit is applied. New and updated items carry `reason` of `new` or `updated`. Removed events keep `source`, `identifier` and the last known revision without article text. They carry `confirmed: false`. A `filtered_out` item still exists in the response but fails a local filter. For `not_in_feed`, the provider response no longer contains the item. A rolling news window can cause this. No deletion is assumed.

```yaml
alias: "Krisinformation new article"
mode: queued
max: 50
max_exceeded: warning
triggers:
  - trigger: event
    event_type: krisinformation_new_news
    event_data:
      config_entry_id: "REPLACE_WITH_YOUR_ENTRY_ID"
      source: news
      environment: production
      confirmed: true
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ trigger.event.data.headline | default('Krisinformation.se', true) }}"
      message: >-
        {{ trigger.event.data.preamble
           or trigger.event.data.push_message
           or trigger.event.data.body_text
           or 'Read the news on Krisinformation.se' }}
      data:
        url: "https://www.krisinformation.se/"
```

## Testing

Use a separate Home Assistant test instance without real alert automations.

### Try the VMA automation on demand

1. Copy the **Mobile notification for a new VMA** example into a new automation. Set `event_type` to `krisinformation_demo_vma`, remove the entire `event_data` filter from this demo copy and change `action` to `persistent_notification.create` before saving.
2. Open [Settings > Tools > Events](https://my.home-assistant.io/redirect/tools_events) and enter `krisinformation_demo_vma` as the event type. Paste the following YAML into **Event data** and select **Fire event**.

```yaml
info:
  headline: "TEST – VMA"
  description: "This is a test. No action is needed."
```

Look for the test notification in Home Assistant. This checks the automation only. The sensors and card stay unchanged.

### Try the sensors and card with SR’s test feed

In the integration options, select **Test** for the VMA feed (called **VMA API environment** in earlier versions). This replaces the live VMA feed on that instance. News and notices still use the regular Krisinformation.se API.

The integration checks about once a minute. The first successful snapshot can populate the card without firing events. In a separate test automation, use `krisinformation_test_new_alert`, match `environment: test` and your test entry ID, and use a local notification. SR determines when an eligible message is available. See [test feed migration](MIGRATION.md#separate-vma-test-events).

Both VMA entities expose `environment` even with no messages. For sensor-based automations, require `environment` to equal `production` and check availability before acting. A test feed can change the same sensor states. The [SR contract](https://vmaapi.sr.se/swagger/v3.0/swagger.json) distinguishes the test endpoint from the status on each message.

| VMA feed | Eligible public statuses | Event names |
| --- | --- | --- |
| production | Actual | `krisinformation_new_alert`, `krisinformation_updated_alert`, `krisinformation_canceled_alert` |
| test | Actual, Exercise | `krisinformation_test_new_alert`, `krisinformation_test_updated_alert`, `krisinformation_test_canceled_alert` |

Check `status` for exercises. Neither feed publishes system tests (`Test`), `System`, `Draft`, private or restricted messages. News and notices always use their regular sources.

## Release assets and migration

Each GitHub release publishes `krisinformation.zip`, including the integration and Lovelace card. If you previously used the separate `Nicxe/krisinformation-alert-card` repository, see [MIGRATION.md](./MIGRATION.md).

## Contributing

Contributions, bug reports, and feedback are welcome through GitHub issues and pull requests.

See [validation and delivery](docs/delivery.md) for pull request checks, dependency updates and publication safeguards.
