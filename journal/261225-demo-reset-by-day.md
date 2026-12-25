# The demo reset moves to the morning

> Purpose
>
> Records why the public demo's reset moved from 04:07 to 08:07 UTC on 2026-12-25.

**Date:** 2026-12-25
**Branch:** `demo-reset-daytime`

## 1. What was wrong

The production document store is on hard disks that sleep at night. The reset ran at 04:07 UTC
(05:07 in Amsterdam in winter), deleted the demo's 26 documents and wrote them again: about
0.5 MB, enough to spin the disks up and keep them up for an hour. The logs show it running every
night since 2026-12-07, and on 22 to 25 December the disks woke with it each time.

It was first blamed on the backup server, whose nightly run starts at 05:00 and is the visible
traffic at that hour. The backup reads guest disks on an SSD and never touches these disks.

## 2. What changed

- `demo_reset` runs at 08:07 UTC: 09:07 in Amsterdam in winter, 10:07 in summer. The disks have
  usually been woken by about 09:00 by then.
- The demo banner says "everything resets every day". It said "every night".
- Code comments and docs say "daily reset". ADR 0003 keeps "nightly", as a record of its date.

The cost: a visitor who is in the demo at that moment is signed out.

## 3. Left alone

The other periodic tasks still run at night. None of them showed up as activity on the disks in
the night that was checked (24 to 25 December).
