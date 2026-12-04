# Frontend security alerts: dompurify, cross-spawn and minimatch

> Purpose
>
> Records how the five open Dependabot alerts on `frontend/package-lock.json` were cleared in
> one PR instead of Dependabot's grouped PR, and why minimatch needs two npm `overrides`.

**Date:** 2026-12-04
**Branch:** `maint-frontend-security-261204`

## 1. What changed

| Package | From | To | Alerts | Reaches |
| --- | --- | --- | --- | --- |
| dompurify | 3.4.17 | 3.5.1 | 2 (high, medium) | the browser |
| cross-spawn | 7.0.6 | 7.1.2 | 2 (critical, high) | eslint, npm-run-all2 |
| minimatch | 9.0.9, 10.2.5 | 11.0.10 | 1 (medium) | eslint, typescript-eslint, js-beautify |

- **dompurify.** Both advisories bypass `SAFE_FOR_TEMPLATES`, which no call site sets. It was
  upgraded anyway, because it runs in the browser.
- **cross-spawn.** Both advisories affect Windows only, and only dev tooling uses it. It came
  in with eslint's minor bump.
- **minimatch.** The advisory affects `minimatch.escape()`, in versions 7.4.0 to 11.0.7, so no
  9.x or 10.x release is patched.
- **Direct dependencies.** All are minor bumps: eslint 10.16, `@vue/eslint-config-typescript`
  14.9 (typescript-eslint 8.74) and `@vue/test-utils` 2.6.
- **Superseded PR.** Dependabot's #255 carried dompurify and cross-spawn but not minimatch. It
  was closed in favour of this PR, so one CI run covers all five alerts.

## 2. Found on the way

- **eslint now accepts minimatch 11 (confirmed).** eslint 10.16 and `@eslint/config-array`
  0.23.7 ask for `^11.0.5`, and typescript-eslint 8.74 for `^11.0.1`. That meets the condition
  recorded when alert #180 was dismissed on 2026-11-07, so this alert is fixed rather than
  dismissed again.
- **js-beautify is the remaining holdout (confirmed).** `@vue/test-utils` 2.6 takes
  js-beautify 2, which pins editorconfig `^3` (and with it minimatch `~10.2.4`) and glob `^13`
  (which has its own advisory). js-beautify loads both only from `js/lib/cli.js`, and the tests
  use only its library API. `package.json` now has scoped overrides: minimatch `^11.0.8`
  under editorconfig, and glob `^14.0.6` under js-beautify. The CLI still formats a file and
  still honours an `.editorconfig` on them.
- **npm 10 does not re-resolve a nested lock entry for a new override (observed).** After the
  override was added, `npm install` kept `editorconfig/node_modules/minimatch@10.2.6`, and
  `npm ls` reported it `invalid`. Deleting that one entry from the lock, then reinstalling,
  resolved it. A clean `npm ci` then installed the lock unchanged.

## 3. Checks

`npm ci`, `npm run lint`, `npm run type-check`, all 2008 unit tests, `npm run build` and
`npm audit` (0 vulnerabilities) passed locally on the final tree. `docs/deployment.md` §1.7.3
now says when to drop the overrides.
