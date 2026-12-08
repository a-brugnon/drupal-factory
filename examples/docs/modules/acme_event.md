# acme_event

## Purpose

Editors publish events (open days, conferences) that the front end lists by date. The bundle itself
is configuration; this module holds the PHP the configuration cannot express: the bundle class that
keeps the event date consistent, the type options, and the listing route that the front end reads.

## Provides

- `Drupal\acme_event\Entity\Event`: bundle class of the `event` node bundle. Rejects an end date
  earlier than the start date on presave.
- `Drupal\acme_event\EventType`: string-backed enum feeding the `field_event_type` list field.
- `acme_event.controller.events:collection` (route `acme_event.events`, `GET /api/events`): the
  public, cacheable listing of upcoming events. Documented in
  [`docs/endpoints/events.md`](../endpoints/events.md).
- `acme_event.manager.upcoming_events`: service that selects published events starting today or
  later, ordered by start date.
- Hook `hook_node_presave()` is implemented in `Drupal\acme_event\Hook\EventHooks` (event bundle only).

## Depends on

- `drupal:node`, `drupal:datetime`, `drupal:jsonapi`.
- `acme_global`: shared response cache-tags subscriber.

## Permissions

- `access event listing` (`acme_event.permissions.yml`): grants `GET /api/events`; given to the
  anonymous role because the front end reads the listing without a session.

## Governing ADRs

- [0012 Public listings are cacheable and tagged](../adr/0012-public-listings-cacheable-and-tagged.md)
