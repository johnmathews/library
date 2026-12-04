# A probe that checks household isolation from outside

> Purpose
>
> Records why `scripts/isolation_probe.py` exists, how it avoids passing for the wrong reason,
> and how its own tests prove it fails on a real leak. It is the code half of turning signup on:
> the same probe runs in CI now and against the live site when signup is switched on.

**Date:** 2026-12-04
**Branch:** `eng-multi-household-signup-w39a` (plan unit W39, code half)
**Issues:** #253

## 1. The problem

The isolation harness (docs/testing.md) checks every route in-process, against a seeded corpus.
Nothing checked a built and deployed stack from outside, as a second household's member would
see it: through the browser routes, the live event stream and an MCP token. Before strangers can
sign up, that check has to exist and has to run against the real site.

## 2. Decisions

1. **Black box over HTTP, stdlib only.** The probe logs in as two accounts and talks to the site
   as a browser and an MCP client do. It runs on a bare CI runner and on the operator's laptop
   with no install.
2. **Four checks, both ways round:** a document by id, search, the event stream, and an MCP
   token (`get_document` and `search_documents`). Each account files its own marker note, a
   random word in title and text, so the probe needs no data set up beforehand.
3. **Every check sees its own household first.** A site that shows nobody anything leaks
   nothing, and an isolation check would pass on it. So each check first requires the account to
   reach its own note the same way, and fails, saying it proved nothing, when it cannot. The
   event check waits for each stream to show its own note before it judges the other's.
4. **A foreign id answers exactly as an absent one, on every route that serves a document.**
   The by-id check reads the detail, `/original` and `/markdown`, and compares status and body
   with an id no document has, so a `404` that differs from the absent case still fails. The
   first version read only the detail route; the gate pointed out that a leak through
   `/original` alone would then pass. The MCP read compares its error with an absent id's the
   same way. `--document-a` and `--document-b` add an uploaded document to these reads.
5. **Two accounts in one household stop the probe.** Every check would pass for the wrong reason,
   so it exits 2 rather than 0.
6. **Passwords come from the environment**, never the command line, where they would sit in the
   shell history and the process list.
7. **What it leaves behind is named.** A token the probe cannot revoke is a live credential on
   a throwaway account, so it is named by id and the exit status is 2. The same goes for a
   logout that fails, and for a `200` that is not JSON, such as an access proxy's sign-in page:
   the probe could not run, which is not the same as a failed check.
8. **`--marker-a` and `--marker-b`** add text already filed in a household, such as a mail-in
   subject, to the search check. The live run uses them to show that plus-address mail lands only
   in its own household.

## 3. What shipped with it

- Compose-smoke makes two households with `library user add --new-household` and runs the probe
  against them, with the real worker, so the event check reads real pipeline events.
- `docs/deployment.md` §1.5.6 documents the probe; §1.4 names the new compose-smoke step.

## 4. How it was checked

`tests/test_isolation_probe.py` serves the real app with uvicorn on a loopback port and runs the
probe against it. A clean stack passes, under row-level security and also as the `BYPASSRLS`
role with nothing removed. Then, as that role, one household filter at a time is removed: the
document route's loader, `/original` alone, all three of search's filters (any one alone still stops the leak), the
event broker's fan-out and the MCP loader. One more answers a foreign id with a different
`404` than an absent id's, an existence leak. The probe fails each time and names the check. A
second set blinds each surface, so a household cannot see even its own, and the probe fails
there too. Each of the probe's own comparisons was then mutated away in a scratch copy, and a
test went red every time. Compose-smoke ran locally with the new steps.
