# 0012 Public listings are cacheable and tagged

## Status

Accepted

## Context

The front end reads public listings on every page view. Uncached listings would hit the database for each visit, and untagged ones could not be invalidated when content changes.

## Decision

Every public listing route is cacheable, carries the list cache tag of the entity type or bundle it lists (derived from the entity type definition, never a typed string), and declares a `max-age` only when its content depends on time.

## Consequences

Saving or deleting a listed entity invalidates the listing. A listing that depends on the current date sets its `max-age` to the time left until the next change.
