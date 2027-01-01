# Upgrading Krisinformation from 2.6.0

This is the starting contract for upgrades. Consumers should allow extra fields.
Each change to the meaning of a field or trigger needs a migration note and
a test covering a saved installation.

## Home Assistant and saved settings

The full suite runs on Core 2026.12.2, pinned via
`pytest-homeassistant` with Python 3.14.2 or newer in the 3.14 series.
HACS has no enforced lower bound. Keep the older scoped device lookup fallback.
Focused migration checks on Core 2026.10.3 and 2026.11.0 cover the repair
registry, setup, reload, switching environment and removal. These checks do
not establish full support on older versions. Run the entire Linux suite
before depending on newer APIs.

| Saved config entry | Upgrade path |
| --- | --- |
| 1 | Preserve name and municipality. Initialize Swedish, active only, Minor and the legacy interval and update options. |
| 2 | Default a missing VMA environment to production. |
| 3 | Move optional data to options, preferring explicit options. Default news and notices on, seven days, ten items, national and unlocated content included. |
| 4 | Preserve the SMHI setting or default it on. |
| 5.1 | Keep data and options. Migrate to 5.2 with a repair reminder for existing test entries. Retry a failed reminder on the next load. |
| 5.2 | Load existing data and options directly. |

Keep user-assigned names, entity IDs, device IDs and the entry ID. Use
`E` below for the immutable config entry ID. Device identifiers are tuples
with domain `krisinformation` and the listed second part. Migrate the old
`krisinformation_sensor_<slug>_E` and `krisinformation_active_<slug>_E`
unique IDs and the old `<slug>_E` device within the same entry.

| Platform | Unique ID | Device | Available state and attributes |
| --- | --- | --- | --- |
| sensor | `krisinformation_E_vma_count` | `E_vma` | Active incident count, `alerts`, `messages` and `environment` |
| binary_sensor | `krisinformation_E_vma_active` | `E_vma` | Safety, on for a nonempty `alerts` list, same VMA attributes |
| sensor | `krisinformation_E_news` | `E_content` | Integer count, `items` list, `latest` first item or null |
| sensor | `krisinformation_E_notices` | `E_content` | Integer count, `items` list, `latest` first item or null |

Check availability before treating zero or off as a clear situation. Home Assistant
exposes counts as state strings. Disabled content sources can have no entity.
The large attributes are excluded from Recorder. Use the actual entity IDs in
templates and cards, since registry renames and localization affect them.

An update replaces the previous revision of its incident. `alerts[0]` has
no guaranteed priority or recency. A cancellation never counts as active.
The optional list of updates and cancellations is `messages`. The key stays
present when the list is disabled. A failed poll never represents a zero.

An older feed normally makes both VMA entities unavailable. SR can be up
to a minute ahead of Home Assistant. During that skew, a correction at or
ahead of the local time is accepted only for identical CAP data already seen
in the same session and still resolving to the same incident revisions. It
never emits events or lowers the stored SR time. It can retry failed writes
for the already accepted time and revision without requesting the feed again.

When the previous SR time is at or behind the local clock, two safeguards apply.

- A regression of more than three and at most six seconds can leave a
  confirmed empty feed available. A second regression can be up to six
  seconds. Both the accepted and incoming raw lists must be explicitly empty
  in this loaded entry, environment and area. Active, fallback or deferred
  incidents prevent reuse. A failed poll, reload or restart requires a new
  accepted response. Reuse stops after two polls or 150 seconds from the
  last acceptance, whichever comes first. Each older response updates
  `last_attempt_at` and `older_snapshots`. It never changes `last_success_at`,
  history or the SR clock, triggers events or adds a request.
- An isolated regression of up to three seconds with identical CAP fields
  and effective revisions can trigger one confirmation after three seconds.
  A changed response up to six seconds behind can also trigger confirmation
  when it contains a public Actual Alert, Update or Cancel with an identifier
  absent from the last accepted feed. For identical data the last success
  must be 50 to 70 seconds ago. For changed data the previous request must
  be in that interval, including a poll that kept a confirmed empty list.
  Both paths require an available source and share a ten-second timeout
  for the two requests. The five-minute limit on extra requests survives
  reloads within the same HA process, scoped by entry and environment.
  Existing retry deadlines still apply.

