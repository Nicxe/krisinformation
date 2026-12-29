# Compatibility baseline for Krisinformation 2.6.0

This is the starting contract for upgrades. Consumers should allow extra fields.
Each change to the meaning of a field or trigger needs a migration note and
a test covering a saved installation.

## Home Assistant and saved settings

The minimum **tested** Core version for this series is 2026.12.2, pinned via
`pytest-homeassistant` with Python 3.14.2 or newer in the 3.14 series.
HACS has no enforced lower bound. Keep the older scoped device lookup fallback.
Support on earlier versions is unverified. Run the entire Linux suite on the
test floor before depending on newer APIs.

| Saved config entry | Upgrade path |
| --- | --- |
| 1 | Preserve name and municipality. Initialize Swedish, active only, Minor and the legacy interval and update options. |
| 2 | Default a missing VMA environment to production. |
| 3 | Move optional data to options, preferring explicit options. Default news and notices on, seven days, ten items, national and unlocated content included. |
| 4 | Preserve the SMHI setting or default it on. |
| 5 | Load existing data and options directly. |

Keep user-assigned names, entity IDs, device IDs and the entry ID. Use
`E` below for the immutable config entry ID. Device identifiers are tuples
with domain `krisinformation` and the listed second part. Migrate the old
`krisinformation_sensor_<slug>_E` and `krisinformation_active_<slug>_E`
unique IDs and the old `<slug>_E` device within the same entry.

| Platform | Unique ID | Device | Available state and attributes |
| --- | --- | --- | --- |
| sensor | `krisinformation_E_vma_count` | `E_vma` | Integer count, `alerts` list |
| binary_sensor | `krisinformation_E_vma_active` | `E_vma` | Safety, on for a nonempty list, same `alerts` |
| sensor | `krisinformation_E_news` | `E_content` | Integer count, `items` list, `latest` first item or null |
| sensor | `krisinformation_E_notices` | `E_content` | Integer count, `items` list, `latest` first item or null |

Check availability before treating zero or off as a clear situation. Home Assistant
exposes counts as state strings. Disabled content sources can have no entity.
The large attributes are excluded from Recorder. Use the actual entity IDs in
templates and cards, since registry renames and localization affect them.

## Automation events and payloads

| Source | New | Updated | Ended or removed |
| --- | --- | --- | --- |
| VMA | `krisinformation_new_alert` | `krisinformation_updated_alert` | `krisinformation_canceled_alert` |
| news | `krisinformation_new_news` | `krisinformation_updated_news` | `krisinformation_removed_news` |
| notices | `krisinformation_new_notice` | `krisinformation_updated_notice` | `krisinformation_removed_notice` |

VMA events carry an alert object as in `alerts`. Text fields are `identifier`,
`sender`, `status`, `msgType`, `scope`, `references`, `note`, `incidents` and
`sent`. Optional values may be null. `info` is one selected language object
with `language`, `category`, `event`, `responseType`, `urgency`, `severity`,
`certainty`, `effective`, `onset`, `expires`, `headline`, `description`,
`instruction`, `contact`, `senderName`, `web` and the arrays `parameters`,
`area` and `resource`. Allow CAP category and response type lists as well as
legacy strings. An identifier names a message and can change during an incident.

Content events carry `source` (news or notices) and string `identifier`.
New and updated content also carries the fields of the corresponding item.
Removed events can lack all other item data. Dates are ISO strings when known.
Nullable fields keep their keys.

* Shared fields include integer `content_id`, text `content_type`, `headline`,
  `preamble`, `body_text`, `image_url`, arrays `areas` (type, description)
  and `links` (text, url).
* News adds text `push_message`, `web_url`, `language`, `event`, `sender_name`,
  dates `published`, `updated` and booleans `is_test`, `push`.
* Notices add integers `notice_type`, `sort_order`, date `changed`, text
  `mobile_body`, `image_caption`, `video_url`, `video_caption`, `youtube_id`,
  boolean `is_smhi_weather_warning` and `layout` with text `background_color`,
  `icon` and boolean `right_aligned_icon`.

The first VMA snapshot is silent. Content snapshots persist per entry and
scope. In 2.6.0 absence could trigger cancellation and test VMA could share
production event names. These are safety risks to correct. A missing item
alone cannot confirm that an authority withdrew it.

## Saved dashboards

Keep the module filename `krisinformation-alert-card.js`, the canonical
`/krisinformation-static/` path and existing `/local/` installations in mind.
Both configurations below use example user-assigned IDs.

```yaml
type: custom:krisinformation-alert-card
entity: sensor.local_warnings
show_areas: false
```

```yaml
type: custom:krisinformation-alert-card
entity: sensor.local_warnings
news_entity: sensor.bulletins
notices_entity: sensor.updates
sort_order: severity_then_time
```

Verify editing preserves existing IDs and explicit sort order. Read the full
`items` array once even when `latest` is also present. Retain flat legacy VMA
records and nested CAP data. Never rewrite a saved dashboard during upgrade.
