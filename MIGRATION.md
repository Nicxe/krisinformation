# Migration Guide

## Before upgrading from 2.6.0

Keep the previous package and a Home Assistant backup from the same point in time. Record any custom names and review event triggers, notification IDs and templates before switching versions. Use the existing entry and saved dashboard. Recreating the entry changes its ID and discards comparison history.

When checking for repeated notifications, use the entry ID, source, environment, event type, reason, incident or content ID and revision together. One national warning can reach several entries. Use the [automation examples](README.md#match-a-particular-installation) to select a single installation.

## News and notice history

The first successful comparison of each existing feed upgrades its saved revisions. New and missing identifiers still trigger their usual events when the filters match. Existing identifiers establish a new baseline silently. A text edit made during this one upgrade window may therefore appear in the sensor without an update event. Subsequent comparisons detect content changes and ignore timestamp, layout and ordering changes. Event names and payload keys are preserved.

Back up the configuration and entry history together before upgrading. If reverting to an older version, restore both from the same backup to keep the previous comparison format and avoid repeat notifications.

**Rollback warning.** In an isolated downgrade to 2.6.0 with upgraded storage, two entries loaded successfully but each emitted an update for one unchanged article and one unchanged notice. Restoring the matching pre-upgrade backup produced no such events. Pause notification automations during recovery and check entry options, history and the dashboard resource before enabling them again.

## Separate VMA test events

Existing production triggers keep their names. If a test automation listens to VMA events on the SR test feed, update its event type before using it again.

| Old test trigger | Replacement on the test feed |
| --- | --- |
| `krisinformation_new_alert` | `krisinformation_test_new_alert` |
| `krisinformation_updated_alert` | `krisinformation_test_updated_alert` |
| `krisinformation_canceled_alert` | `krisinformation_test_canceled_alert` |

Upgrading a test entry creates a reminder under **Settings → System → Repairs**. Switching back to production removes the reminder. Existing state triggers still see the same VMA entities. Require the attribute `environment` to equal `production` before any real action. Test mode replaces live VMA coverage for that entry. It does not change news or notices.

The reminder uses entry version 5.2. If the repair registry is temporarily unavailable, the integration can still load and will retry the reminder migration on the next setup. Check your environment directly in the integration options.

## VMA incident counting

When upgrading from 2.6.0 or earlier, keep the same VMA entities. A warning that SR updates remains active. The count, binary sensor and `alerts` now describe active incidents. Multiple revisions for one incident count once, and one message naming two incidents can supply two list entries. Use `incident_id` for grouping. The original `incidents` string is retained.

If you used `include_update_cancel` to read cancellations from `alerts`, read the new `messages` attribute instead. The option is preserved and enables this separate list on both VMA entities. It contains updates and explicit cancellations from the current response. It has no history. A cancellation can have empty information fields.

Review automations that treated a disappearing warning as an official all-clear. Only an explicit SR Cancel now triggers `krisinformation_canceled_alert`. The binary sensor switching off means there are no matching active warnings in the latest valid snapshot. It cannot confirm that authorities issued an all-clear.

* Iterate over `alerts` by `incident_id`. The first element is not necessarily the newest or most severe alert.
* `krisinformation_missing_alert` and `krisinformation_expired_alert` carry the last known message and `confirmed: false`. Use the event type and reason, even if the previous payload still says Alert or Update.
* The first valid VMA poll after startup or reload sets the baseline silently. A subsequent update can be the first event you receive.
* Do not convert an unavailable sensor to zero. To observe a direct change from active to inactive, [check both states and their environments](README.md#track-the-end-of-a-period-with-active-warnings).
* Older snapshots, conflicting revisions and incomplete responses can make an individual feed temporarily unavailable. The integration keeps the previous comparison data and retries automatically.

## Saved card settings

Older editors sometimes saved `double_tap_action: {}`. This still opens
the row's entity. Omitting that key runs the single tap once on a double
tap. Use `double_tap_action: {action: none}` to disable double taps.

In 2.6.0 a long press without `hold_action` ran the tap action, and
`hold_action: {}` opened more information. Both now do nothing. Set
`hold_action` explicitly to keep using a long press.

Review tap, double-tap and hold actions before using the updated card.
The upgrade leaves your saved dashboard intact.

* Version 2.6.0 ignored `perform-action`. These actions can now run, including
  scripts without a target. The card asks each time unless you set a confirmation
  rule. Use **Ask before running** in the editor to make an explicit choice.
  Existing confirmations and user exemptions take precedence.
* If a saved `call-service` uses `perform_action` without `service`, 2.6.0
  ignored it. The card now asks before running it by default. Review the
  service and target before accepting. Existing confirmation rules still apply.
* Legacy `call-service` with `service` keeps its confirmation settings.
  Version 2.6.0 sent only
  `service_data`. The card now also supports `data` in its place and forwards
  a separate `target`. Check the parameters and destination before tapping.
  Combining both data fields or specifying destinations in both data and
  target blocks the call.

A repeated news or notice sensor displays once. Correct fields marked **Wrong sensor** in the editor. Existing sensor names and explicit sorting are preserved. For a legacy service action with an entity in `service_data`, omit any empty `target` field. Review [card actions and links](README.md#card-actions-and-links) before relying on service calls.

## Migrating from the standalone card

The following steps apply to users who previously installed `Nicxe/krisinformation-alert-card`.

## What changed?

The alert card is now bundled directly in `Nicxe/krisinformation` and managed by the integration.
The integration syncs the bundled card to `/config/www/krisinformation-alert-card.js` and keeps the Lovelace resource at `/local/krisinformation-alert-card.js?v=...` updated to avoid stale browser cache.

## What you need to do

1. Install or update the integration from `Nicxe/krisinformation` in HACS as type **Integration**.
2. Remove `Nicxe/krisinformation-alert-card` from HACS if it is still installed.
3. Keep existing Lovelace cards as-is. The integration keeps `/local/krisinformation-alert-card.js?v=...` updated automatically.
4. Restart Home Assistant once.
5. Hard refresh the browser once (Ctrl/Cmd + Shift + R).

## Integration users

No change is needed to the integration install flow. Continue using HACS for the integration package.

## Release and rollout process

For maintainers, rollout runs through `dev -> beta -> main`.
After merge to `dev`, there is a required manual beta validation pause before promotion to `main`.