Only the confirming response goes through normal incident processing.
It must pass validation and be at least as recent as the accepted SR time.
A second older response cannot confirm the first. If confirmation fails or
is unavailable, the next current poll can still deliver the revision. A
message seen only in older responses cannot be confirmed.

The last accepted SR time is scoped by entry, environment and area. Reloading
keeps that time in memory. An independent Home Assistant Store saves UTC
times by hashed scope on the first accepted feed and on content changes.
For time-only advances, writes are grouped for up to an hour. Unload and
normal shutdown also flush pending changes. After an abrupt stop, only the
last successful write is available. Failed clock writes are retried on
the next accepted response, even if its timestamp is unchanged. After
repeated failures, retries are spaced at least five minutes apart during
normal polling. Storage failures alone do not mark VMA unavailable.
An unreadable time or one over a minute
ahead of the local clock is ignored on load. The integration keeps other
valid times and uses memory for new values, preserving the file.
Permanent entry removal clears the in-memory clocks and attempts to delete
the source times, revision history and content history separately. If a
file cannot be deleted, it may remain on disk. The integration logs a
warning and still tries the other files. No CAP text is stored. The first
accepted response supplies the event baseline.
Revision boundaries are scoped by entry, environment and area. A reload
can discard a response still being fetched. Once accepted, its source time
and revision write survive cancellation of the scheduled refresh. A replacement
coordinator waits for the previous writer before loading history. Within the
same HA process the latest accepted boundaries survive temporary storage
failures and reloads. Unreadable files are preserved. Reload after restoring
read access. After a failed revision write the next accepted update retries,
then unchanged data waits at least five minutes between ordinary retries.
New boundaries can be saved immediately. Permanent removal clears the
in-memory history. A cold start requires a readable checkpoint.
Boundaries normally persist for at least 24 hours and through
the latest known expiry. If a superseded alert first appears while its
boundary still exists, its later expiry also extends that boundary. This
includes revisions that have not started yet. If a future warning arrives
first, its incident identifiers and revision times are stored separately
from active boundaries, without message text. A later cancellation covers
only the named incidents and revisions sent no later than the cancellation.
Expired records are pruned on refresh. The integration uses
`effective` for the start and falls back to `onset` only if needed.
The retention deadline covers all validated language versions of that
revision. The selected language still determines the displayed message
and its active period. If any language has an `effective` time
later than `expires` after time zone conversion, the VMA poll fails without
changing the last valid comparison. For this check, a missing or null
`effective` defaults to `sent` as specified in CAP 1.2. Equal start and end times have no active interval.
The expected event time (`onset`) can be later than the notice itself. Repeated
older messages do not restart the 24-hour window. Stored revisions never
restore an active state by themselves.

## Automation events and payloads

