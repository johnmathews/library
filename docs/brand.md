# Brand and design system

**Status:** active. **Supersedes:** none. **Last updated:** 2026-12-23 (§4: the calm-filters mockup and its decision). Before that, 2026-12-13 (§4: the review-in-place mockup and its decisions; §6.2: green also marks a resolved finding, the new `confirm`, `confirm-tint`, `confirm-fill` and `on-confirm` roles; the Button card's Resolve button; the SummaryList card's in-place editing rules). Before that, 2026-12-12 (§4: the kind-hint and unavailable-button mockups and their decisions, #307 and #309; the Button card names `AppButton`'s `disabled`, `busy` and `busy-label` props; the `focus` token's usage text says ink, #308). Before that, 2026-12-11 (§4: the document-detail mockup and its decision; §6.2: red also marks an action that destroys something, and the new `caution` roles; §6.4: the a11y row lists the screens the spec audits today). Before that, 2026-12-07 (§2: the ChipPicker card, 25 components; §4: the chart-values-field mockup and its decision, #300). Earlier the same day (the ChartStyle card and the README's chart rules: the tooltip is a popover over the page, #294). Before that, 2026-12-05 (§4: the demo-banner mockup and its decision; the Banner card names `DemoBanner.vue` among its uses; earlier the same day, §6.4: a shadow-token guard; the raw-colour guard catches named colours). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, the diff of the design system's Banner README read: one wording change (the demo resets by day), which this doc does not describe. Before that, 2026-12-23 — method: partial, §4's new row read against `mockups/261223-calm-filters/README.md` and `DocumentFilterBar.vue`. Before that, 2026-12-13 — method: partial, §4's new row and §6.2 read against `mockups/261213-review-in-place/README.md` and `tokens.json`; the Button and SummaryList cards read against the README's decisions; `python3 scripts/check_design_system.py brand/design-system --complete` exits 0 with the six `confirm` pairs in both themes, and the generated `tokens.css` matches `tokens.json`. Before that, 2026-12-12 — method: partial, §4's two new rows read against `mockups/261212-kind-hint/README.md` and `mockups/261212-unavailable-button/README.md`; the Button card's States read against `AppButton.vue` with `AppButton.spec.ts` passing; `tokens.json` `focus` usage read against §6.3; `python3 scripts/check_design_system.py brand/design-system --complete` exits 0. Before that, 2026-12-11 — method: partial, §4's new row read against `mockups/261211-document-detail/README.md`; §6.2 against `tokens.json`, the Button card and `AppButton.vue`; §6.4's a11y row against `frontend/e2e/a11y.spec.ts`; `python3 scripts/check_design_system.py brand/design-system --complete` exits 0, and fails on a `caution-tint` broken in either theme. Before that, 2026-12-07 — method: partial, the ChipPicker card read against `AppChipPicker.vue`, its preview rendered at 375px in both themes, and §4's new row against `mockups/261207-chart-values-field/README.md`; `python3 scripts/check_design_system.py brand/design-system --complete` exits 0. Before that, the ChartStyle card's tooltip sentence read against `ChartTooltip.vue`; `python3 scripts/check_design_system.py brand/design-system --complete` run. Before that, 2026-12-05 — method: partial, §4's new row read against `mockups/261205-demo-banner/README.md`, and the Banner card's "You provide" line against `frontend/src/components/layout/DemoBanner.vue`; `python3 scripts/check_design_system.py brand/design-system --complete` exits 0. Earlier the same day, §6.4's two changed rows run, each guard red on its defect and green after. The rest carries earlier verifications forward (in this file's history).
**Covers:** brand/design-system, scripts/check_design_system.py, scripts/design_preview.py, frontend/src/assets/tokens.css, frontend/public/favicon.svg, frontend/public/app-icon.svg, frontend/scripts/build-app-icons.sh, frontend/src/components/layout/AppLogo.vue, frontend/index.html

> Purpose
>
> Says where Library's look and voice are decided, how the design system is kept, and how to
> change it. Read it before any visual change: a screen, a component, a colour or an icon.

## 1. The direction

The direction is Family Finances' "Quiet", taken whole: "functional and clear, but also friendly
and welcoming". Library uses the same token values in both themes, the same violet and the same
Inter, so the two apps read as one family. It keeps the Mosaic sidebar-and-header shell that both
apps share with journal insights.

The friendliness comes from subtraction:

- cards without outlines, standing off the page by fill and shadow
- sentence-case labels and plain words
- colour only where it means something (§6.2)

Library differs in content. Its first impression is the list of documents, as rows by default,
where Finances leads with a figure. The reasons, the rules and every call made on the owner's behalf are in the
[brand design](superpowers/specs/2026-11-21-brand-design.md).

## 2. The design system

The design system is a claude.ai artifact, https://claude.ai/artifact/GrPWiVTCFuqF9xZn1gw3K3. It
holds the brand book, the voice, the tokens in two themes, and 25 components with live previews and
guidelines, plus a cover. An agent designing for Library reads its README first.

Its source lives in this repository, at the paths the artifact serves:

| Path | Contents |
| --- | --- |
| `brand/design-system/SYSTEM.md` | The artifact's URL |
| `brand/design-system/checks.json` | The gate's settings: required components, Library's stricter contrast pairs, banned words |
| `brand/design-system/project/design-system.json` | The artifact's index |
| `brand/design-system/project/tokens.json` | Every colour, type style, space, radius and shadow, light and dark |
| `brand/design-system/project/README.md`, `voice.md` | The brand book and the voice |
| `brand/design-system/project/components/<Name>/` | Each component's `README.md` and `preview.html` (`Cover` has a preview only) |
| `brand/design-system/project/fonts/`, `licenses/` | Inter Variable and IBM Plex Mono, with their OFL licences |
| `brand/design-system/mockups/<yymmdd>-<slug>/` | Mockups and their decisions (§4) |

`scripts/check_design_system.py brand/design-system --complete` is the gate. It checks the token
shapes, contrast in both themes, the component inventory and banned words. The contrast pairs in
`checks.json` ask 5:1 for text, 4.5:1 for accents and 3:1 for control edges and chart colours.
`make lint` runs it, and so does CI's backend `Lint` step. In CI's path filters,
`brand/design-system/project/**` and `checks.json` count as a backend change (the gate and the
token test read them) and `tokens.json` also as a frontend change (two frontend specs read it). A
change to `mockups/` alone runs neither: nothing executes it.

`python3 scripts/design_preview.py brand/design-system` builds an offline gallery into the
git-ignored `brand/design-system/preview/`. The same script generates the app's `tokens.css` (§3).

Both scripts are copies of the design-system skill's. They stay byte-identical so their version
check can say when a copy is behind, and `pyproject.toml` excludes them from ruff for that reason.
A fix goes to the skill first, then gets copied here.

## 3. Changing it

1. Edit the files under `brand/design-system/project/`.
2. If `tokens.json` changed, regenerate the app's tokens:

   ```bash
   python3 scripts/design_preview.py brand/design-system \
     --tokens-css frontend/src/assets/tokens.css --font-base ./fonts
   ```

   `tests/test_design_tokens_current.py` fails until the two match.
3. If `brand-fill` or `on-brand` changed, update `frontend/public/favicon.svg` and `app-icon.svg`,
   then run `frontend/scripts/build-app-icons.sh` (§5). `app-icon.spec.ts` fails until the icon
   follows.
4. Run `make lint`, the backend tests and `npm run test:unit` in `frontend/`.
5. Publish only the changed files to the artifact with `root: brand/design-system`. Send
   `design-system.json` only when its own keys change, and last.

Edits made on the artifact's page are not in the repository. Read the changed files back before
editing here.

## 4. Mockups

A visual change starts as a mockup and waits for the owner's pick before any code. Each question
gets a folder in `brand/design-system/mockups/<yymmdd>-<slug>/`:

- `index.html`: the options, built from the tokens, in both themes
- `README.md`: the question, the options, the decision and the link to the private artifact it was
  published as

The READMEs are decision records and age like the journal. `dist/` folders are builds and are not
committed. The design-system skill's `references/mockups.md` has the loop and its commands.

| Mockup | Question | Decision |
| --- | --- | --- |
| `261121-app-icon/` | The mark on the app icon, favicon and sidebar logo | B, a page drawn in lines under a lens |
| `261121-documents/` | How a document type's colour shows on a tile without an outline | A, a 4px band across the tile's top |
| `261122-chart-gaps-and-colour-roles/` | An empty month on the spending chart, money on its axis, and the roles for markdown code, tables and the thin scrollbar | A, A, A: a `quiet` stub, `EUR 200` ticks, `tile`/`line`/`quiet` |
| `261127-dashboard-layouts/` | Which of the four dashboard layouts a new device starts on | B, Rows on every device; Tiles, Table and List stay |
| `261203-household-switcher/` | How a person sees which household they work in, switches, and chooses one when they must | A, households listed in the user menu with their role; the same rows on the Choose a household page |
| `261203-household-settings/` | Where a household is run, and what a new household's empty library offers | 1A, a Household item in the sidebar beside Settings; 2A, three start cards (Upload, Forward mail, Invite someone) |
| `261203-account-pages/` | How a person makes and runs their own account: the signup check, confirming an address, and Settings → Account | 1A, a visible ALTCHA check above Create account; 2B, the signup password asked for only when the server needs it; 3A, Account as three cards with the delete card in view |
| `261203-email-in/` | How a household's members see and run its mail-in address: the address, a new address, and who may send mail in | A, the senders as a list with Remove and an Add field, each change saving at once |
| `261205-demo-banner/` | How a visitor inside the public demo learns it is one, and how a visitor on the sign-in page gets in | B, the information Banner as the first line of each page's content (Ask leaves it out); D, an "or" rule and a secondary "Try the demo" button under Sign in |
| `261207-chart-values-field/` | How a chart filter's row shows the values it matches, in place of a pill reading "Values : Software +1" | A, a box of removable chips; no typing into the field, and a lost value stays as an amber chip. Round 2 moved the checklist into a dialog with a search field |
| `261211-document-detail/` | How the top of a document's page orders what matters once every field is edited in place, and how Re-run extraction and Delete look once they get a colour | E, a property list beside the summary; B, tinted red Delete and tinted orange Re-run extraction |
| `261212-kind-hint/` | Where a kind's hint for the AI goes in the Kinds card of Household settings (#307) | A, the hint under the kind's name, two lines at most; the add form asks for a name and an optional hint; Rename becomes Edit and opens both fields |
| `261213-review-in-place/` | How a document that needs review is fixed from the review strip: each reason opens its field, every value edits in place, and a green button resolves a finding ([mockup](https://claude.ai/artifact/NE6afJNAcXncfaLKPkvJk5), 2026-12-13) | Amount A, one field with the currency as a suffix select; Resolve C, words on the strip and a tick beside the field; dates F, typed or from a calendar; lists H, a small menu with search. No hint lines under fields |
| `261212-unavailable-button/` | How a button looks and behaves when it is unavailable, and while it is working (#309) | A, the two states the Button card already describes: unavailable is `aria-disabled` at 40% and stays in the Tab order; working keeps full colour with `aria-busy` and a label that says what is happening |
| `261223-calm-filters/` | How the Documents page's filters look once opened; they start closed behind the search and an Options button ([mockup](https://claude.ai/artifact/FM6vWXQgZSMCQV5cABbiCr)) | A, one card under the search, with the captions "Filter by" and "Matters"; active filters stay in sight as chips |

## 5. The icon

The mark is a page drawn in white round-capped lines, with a folded corner and two lines of
writing, and a lens over its lower corner. It sits on the violet `brand-fill` square, the same
square as Family Finances' icon.

| File | Use |
| --- | --- |
| `frontend/public/favicon.svg` | The rounded square, for browser tabs |
| `frontend/public/app-icon.svg` | The mark full-bleed, inside the central 80% that Android's maskable crop keeps |
| `favicon.ico`, `apple-touch-icon.png`, `icons/icon-192.png`, `icon-512.png`, `icon-512-maskable.png` | Rasters built from the two SVGs |
| `frontend/src/components/layout/AppLogo.vue` | The sidebar logo: the square at 32px beside "Library" |

`frontend/scripts/build-app-icons.sh` builds the rasters. It needs `rsvg-convert` (librsvg) and
ImageMagick 7 (`magick`), and writes `favicon.ico` at 16, 32 and 48px, `apple-touch-icon.png` at
180px and the manifest's three PNGs. The rasters are committed, so the image build needs neither
tool.

`AppLogo` draws the favicon's square inline in the `brand-fill` and `on-brand` roles. The name
hides when the desktop sidebar collapses, and the square stays. `LoginView` and `OAuthConsentView`
show the logo too. The manifest's `theme_color` and `background_color` and the `theme-color` meta
tag are the canvas, `#f4f5f7`. `frontend/src/__tests__/app-icon.spec.ts` checks each raster's size
and both SVGs' colours against `tokens.json`.

## 6. Where the app stands

As of 2026-11-21 every screen is on the system. [frontend.md](frontend.md) §1.2 has the wiring.

### 6.1 Wiring

- `frontend/src/assets/tokens.css` is generated from `tokens.json` (§3) and declares the roles,
  light on `:root` and dark on `.dark`.
- `main.css` maps each role to a Tailwind utility (`bg-panel`, `text-ink`, `bg-brand-fill`,
  `text-attention` and the rest). A component paints with those utilities and never with a palette
  class such as `text-gray-500`.
- Inter Variable and IBM Plex Mono are self-hosted from `frontend/src/assets/fonts/`.
- Settings → Appearance's page tones are values of `--canvas`. The default, "neutral", is Quiet's
  `#f4f5f7`.

### 6.2 What a colour means

A meaningful colour means one thing ([spec](superpowers/specs/2026-11-21-brand-design.md) §3.2).
Red is the one exception: since 2026-12-11 it also marks an action that destroys something.
Green marks a resolved finding since 2026-12-13, and still never money: `income` stays in the spending
views and never marks a resolved finding.

| Colour | Means | Where |
| --- | --- | --- |
| `attention` on `attention-tint` (yellow) | The owner has something to do | Needs review, held emails, the review queue bar |
| `error-ink` on `deficit-tint` (red) | Something failed, or an action destroys something | Failed jobs, error banners, the error summary; the `danger` button (Delete document) |
| `caution` on `caution-tint` (orange) | An action redoes work and can change the document's details | The `caution` button (Re-run extraction) only |
| `confirm` on `confirm-tint` (green) | A finding is resolved (never money) | The Resolved note, a field's tick and the Verified line; `confirm-fill` with `on-confirm` is the Resolve button (an action) |
| `income` / `deficit` figures | Money in, a negative net | The spending and payments views only |
| `category-1` to `category-5`, `category-other` | A series in a chart, or a document type's default colour | Charts, the row's left band, the tile's top band |
| `brand` (violet) | Something that can be acted on | Links, the active sidebar item, the primary button |

Everything else is `ink` on `tile`. That covers tags, projects, matters and topics, which are
neutral chips, and finished states, which `AppBadge` draws neutral with a check icon.

Three buttons take a colour (Button card): two tinted, one solid. `AppButton`'s `danger` variant, `error-ink`
on `deficit-tint`, is for an action that destroys something, always with its verb and an icon, one
per screen and never the main action. `caution`, `caution` on `caution-tint`, is for an action
that redoes work and may overwrite details. Orange is kept apart from the yellow `attention`, which
still means only that the owner has something to do. The step that carries a destructive action
out is still the primary of its confirming `ConfirmDialog`. The older `warning` variant renders as
the outline button so its call sites keep working; a new destructive action uses `danger`. The
decision is the `261211-document-detail/` mockup (§4).

The Resolve button is solid: `confirm-fill` with `on-confirm`, so it reads as an action, while the
pale `confirm` on `confirm-tint` marks the result and is never pressed. On hover it darkens to
`confirm`, with no separate hover token: brightening 10% as the primary does would leave white at
4.3:1 in light, while `confirm` keeps it at 7.1:1. In dark `confirm-fill` steps brighter,
because `#15803d` reaches only 2.9:1 on the dark `attention-tint` strip. The label is "Resolve",
after GitHub, Figma and Sentry. The decision is the `261213-review-in-place/` mockup (§4).

Values on the document page edit in place (SummaryList card). At rest a value is plain text, on
hover it takes a `tile` fill, and while editing it takes the focus ring and keeps its size and
place. Dates are typed, day before month, with a calendar menu. Kind and Recipient open a small
menu with search, the current value ticked and "Add …"; Sender's suggestions use the same menu.
The summary is a textarea that grows. No hint lines sit under a field.

### 6.3 The focus ring

The focus ring is a 2px outline at a 2px offset in the `focus` role (ink), in the app and in the
design system's README and component cards. A `currentColor` ring draws on the surface around the
control, so a violet button's white label gave a white ring on a white card. The approved spec
(point-in-time) still says `currentColor`; this section supersedes it.

### 6.4 The guards

| Guard | Fails when |
| --- | --- |
| `scripts/check_design_system.py --complete` | A token pair misses its contrast, a component is missing, a banned word appears |
| `tests/test_design_tokens_current.py` | `tokens.css` differs from a fresh generation |
| `frontend/src/__tests__/tokens-shadow.spec.ts` | A shadow token in `tokens.css` is `none` in any theme. Tailwind paints a shadow utility and a ring in one `box-shadow` list, and `none` voids the list, ring included; a role with nothing to draw uses `0 0 #0000` |
| `frontend/src/__tests__/no-raw-colour.spec.ts` | A source file uses a Tailwind palette class, a white or black colour utility (`bg`, `text`, `ring-offset`, `fill`, `stroke`, `shadow`, ...), or a literal colour (3-, 4-, 6- or 8-digit hex, `rgb()`, `hsl()`, `oklch()`, ...) outside its allow-list of data and generated files. A named colour counts as a literal right after a colour property and `:` or `=` (`color: white`, `ctx.fillStyle = 'black'`, `fill="red"`); `transparent`, `currentColor`, `inherit`, `initial`, `unset` and `none` do not. Comments are stripped first, so `#140` in a comment is not a colour |
| `frontend/src/assets/__tests__/canvas-tones.spec.ts` | A page tone's swatch differs from its CSS, or the default differs from `tokens.json`'s canvas |
| `frontend/src/__tests__/app-icon.spec.ts` | An icon file has the wrong size or colours |
| `frontend/e2e/a11y.spec.ts` | axe finds a WCAG 2 A or AA violation on sign-in, the six other signed-out pages and the signup password step, or nine signed-in screens (Household's Email-in tab counted apart), in light or dark (chromium only). It also fails when switching to dark leaves `--canvas` unchanged, or a focused select shows no focus ring |
