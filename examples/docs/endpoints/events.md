# events

## Kind

Custom

## Purpose

The front end shows an "Upcoming events" block on its home page and a full events page. Both read
this single route instead of the generic JSON:API collection, which cannot filter on "starts today
or later" with a stable ordering.

## Behavior not visible in a schema

- Anonymous access: the route requires the `access event listing` permission, granted to the
  anonymous role.
- Cacheable `GET`/`HEAD`. The response carries the list cache tag of the `event` bundle
  (derived from the entity type definition, never a typed string); saving or deleting any event
  invalidates it.
- `max-age` is the time left until midnight, so an event that starts "today" drops out of the list
  on the right day.
- Only published events are returned, in the language of the request.
- The response body carries `meta.cacheTags` (sorted, de-duplicated).

## Schema

[`events.openapi.yaml`](events.openapi.yaml)