The table gives production names. Test VMA uses `krisinformation_test_*`.
For every source, compare `config_entry_id`, `source`, `environment`, event
type, `reason`, incident or content ID and opaque `revision` to identify a
repeated delivery. For VMA use `incident_id`. For news and notices use
`identifier`, since `incident_id` is null. The same CAP identifier can
represent several incidents. See the [tested examples](../README.md#events-and-notifications).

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

The first successful VMA snapshot after setup or reload is silent.
On the next successful updates, enabled VMA entities write their state
before the integration sends the corresponding events. A cancellation
can leave the binary sensor on if other incidents remain active. Severity
filters affect the sensor, while events cover the selected area.
If an active incident is represented only by an Update or Cancel with a
future send time, or an Update whose validity has not started yet, the VMA
poll fails temporarily. The last comparison and accepted SR time survive.
If an otherwise valid future Update names an affected active incident,
the integration keeps a separate cutoff for each incident in that Update,
including temporarily hidden incidents. A later cancellation protects only
the incidents it names through the Update's expiry, even across a restart
with a readable checkpoint. An original revision still present and valid
can remain active. A genuine gap still counts as
missing. After reload an unexpired checkpoint can prevent a premature clear
but never makes an incident active on its own.
Only CAP Cancel triggers `canceled_alert`. Missing and expired events
carry the previous message with `confirmed: false`. If a previously displayed
fallback language remains valid in the feed, an inactive preferred translation
can temporarily hide it on the sensor without repeating the announcement or
reporting a disappearance. A translation can trigger its own event once it
becomes valid. If multiple alternatives are offered without the requested language,
a still valid selected fallback keeps priority over new alternatives.
The current response supplies the displayed text.
A genuine gap resets this comparison. An alternate language
that was never selected does not extend the delivered alert's lifetime.
When a fallback has been selected, the revision checkpoint includes a
fingerprint of the language pair and whether the preferred translation was
already seen. If the preferred language is then present alone, a separate
fingerprint retains that selection without keeping the fallback active.
After reload, continuity requires the same incident, message, send time and
a valid public language in the first accepted response. A hidden fallback
must itself still be present and valid to bridge a visibility gap. Older
checkpoints without this optional marker do not imply prior delivery.
A real gap clears the marker. It cannot restore an alert or its text.
A transition through unavailable must not trigger a
direct on-to-off automation.

Content snapshots persist per entry and scope. On the first successful
comparison after upgrading from the old revision format, a text change
under the same ID can be silent. New and removed IDs still participate
in the comparison. A removed item has `confirmed: false`. Changes to the
display limit do not remove items from event tracking.

During a regular refresh, enabled content sensors publish the new count and
visible items before the matching events fire. The article that triggered
an event can be outside the display limit. Use `trigger.event.data` to read
the article, including when a sensor is disabled or still loading.

News and notices share an ordered history. Reloading while a dispatched
event is being saved preserves its comparison in memory, even if the
scheduled poll is canceled. A later successful poll can retry failed
writes. A response discarded while waiting for the other source's write
cannot replace an article or confirm an older edit. Pending startup responses
remain uncommitted until automations are ready. A process crash before saving or a notification service failure
can still cause repeated or missed notifications.

An absent or null primary ID can use `ContentId`, including zero. A malformed
ID, malformed area list or county without a description makes the affected
feed unavailable for that refresh. Its previous event comparison remains in
place. Missing, null and empty area lists still count as unlocated. `Country`
or a description of `Sverige` still counts as national content.

Across successful polls, only explicit, time-zone-aware `Updated` (news)
and `ChangedDate` (notices) can delay an older edit. `Published` can still
order duplicates within one response. Conflicting duplicates without
comparable times invalidate the response. An invalid edit date or a value
of the wrong type makes only the affected feed unavailable. The previous
comparison survives. Missing, null and empty edit dates remain valid.
A single undated item, an equal edit time or an edit with no time zone can
still change content immediately.
For unchanged editorial content, an earlier or missing edit time does not
replace the last comparable edit time used for confirmation and the sensor
display limit. The article attributes still show the latest response fields.
Changing only the letter case of an area type or name does not bypass the
check for an older edit.

The previous article stays visible on the first older edit. The same editorial
revision on the next successful response is accepted, even if its timestamp
was adjusted and is still older. This avoids repeated updates when responses
alternate. Two stale responses in a row can still look like a real correction.
Absence, test status, geographic changes and the SMHI filter take effect
immediately. History covers all IDs before the display limit. This check
survives an entry reload with the same filters, but a full Home Assistant
restart loses the earlier text and pending comparison. Only the existing
revision fingerprints and scope are written to the event history.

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
Verify that duplicate or misplaced sensors do not double the visible count,
that a renamed sensor still works, and that changing an entry cannot leave
a previous environment or timestamp on screen.

Space activates a row on release only if focus, user, row content and action
still match the original press. A reused button cannot inherit the gesture
after a feed reorder. Press again to activate the newly focused row. Enter,
standalone assistive clicks and separate detail buttons remain available.
