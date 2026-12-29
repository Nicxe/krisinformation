# Migration Guide

## News and notice history

The first successful comparison of each existing feed upgrades its saved revisions. New and missing identifiers still trigger their usual events when the filters match. Existing identifiers establish a new baseline silently. A text edit made during this one upgrade window may therefore appear in the sensor without an update event. Subsequent comparisons detect content changes and ignore timestamp, layout and ordering changes. Event names and payload keys are preserved.

Back up the configuration and entry history together before upgrading. If reverting to an older version, restore both from the same backup to keep the previous comparison format and avoid repeat notifications.

## Separate VMA test events

Existing production triggers keep their names. If a test automation listens to VMA events on the SR test feed, update its event type before using it again.

| Old test trigger | Replacement on the test feed |
| --- | --- |
| `krisinformation_new_alert` | `krisinformation_test_new_alert` |
| `krisinformation_updated_alert` | `krisinformation_test_updated_alert` |
| `krisinformation_canceled_alert` | `krisinformation_test_canceled_alert` |

Upgrading a test entry creates a reminder under **Settings → System → Repairs**. Switching back to production removes the reminder. Existing state triggers still see the same VMA entities. Require the attribute `environment` to equal `production` before any real action. Test mode replaces live VMA coverage for that entry. It does not change news or notices.

## VMA incident counting

When upgrading from 2.6.0 or earlier, keep the same VMA entities. A warning that SR updates remains active. The count, binary sensor and `alerts` now describe active incidents. Multiple revisions for one incident count once, and one message naming two incidents can supply two list entries. Use `incident_id` for grouping. The original `incidents` string is retained.

If you used `include_update_cancel` to read cancellations from `alerts`, read the new `messages` attribute instead. The option is preserved and enables this separate list on both VMA entities. It contains updates and explicit cancellations from the current response. It has no history. A cancellation can have empty information fields.

Review automations that treated a disappearing warning as an official all-clear. Only an explicit SR Cancel now triggers `krisinformation_canceled_alert`. The binary sensor switching off means there are no matching active warnings in the latest valid snapshot. It cannot confirm that authorities issued an all-clear.

## Who is this for?

This guide is for users who previously installed the alert card from `Nicxe/krisinformation-alert-card`.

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
