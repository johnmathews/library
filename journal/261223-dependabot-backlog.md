# Dependabot backlog cleared

> Purpose
>
> Records how six open Dependabot PRs and one alert were handled on 2026-12-23: which bumps
> shipped together, which one is held and why, and what was rechecked.

**Date:** 2026-12-23
**Branch:** `worktree-dependabot-backlog-261223`

## 1. Shipped in one PR

| PR | Bump | Breaking changes that reach this repo |
| --- | --- | --- |
| #317 | marocchino/sticky-pull-request-comment 3.0.5 → 4.0.2 | None. v4 rejects contradictory inputs (`append` with `recreate`/`hide`/`delete`, `hide_details` without `append`, invalid `hide_classify`). Both coverage comments pass only `header` and `path`. |
| #306 | astral-sh/setup-uv 10.4.0 → 10.4.2 | None. Patch: the mirror setting now applies to the version manifest too. |
| #305 | actions/setup-node 7.1.0 → 7.2.0 | None. Rate-limit and prerelease-alias fixes, plus a new `allow-alpha` input. |
| #233 | docker/login-action 4.7.0 → 4.8.0 | None. The OIDC token lifetime change applies to Docker Hub, and CI logs in to `ghcr.io`. |
| #304 | `python:3.13-slim-bookworm` runtime digest | None. Still Python 3.13 on bookworm, matching the builder stage. |

The runtime image moves from Python 3.13.14 (built 2026-06-24) to 3.13.18. The commit uses the
tag's current digest (`e7eb637`, rebuilt 2026-12-19) instead of the PR's `f0fa218` (built
2026-11-24). Both are 3.13.18, and the newer one carries the later Debian security updates.

## 2. Held: mcp 1.28.1 → 1.30.0 (#245)

`docs/mcp.md` §1.2 holds mcp on 1.28.1 for two reasons:

- mcp 1.30 adds a 4 MiB request-body cap that fastmcp 3.4.11 cannot raise.
- It turns the SDK's `/authorize` endpoint into an ASGI app, which breaks the binding-cookie
  wrapper in `auth/oauth_provider.py`. That broke CI on #183.

None of the recorded triggers for lifting the hold has fired. 1.30.0 is still the newest 1.x
release, and there is no new mcp alert. The five mcp alerts 1.30 fixes stay dismissed as
tolerable risk.

## 3. Rechecked: Pillow alert #193

GHSA-rr9w-vmjp-9cg9 (ImageMath integer division and modulo, medium) affects Pillow up to
13.0.0, the newest release on PyPI, and lists no patched version. It stays open.

## 4. Later the same day: Python stays on 3.13

After #326 merged, Dependabot rebased #304 into "bump python from 3.13-slim-bookworm to
3.15-slim-bookworm". It was closed. A 3.15 runtime would break every compiled extension in the
venv the uv builder stage builds for 3.13. `.github/dependabot.yml` now ignores minor and major
updates of `python`, so only digest refreshes of the 3.13 tag arrive. The builder image
(`ghcr.io/astral-sh/uv:python3.13-bookworm-slim`) encodes Python in a tag Dependabot does not
read as a version, so it gets digest refreshes only and needs no rule.
