# Frontend

**Status:** active. **Last updated:** 2026-12-26 (Ask opens in document view on a wide screen). Before that, 2026-12-25 (the demo banner says "everything resets every day"; the "nightly reset" is now the "daily reset"). Before that, 2026-12-23 (the dashboard's filters start closed behind the search and an Options button, facets have chips, and Added shows its time for 48 hours). Before that, 2026-12-22 (the Notifications tab gains "Include a picture of the first page"). Before that, 2026-12-13 (the review strip: each reason opens its field, Resolve per reason and on the flagged row, Resolve all, the Verified line with Undo; Mark verified left the Actions card; every value edits in place at its own size: `InlineCombobox`, `InlineDateField`, the one-field amount, the growing summary; mockup `261213-review-in-place`). Before that, 2026-12-12 (`AppButton` has two states, unavailable (`disabled`) and working (`busy`), and every call site moved to them, #309; the Kinds card takes a hint for the AI, #307). Before that, 2026-12-11 (the document page edits in place: `InlineTitle` makes the `<h1>` the title's field, each value in `DocumentMetadataEditor` is a button that opens its own editor, and Edit mode became **Arrange**, which only rearranges; the Action dock lost its Edit button. The hero is a title-and-summary column beside a property list, with when the document was added and edited on one stamp line, `DocumentStampLine`, instead of two property rows; Documents, Previous, Next and Arrange share one top row; the Actions card, `DocumentActionsCard`, puts Re-run extraction on `AppButton`'s new `caution` button and Delete document on its new `danger` button, each with a caption). Earlier, 2026-12-07 (`AppChipPicker`, a closed-list multi-pick that shows every chosen value as a chip and picks them in a dialog with search, replaces `ChartRuleEditor`'s values pill, and the clause row gives the values its spare width, #300). Earlier the same day (the board's currency converts every card through `useChartsCurrency`, which the workspace shares; `SpendingCard`'s menu gains Edit, `?edit=1`; `ChartRuleEditor`'s values pill names its values). Earlier the same day (`FacetsPanel` and `ValueMergeView` say Name, Internal ID and Synonyms; the Create a facet card explains the labeller and fills the internal ID in from the name. Earlier the same day, `ChartRuleEditor` gains a Name field and a **Sender** split option, and the workspace trigger reads **Edit chart**). Earlier the same day (`SpendingCard`'s bar click opens the chart with the drill panel on that bar, and `DrillCellBody`'s Count once, #296). Earlier the same day (the bar charts' tooltip is HTML over the page, `utils/chartTooltip.ts` and `ChartTooltip.vue`, so a short card chart no longer clips it, #294; earlier the same day, the "Documents added" card at the top of `/charts`: `DocumentsAddedChart` and `api/stats.ts`, monthly counts of documents added over 12 months, stacked by source in fixed colour slots, with a hidden table of the same numbers; the bar geometry, chart fonts and empty-month stub moved to `utils/chartStyle.ts`, shared with `SpendingChart`). Earlier entries are in this file's history.
**Last verified:** 2026-12-26 — method: partial, the `AskView` row's layout sentence read against `useAskViewMode.ts` and `AskTurn.vue`, with `useAskViewMode.spec.ts` and `AskView.spec.ts` passing. Before that, 2026-12-25 — method: partial, the banner copy read against `DemoBanner.vue`, with `DemoBanner.spec.ts` passing, and the reset wording against `jobs.py`. Before that, 2026-12-23 — method: partial, the filter-bar section read against `DocumentFilterBar.vue` and `FacetFilterBar.vue`, and the Added sentence against `utils/documentFields.ts`, with `DocumentFilterBar.spec.ts` and `documentFields.spec.ts` passing. Before that, 2026-12-22 — method: partial, the `SettingsView` row's Notifications sentence read against `SettingsView.vue`, with `SettingsView.spec.ts` passing. Before that, 2026-12-13 — method: partial, the review-strip paragraph and the in-place editor bullets read against `DocumentDetailView.vue`, `DocumentMetadataEditor.vue`, `InlineCombobox.vue` and `InlineDateField.vue`, with `DocumentDetailView.spec.ts`, `DocumentMetadataEditor.spec.ts` and `inplaceParse.spec.ts` passing; seen in a browser on the local stack. Before that, 2026-12-12 — method: partial, the `AppButton` row read against `AppButton.vue` with `AppButton.spec.ts` and `AppButtonUsage.spec.ts` passing; the `TaxonomyCrudPanel` paragraph read against the component and `taxonomyCrud.ts` with `TaxonomyCrudPanel.spec.ts` passing; both seen in a browser on the local stack. Before that, 2026-12-11 — method: partial, the "The hero, the top row and the Actions card" section, the `DocumentMetadataEditor` variants, the timestamp paragraph, the `DocumentDetailView` and `DocumentDeleteView` rows, the role-utility list and the `AppButton` row read against `DocumentDetailView.vue`, `DocumentMetadataEditor.vue`, `DocumentStampLine.vue`, `DocumentActionsCard.vue`, `DocumentDeleteView.vue`, `useDocumentLayout.ts`, `AppButton.vue` and `main.css` with their vitest specs passing (each new behaviour test red against the old code); the new e2e layout and axe tests type-check but were not run here. Earlier the same day, the "Editing in place, and Arrange" section, the de-duplication rule, the Roles bullet and the `DocumentDetailView` row's hero, dock and panel sentences read against `InlineTitle.vue`, `DocumentMetadataEditor.vue`, `DocumentDetailView.vue`, `ActionDock.vue` and `useMetadataEditMode.ts` with their vitest specs passing (each new test red against the old code); the e2e specs were updated but not run here. Before that, 2026-12-07: the `AppChipPicker` row and the `ChartRuleEditor` bullet read against `AppChipPicker.vue` and `ChartRuleEditor.vue` with their vitest specs passing (each new test red against the old code). Before that, the `SpendingBoardView` row and the `SpendingCard` and `ChartRuleEditor` bullets read against those files and `useChartsCurrency.ts` with their vitest specs passing; the `VocabularyView` row's wording sentence read against `FacetsPanel.vue` and `ValueMergeView.vue` with their vitest specs passing; the `ChartRuleEditor`, `SpendingCard` and `SpendingWorkspaceView` sentences read against those files with their vitest specs passing. Earlier the same day, the `SpendingCard` and drill-panel bullets read against `SpendingCard.vue`, `drillQuery.ts`, `SpendingWorkspaceView.vue` and `DrillCellBody.vue` with their vitest specs, and `e2e/chart-drill.spec.ts` run on all three projects. Earlier the same day, the `chartTooltip` bullet read against `chartTooltip.ts`, `ChartTooltip.vue`, `SpendingChart.vue` and `DocumentsAddedChart.vue` with their vitest specs, and `e2e/chart-tooltip.spec.ts` run on chromium, mobile-webkit and tablet-webkit against the local stack. Earlier the same day, the `SpendingBoardView` row and the "Documents added" bullets read against `DocumentsAddedChart.vue`, `api/stats.ts`, `utils/chartStyle.ts`, `SpendingChart.vue` and `SpendingBoardView.vue`, with their vitest specs run; `e2e/documents-added.spec.ts` run against the local compose stack on chromium, mobile-webkit and tablet-webkit, green after the hidden table's `sr-only` moved to a wrapper. The rest carries its earlier verification forward (in this file's history).
**Covers:** frontend/src/views/, frontend/src/router/index.ts, frontend/src/components/, frontend/src/spending/, frontend/src/composables/, frontend/src/utils/contentDisposition.ts, frontend/src/utils/documentFields.ts, frontend/src/assets/, frontend/src/utils/splitPalette.ts, frontend/public/manifest.webmanifest, frontend/public/favicon.svg, frontend/public/app-icon.svg, frontend/scripts/build-app-icons.sh, frontend/index.html, frontend/e2e/a11y.spec.ts, frontend/src/utils/hardNavigate.ts, frontend/src/api/households.ts, frontend/src/api/householdEmail.ts, frontend/e2e/household-switch.spec.ts, frontend/src/utils/aiSpend.ts, frontend/e2e/household-settings.spec.ts, frontend/e2e/invite.spec.ts, frontend/e2e/fixtures/households.ts, frontend/src/utils/inviteToken.ts, frontend/src/api/account.ts, frontend/e2e/fixtures/auth.ts, frontend/e2e/auth-flows.spec.ts, frontend/e2e/csp.spec.ts, frontend/e2e/household-stale-tab.spec.ts, frontend/e2e/fixtures/mail.ts, frontend/e2e/compose.e2e.yml, frontend/src/layouts/DefaultLayout.vue, frontend/src/stores/auth.ts, frontend/e2e/demo.spec.ts, frontend/src/api/stats.ts, frontend/src/utils/chartStyle.ts, frontend/e2e/documents-added.spec.ts, frontend/src/utils/chartTooltip.ts, frontend/e2e/chart-tooltip.spec.ts

The Library web UI: a Vue 3 single-page app on Library's design system, Quiet,
shared with Family Finances ([brand.md](brand.md)). Tailwind 4 with utilities
named after the system's colour roles, Inter Variable, violet only for what can
be acted on, cards without outlines, the Mosaic collapsible left-sidebar +
top-header shell, and dark mode.

> The app was reskinned from the GOV.UK Design System to Mosaic on 2026-06-13.
> The reskin was a **presentation-layer swap only** — the FastAPI backend, REST
> API contracts, the frontend API client layer (`src/api/`), the Pinia stores,
> the router *logic*, and the auth/session/CSRF flow were all untouched. The
> retired GOV.UK frontend is preserved at
> [archive/frontend-govuk.md](archive/frontend-govuk.md) for its decision
> record (and the migration is journalled in `journal/260613-mosaic-reskin.md`).

## 1.1 Stack

| Layer | Choice |
|-------|--------|
| Framework | Vue 3.5 (`<script setup lang="ts">`, Composition API) |
| Build | Vite 8 (Rolldown) + `@tailwindcss/vite` |
| Styling | Tailwind CSS 4, **CSS-first** — config lives in `@theme` in `src/assets/main.css`; there is **no `tailwind.config.ts`** and no PostCSS |
| Forms | `@tailwindcss/forms` (`strategy: base`) |
| Typeface | Inter Variable and IBM Plex Mono, self-hosted from `src/assets/fonts/` (§1.2) |
| Routing | vue-router 5 (history mode) |
| State | Pinia 3 |
| Dark mode | `@vueuse/core` (`useDark`) toggling `.dark` on `<html>` |
| PDF preview | `pdfjs-dist` (renders PDFs to canvas via `DocumentPdfPreview.vue`) |
| Unit tests | Vitest 4 + `@vue/test-utils`, jsdom |
| E2E | Playwright |

Everything lives in `frontend/`. Two serving modes:

- **Dev:** `npm run dev` — Vite on `:5173`, proxying `/api` and `/healthz` to
  the backend on `localhost:8000` (see `vite.config.ts`).
- **Production:** the Docker image builds the SPA and the FastAPI process serves
  `frontend/dist` itself (hashed `/assets` immutable, everything else falling
  back to `index.html`) — see [deployment.md](deployment.md). No separate web
  server.

## 1.2 Design tokens and utility classes

Read [brand.md](brand.md) before any visual change. A visual change starts as a
mockup in `brand/design-system/mockups/<yymmdd>-<slug>/` and waits for the
owner's pick before any code (brand.md §4).

The app paints with the roles of Library's design system, Quiet, which it shares
with Family Finances. Three files in `src/assets/` carry it, all imported through
`main.css` (`import './assets/main.css'` in `src/main.ts`).

### `src/assets/tokens.css`

Generated from `brand/design-system/project/tokens.json` by
`scripts/design_preview.py` (the command is in brand.md §3), and never edited by
hand. `tests/test_design_tokens_current.py` regenerates it into a temporary file
and fails when the two differ. It declares:

- the colour roles (`--canvas`, `--panel`, `--tile`, `--line`,
  `--control-border`, `--ink`, `--ink-secondary`, `--brand`, `--brand-fill`,
  `--attention`, `--category-1` and the rest), light on `:root` and dark on
  `.dark`
- `--shadow-card` and `--shadow-pop` (`--shadow-card` is `none` in dark)
- `--radius-sm` 8px for controls, `--radius-md` 10px for cards, `--radius-lg`
  12px for popovers and dialogs, and `--font-sans` (Inter Variable)
- the `.type-*` classes
- `@font-face` rules for Inter Variable and IBM Plex Mono, self-hosted from
  `src/assets/fonts/`. Nothing loads from Google Fonts.

### `src/assets/main.css`

- **Role utilities.** An `@theme inline` block maps each role to a Tailwind
  colour, so each utility reads the variable and flips under `.dark` by itself:
  `bg-canvas`, `bg-panel`, `bg-tile`, `border-line`, `border-control-border`,
  `text-ink`, `text-ink-secondary`, `bg-brand-fill`, `text-on-brand`,
  `text-brand`, `bg-brand-tint`, `text-brand-on-tint`, `text-error-ink`,
  `bg-deficit-tint`, `text-caution`, `bg-caution-tint`, `text-attention`,
  `bg-attention-tint`, `text-income`,
  `text-deficit`, the `chart-*` and `category-*` colours, `shadow-card` and
  `shadow-pop`. Tailwind's `font-sans` and `rounded-sm`/`-md`/`-lg` follow
  tokens.css, because it redeclares those variables on `:root`.
- **Type scale.** `--text-xs` is 12.5px, the system's smallest size
  (`type-small`). The rest of the `--text-*` scale, `--shadow-sm` (an alias
  of `--shadow-card`, so Tailwind's `shadow-sm` follows the theme),
  `--z-popover` and `--breakpoint-xs: 480px` stay in `@theme`. The old Mosaic
  ramps (gray, violet, sky, green, red, yellow) are still declared there, and
  `no-raw-colour.spec.ts` (§1.7) fails any component that uses one.
- **Custom variants.** `dark` (`&:is(.dark *)`) and `sidebar-expanded`
  (`&:is(.sidebar-expanded *)`).
- **Forms plugin.** `@tailwindcss/forms` with `strategy: base`. The base layer
  removes the plugin's blue focus ring and border, so a focused field keeps its
  `control-border` edge.
- **Focus ring.** `:focus-visible` draws a 2px solid outline at a 2px offset in
  the `focus` role (ink). The brand spec asked for `currentColor`. The offset
  puts the ring on the surface around the control, so a violet button's white
  label colour gave a white ring on a white card (1.00:1). Ink clears 3:1 on
  canvas, panel and tile in both themes.
- **Page canvas.** `body` paints `var(--canvas)` and `var(--ink)`. Settings →
  Appearance offers six light-mode tones, each a value of `--canvas`: `App.vue`
  sets `<html data-canvas="…">` from the stored tone, and an unlayered
  `:root[data-canvas='…']:not(.dark)` rule overrides the variable. The default,
  `neutral`, has no rule and keeps the system's canvas, `#f4f5f7`. Dark mode
  ignores the tone. Tones: `neutral` (default), `light`, `soft`, `slate`,
  `sand`, `mist`. See `BACKGROUND_TONES` in `src/api/settings.ts` and
  `/api/settings/appearance` (api.md §1.10.3). `canvas-tones.spec.ts` keeps each
  swatch equal to its CSS and the default equal to `tokens.json`'s canvas.

### `src/assets/utility-patterns.css`

Imported into `main.css` as `layer(components)`. Every rule paints with the role
utilities, so none needs a `dark:` variant:

- **Buttons:** `.btn` (+ `.btn-lg` / `.btn-sm` / `.btn-xs`), the shared base:
  13px semibold, `rounded-sm`. `AppButton` adds the colour per variant (§1.4).
- **Form controls:** `.form-input`, `.form-textarea`, `.form-select`,
  `.form-checkbox`, `.form-radio`, `.form-multiselect`, `.form-switch`. Each
  has `bg-panel`, a `control-border` edge and `rounded-sm`, and a checked box,
  radio or switch fills with `brand-fill`.
- **`.filter-label`** — the filter/control-bar label: sentence case, 13px
  semibold `text-ink`, `mb-1`. One definition so every filter bar matches.
  Scoped to filter/control bars, **not** stacked forms (whose labels are baked
  into the `App*` inputs). See
  [frontend-view-principles.md](frontend-view-principles.md) §5.
- **`.card`** — the shared panel surface: `bg-panel`, `shadow-card` (light
  only) and `rounded-md`, with no outline. Carries **no padding** by design —
  callers add their own `p-4`/`p-5`/`p-6` so spacing stays per-view.
- `.no-scrollbar` (hides the scrollbar entirely — used for app chrome) and
  `.thin-scrollbar` (keeps a subtle, thin scrollbar so an internal scroll region
  reads as scrollable — used by the Ask conversation thread list).
- **Dashboard tiles:** `.app-doc-grid` (the responsive 2/2/3/4-column document
  grid — the per-viewport *default* column count is an acceptance contract;
  the desktop/wide counts read from the `--doc-grid-cols` CSS var, which
  DocumentListView sets from a per-machine "tiles per row" preference stored in
  `localStorage` under `library:doc-grid-cols`, falling back to 3/4 when "Auto".
  The phone band (`< 641px`) instead honours a separate `--doc-grid-cols-phone`
  var (values 1/2/3, default 2) set from `auth.phoneColumns` — a **server-synced**
  account preference (`phone_columns` in the `user.preferences` JSON blob, no DB
  migration) configured via **Settings → Appearance → Phone columns**; the
  tablet band stays fixed at 2 columns and the desktop `--doc-grid-cols` control
  is unaffected. On phones (`<= 640px`) the dashboard is also visually
  densified so tiles fill as much of the screen as possible — reduced tile
  padding (`px-2 py-3` vs `sm:p-5`), a minimal inter-tile gap (`#dashboard-grid`
  gap `0.375rem` vs `1.5rem`), a near-edge gutter (the grid breaks out of the
  page's `px-4` padding with `margin-inline: -0.75rem`, leaving ~`0.25rem` to the
  screen edge — the header/filter bar keep the normal gutter), snug leading, and
  **abbreviated month names** in tile dates ("17 Sep 2019" rather than
  "17 September 2019", via a reactive `useMediaQuery('(max-width: 640px)')`).
  A **server-synced** account preference (`hide_summary_mobile` in
  `user.preferences`, on `auth.hideSummaryMobile`; **Settings → Appearance →
  Tile description on mobile**) drops each tile's description on phones to
  shorten the long/skinny tiles. It is applied with a reactive `v-if`
  (`hideSummaryOnMobile = hideSummaryMobile && isCompactDate`) that removes the
  `.app-doc-card__summary` node, **not** a CSS rule: the summary carries
  `line-clamp-3`, whose `display` lives in Tailwind's `utilities` layer and would
  out-rank any hide rule in the `components`-layer `utility-patterns.css`
  regardless of specificity. The search snippet is left in place (query context,
  not the always-on description); all of this reverts to the roomier desktop
  styling at `>= 640px`)
  and `.app-doc-card` (the tile surface: `--panel`, `--radius-md`,
  `shadow-card` and no outline). Hover deepens the shadow to `shadow-pop`.
  Motion is the shadow only, never position, and `prefers-reduced-motion` drops
  it. A tile whose document **kind** has a colour gets
  `.app-doc-card--accented` plus a `--card-accent` hex (per-user, from Settings
  → Appearance → Document type colours, whose defaults are the `category-1…5`
  hues). The accented rule draws `border-top: 4px solid var(--card-accent)`, a
  band across the tile's top (mockup `261121-documents`, option A). A neutral
  tile has no band. **Cascade-layer note:** the band lives in this
  `components`-layer file and no Tailwind border utility sits on the tile's
  markup. `utility-patterns.css` is imported into Tailwind's `components`
  layer, which loses to the `utilities` layer regardless of specificity, so a
  border utility on the tile would silently defeat the band (the bug that made
  the first accent invisible). `e2e/tile-border-colour.spec.ts` checks the real
  computed top edge: the override colour at 4px on an accented tile, and no
  band on a neutral one. jsdom can't resolve the layered cascade, so the unit
  test only asserts the class hook.
  `.app-doc-card__*`
  hooks (`__title`, `__thumbnail`,
  `__meta`, …) are an acceptance contract used by `DocumentListView` and its
  tests (the meta row's field hooks, such as `__sender` and `__amount`, are now
  set by `DocumentFields.vue`/`DocumentFieldValue.vue`, which every layout
  shares). The `__thumbnail` box keeps a fixed
  `aspect-[4/3]`; how the (tall, A4) first-page image fits it is a per-user
  preference (`auth.tilePreview`): `full_width` (default) fills the width with
  `object-cover object-top` and crops the lower page, `whole_page` letterboxes
  the full page with `object-contain`. In `full_width` mode a
  `__thumbnail-fade` overlay (a `to-panel` bottom gradient)
  softens the hard cut where the crop meets the card body. See `TILE_PREVIEWS`
  in `src/api/settings.ts` and `/api/settings/appearance` (api.md §1.10.3).
- **Dashboard layouts:** the dashboard's **Layout** select
  (`[data-testid="layout-select"]`) offers **Rows** (the default), **Tiles**
  (the grid above), **Table** and **List**, stored per machine under
  `library:doc-layout-v2` by `composables/useDashboardLayout.ts`. The four began
  as a trial (PR #248); the owner chose Rows as the default on every device
  and kept the others (#246; history in
  `journal/261122-dashboard-layouts-trial.md` and
  `journal/261127-dashboard-rows-default.md`). The trial's key,
  `library:doc-layout`, is no longer read: it held `tiles` on every browser
  that had opened the dashboard, chosen or not (view principles §4). Rows
  (`DocumentRows.vue`) are wide, thin `.app-doc-row` cards with no preview: the
  title, then the fields under it, the type's colour as a 4px band down the
  left edge (every row keeps a transparent 4px edge, so titles line up), and
  the search snippet while searching. Table (`DocumentTable.vue`, design
  system: DataTable) has a Title column and one column per chosen field, one
  line per document, the title as the `brand` link with the Needs review chip
  (no reason text), short unlabelled dates, column headings from
  `FIELD_COLUMN_LABELS` (sender is "From", kind is "Type"), and a plain click
  anywhere on a row opens the document (a modified click is left to the
  browser). List (`DocumentList.vue`) is one hairline-separated
  line per document on the page background, a dot (`.app-doc-list__dot`) in
  the type's colour, the fields as text with short dates, and no review reason,
  so a line stays one line. All three live in
  `src/components/documents/` and render the fields through
  `DocumentFields.vue`/`DocumentFieldValue.vue` (formatting in
  `utils/documentFields.ts`), which the tiles use too, so a field looks the
  same everywhere. Every item keeps the `doc-card` test hook and
  `id="doc-card-<id>"`; e2e specs that only open a document use that hook, and
  specs about tiles pin them with `pinDashboardLayout` (`e2e/fixtures/layout.ts`).
  **The table needs room:** where the measured results
  area (`[data-testid="dashboard-results"]`, the viewport minus the sidebar)
  is narrower than `tableMinWidth(fields)` (240px plus 112px a field, at least
  640px) it renders as the list, without changing the stored choice. Going
  back to the table needs `TABLE_WIDTH_MARGIN` (24px) more than that, and
  inside the band the last answer stands (`nextIsWide`): otherwise a classic
  scrollbar, which the table's taller page adds and the list's shorter page
  removes, could flip the layout back and forth (#247). The last
  measured width is kept while new results load (the area remounts on every
  filter change), so a narrow area never draws the table in between. Tiles per
  row shows only under Tiles. `e2e/dashboard-layouts.spec.ts` covers a fresh
  browser starting on Rows, the choice surviving a reload, opening a document
  from each layout, the table fitting or falling back, and the row band
  painting.
## 1.3 The shell

Authenticated routes render inside a Mosaic shell; the public account pages
(`/login`, `/signup`, `/verify-email`, `/forgot-password`, `/reset-password`,
`/terms`, `/privacy`) and the signed-in-but-bare `/oauth/consent` route render
without it.

### `src/App.vue`

Branches on `route.meta.public` and `route.meta.bare`. Either renders a lone
`<RouterView/>`; everything else is wrapped in `DefaultLayout`. `bare` is for a
route that needs a signed-in user but is a stop on the way back to another app,
not a page of this one: the OAuth consent page. The guard still applies to it,
because it is not `public`:

```vue
<RouterView v-if="isBareRoute" />
<DefaultLayout v-else>
  <RouterView />
</DefaultLayout>
```

Auth gating is **not** done here — `router.beforeEach(authGuard)` (see
`src/router/index.ts`) already redirects unauthenticated users to `/login`
before any shell renders, so any non-public route reaching `App.vue` is
guaranteed authenticated.

### `src/layouts/DefaultLayout.vue`

The shell wrapper. Owns the mobile `sidebarOpen` state, renders `AppSidebar` +
`AppHeader` + a `<main>` whose content sits in
`px-4 sm:px-6 lg:px-8 py-8 w-full max-w-[96rem] mx-auto`, and **mounts
`SearchModal`** — wiring the `open-search` emits from both `AppHeader` and
`AppSidebar` to the same `searchModal?.open()`.

The first thing inside that content box is **`DemoBanner`**
(`components/layout/DemoBanner.vue`), which renders only for a public-demo
account ("Demo accounts", below), so every page opens with the notice and it
scrolls away with the page.

It also mounts **`ToastContainer`** (fed by the `notifications` store: error
toasts persist, everything else auto-dismisses after 5 s) and owns the lifetime
of the **live jobs SSE stream**, connecting the `jobs` store on mount and
disconnecting on unmount. Both live here rather than in a view because they are
app-wide and must survive route changes.

### `src/components/layout/AppSidebar.vue`

Collapsible left sidebar. Props `{ sidebarOpen }`, emits `close-sidebar` and
`open-search`.

- **Logo:** `AppLogo` at the top: the app icon's square beside "Library"
  (brand.md §5). The name hides when the desktop sidebar collapses, and the
  square stays.
- **Nav items** (RouterLink; the active item is `text-brand-on-tint` on
  `bg-brand-tint`), in order:
  **Documents** (`/`), then the user's **pinned saved-view dashboards**
  directly beneath it as first-class links (`sidebar-dashboard-<id>` → `/`
  with the saved query; no "Saved views" heading and no separate subsection —
  hidden when none pinned; the management page is reached from the dashboard
  "Saved views" button instead — see `SavedViewsView` below),
  **Search** (a `<button data-testid="sidebar-search-button">`, not a link —
  it emits `open-search` to open the shared modal, §1.5; the click also
  bubbles through the nav list's `close-sidebar` handler so the mobile
  drawer dismisses as the modal opens),
  **Upload** (`/upload`), **New note** (`/notes/new`,
  `data-testid="sidebar-notes-link"`), **Charts** (`/charts`), **Ask** (`/ask`),
  **Jobs** (`/jobs`), **Projects** (`/projects`,
  `data-testid="sidebar-projects-link"`), **Matters** (`/matters`,
  `data-testid="sidebar-matters-link"`), **Vocabulary** (`/vocabulary`,
  `data-testid="sidebar-vocabulary-link"` — directly above Settings, since it
  is data the archive is classified by rather than a display preference, and
  shown to every role; the `VocabularyView` row in §1.5 says what each role
  may change), — for anyone working
  in a household (`v-if="auth.user?.active_household"`) — **Household**
  (`/household`, `data-testid="sidebar-household-link"`, a house icon;
  mockup decision 1A), **Settings** (`/settings`), — **for the operator only**
  (`v-if="auth.isOperator"`) — **Admin** (`/admin`,
  `data-testid="sidebar-admin-link"`), and finally **Recently Deleted**
  (`/deleted`, `data-testid="sidebar-deleted-link"`) kept at the bottom as a
  low-traffic destination. Each route link has a `data-testid="sidebar-*-link"`
  (the Search button deliberately uses `-button`, keeping it out of the
  `a[data-testid]` selectors the nav-order tests use). Pinned
  dashboards load reactively (`watch(auth.isAuthenticated)`) since the sidebar
  is a persistent shell that mounts before the router's async auth guard
  resolves.
- **Collapse state** persists to `localStorage['library:sidebar-expanded']`
  (legacy bare `sidebar-expanded` key still read once as a fallback), mirrored
  onto `body.sidebar-expanded` (seeded by an inline script in `index.html` to
  avoid a flash; the seed mirrors this resolution order exactly — primary key,
  then legacy key, then the viewport default — and
  `src/__tests__/sidebar-seed.spec.ts` executes the real script out of
  `index.html` to keep the two in step); when unset it defaults from a `matchMedia('(min-width:1024px)')`
  check. A desktop expand/collapse button toggles between **narrow (icons only)**
  and **wide (icons + text)** at **every** desktop width — the sidebar is no
  longer force-widened at `2xl` (that hid the toggle on large monitors).
- **Mobile:** off-canvas drawer with a `bg-ink/30` backdrop; closes on
  click-outside, ESC, or route change.

### `src/components/layout/AppHeader.vue`

Sticky top header. Props `{ sidebarOpen }`, emits `toggle-sidebar` and
`open-search`. Contains: the mobile **hamburger** (`aria-controls="sidebar"`),
the **page title**, a **search trigger** button (`data-testid="header-search-button"`, one of the
modal's entry points), the **`ThemeToggle`**, and a **user menu** showing
`auth.user?.display_name || username`: the name and username, the **Household**
section (§1.3.1), then **Settings** and **Sign out** (`header-sign-out`; `auth.logout()`
loads `/login` fresh).

**The page title lives here**, not at the top of the page body. It renders as the
page's one `<h1>` (`[data-testid="app-bar-title"]`) immediately right of the
hamburger — the contextual top-app-bar pattern. The *value* stays the view's:
`PageHeader` claims it through the **`usePageTitle`** singleton
(`src/composables/usePageTitle.ts`) and this component only renders what is
claimed. Claims are **token-owned** so a release from a view that no longer owns
the title is a no-op — without that, a route change that mounted the incoming
view before unmounting the outgoing one would blank the bar, and mount ordering
is not something this should depend on. The `<h1>` is `truncate` inside a
`min-w-0` cluster and the right-hand cluster is `shrink-0`, so a long title
yields rather than pushing search/theme/user off a phone. Because that cluster
never shrinks, the user menu's name is capped (5rem on a phone, 12rem from
`sm`) and truncates: uncapped, a long name took the whole bar and left the
title zero pixels wide at 375px. `e2e/auth-flows.spec.ts`, whose people have
long names, checks the Documents heading on mobile-webkit. Views with their own
hero title (document detail, note detail) claim nothing and the bar's left side
falls back to just the hamburger.

It previously showed **nothing at all** on the left at `lg+`, while every view
spent ~44px of `#app-page` on an `<h1>` restating the highlighted sidebar item.
That cost most on `/ask`, whose panel is sized off the remaining viewport
(measured: the chat panel gained 45px at 1440×900). What stays in the body is the
view's one-line **description**, restyled as a muted, `max-w-2xl` lede
(`[data-testid="page-lede"]`) — see
[frontend-view-principles.md §1.2](frontend-view-principles.md). A `PageHeader`
given only a title now renders **nothing**, so title-only views (Documents,
Settings, Admin, Recently Deleted, Saved views) start their content directly
under the bar.

`PageHeader` also takes a **`#controls`** slot for the view's filter/control bar
(`[data-testid="page-header-controls"]`, beside
`[data-testid="page-header-actions"]`). `/charts`, `/jobs` and `/matters` pass
their bars through it, so each renders **one** toolbar — controls left, page
commands right — rather than an actions row above a filter row. The merge is
gated on a **container** query (`@5xl`) because the content column is the
viewport minus a collapsible sidebar: at a 1280px viewport the row merges with
the sidebar collapsed and stacks with it expanded, which no `lg:` rule can
express. See [frontend-view-principles.md §5.1](frontend-view-principles.md) and
`e2e/header-toolbar.spec.ts`.

It also renders the **background-jobs indicator** (`#header-jobs-indicator`,
`[data-testid="header-jobs-button"]`), present only while `jobsStore.activeCount
> 0`: a spinner with a count badge that opens a dropdown of in-flight documents
(stage label per row) plus a **View all jobs** link to `/jobs`. Because the
button sits mid-cluster (search/theme/user-menu are to its right), the dropdown
**pins to the viewport's right edge below `sm`** (`fixed` + `max-w-[calc(100vw-1rem)]`)
so it can't overflow the screen on a phone, and reverts to the under-button
`absolute` anchor at `sm`+.

### 1.3.1 Households: the switcher and the reload rule

**The reload rule.** The setup stores keep private closure state (caches,
in-flight promises, the event stream) that no store reset reaches. So whenever
the household or the person changes, the page is loaded again from the server
with `hardNavigate(url)` (`src/utils/hardNavigate.ts`, `window.location.assign`):

| Trigger | Where | Lands on |
| --- | --- | --- |
| Switching household | `auth.switchHousehold(id, to = '/')` | the dashboard, or `to` |
| Signing out | `auth.logout(to = '/login')` | the sign-in page |
| Signing in | `LoginView` | `?redirect=`, else `/` |
| A `?household=<id>` link | the auth guard | the same URL without the parameter |
| Another tab switched | `api/client.ts` | the dashboard |
| Leaving a household | `LeaveHouseholdCard` | the dashboard |
| Deleting the household | `ExportPanel` | the dashboard |
| Deleting your account | `AccountPanel` | the sign-in page |

Every target a hard navigation follows (a `?redirect=`, the page a
`?household=` link names, the `to` of `switchHousehold` and `logout`) goes
through `safeRedirect()`. It resolves the target with the browser's URL parser
and keeps it only when it stays on this origin and its path cannot be read as
another host (`//example.com`); anything else becomes `/`.

**Another tab.** Tabs share the session cookie, so a switch in one tab moves
them all. Every successful household JSON response carries the household's id in
`X-Library-Household` ([api.md §1.9.5](api.md)). `apiFetch` compares it with the
id `/api/auth/me` gave (`setExpectedHousehold`, called by the auth store). When
they differ, it reloads on the dashboard, and that request never settles, so the
other household's data never reaches a store or the screen. A `sessionStorage`
mark allows one such reload per 10 seconds, so a server that disagrees with
itself cannot loop the page; a second mismatch inside that time is refused with
a `409` ApiError, "Another tab switched to a different household, so this tab
is out of date. Reload the page.", and its body is dropped. The header names
only the household, so another tab signing in as a different member of the
same household is not detected.

**Writes from a stale tab.** A read is caught by its answer; a write must be
stopped before it runs, or a Remove or an upload in a tab still showing
household X would land in Y. So every write (`POST`, `PUT`, `PATCH`,
`DELETE` through `apiFetch`, and the upload's `XMLHttpRequest` in
`api/documents.ts`) sends `X-Library-Expected-Household: <id>`, the same id
`setExpectedHousehold` holds. While the page knows no household (before
`/api/auth/me` answers; on the create, invite and sign-in pages) the header is
left out, never sent empty, which the server refuses. When the session now
works in another household the server answers `409` with
`code: "household_changed"` before doing anything
([api.md §1.9.5](api.md)); the client then reloads on the dashboard under the same 10-second rule,
and inside it the write fails with the out-of-date `409` above. Callers that read a `409` as their own conflict (the upload page's "matches a deleted document", the taxonomy rename's merge prompt) check `isHouseholdChanged` first and show that message instead.
`e2e/household-stale-tab.spec.ts` checks the whole path on the real stack: a
note typed in one household, the session moved to another behind the page's
back, then Save is refused with `409` `household_changed`, the page loads
fresh in the other household, and the note is in neither.

Two guards stop answers that arrive while the page changes. Once
`hardNavigate` has started a page load (`isLeaving()`), no answer settles at
all. While this tab's own switch is under way (`holdHouseholdChecks()`, taken
by `switchHousehold`), an answer from the new household neither settles nor
starts a reload of its own, which would replace the switch's destination. If
the switch is refused, each held answer is checked again when the hold is
released, so none is left hanging.

**The switcher** is option A of the mockup `261203-household-switcher`
([brand.md §4](brand.md)). Each time the user menu opens it loads
`GET /api/households` and lists the households with `HouseholdList`
(`components/households/`): the name and the role, a 264px menu with 36px rows.
The one in use (`household-current`) has the sidebar's active look and a check,
and is not a button. Any other row (`household-option-<id>`) switches in one
press. A refused switch shows the API's `detail` in `household-switch-error`.
*Create household* (`household-create`) opens `CreateHouseholdDialog`: a `Name`
field, then `POST /api/households` and a switch to the new household (the API
does not switch for you). When the switch fails, trying again only switches,
so it never makes a second household. The dialog is a native `<dialog>`, centred, and a
drawer from the bottom below 640px (`.app-form-dialog`).

**Choosing.** A person in several households starts each session with none
chosen (`active_household: null`). The guard then asks `GET /api/households` and,
when it lists any, sends them to `/households/choose` (§1.5). A person in **no**
household goes to `/households/new` to create one. The list is asked
for once per page load (`auth.membershipsOnce()`). Routes with
`meta.ownHouseholdChoice` (those two pages, `/invite` and the OAuth consent
page) are exempt, and so is the operator's `/admin` (`meta.operatorOnly`),
which works in no household.

**Roles.** `/api/auth/me` names the household the session works in and the
person's role there (viewer < member < admin < owner). The auth store reads it
as `householdRole`, with `canWrite` (member and above) and `isHouseholdAdmin`
(admin and above). `isOperator` reads the operator flag (`is_operator`), which
is not a household role. The UI hides by role in these places only:

- the sidebar's Admin link and `/admin` (`isOperator`), and the Taxonomy
  tab's FX rate controls (`isOperator`)
- the household page's tabs, Rename, and the Members and Email-in controls,
  from the role `GET /api/household` gives (the `HouseholdSettingsView` row,
  §1.5)
- the create button on Projects and Matters (`canWrite`) and their rename,
  archive and delete controls (`isHouseholdAdmin`)
- the Vocabulary page's controls (`canWrite` to create, set a sender's colour
  and accept or dismiss; `isHouseholdAdmin` to rename, alias, merge, delete or
  colour a value; the `VocabularyView` row, §1.5)
- the sidebar's Upload and New note links (`canWrite`); their routes carry
  `meta.writerOnly`, so the `authGuard` sends a viewer who opens one to `/`
- the document page (#267): the title field, every value's in-place editor
  (tag and inline-add editors included), Arrange, the facet selects, note edit
  and restore, comment add, edit and delete, Resolve, Resolve all, Undo and
  Verify & next,
  Re-run extraction, the delete link, Restore in the trash banner and the
  payment split (`canWrite`); "Delete permanently" on the page and on
  Recently deleted (`isHouseholdAdmin`), where Restore is `canWrite`. A viewer
  sees *Only a member, an admin or an owner can change this document.* in the
  Actions card, the facets as text, and keeps Open, the previews, every
  download, the job history, the comments and Ask about this document. A viewer
  gets plain values, a plain-text title and no Arrange. Each component reads the
  auth store itself, so FacetEditor's mount in the spending drill is gated too,
  and `document-delete` carries `meta.writerOnly`
- the empty dashboard's cards and the AI budget banner's link (below)
- Charts: a card's actions menu (move up, move down, rename, delete) and
  dragging the cards on the board, *Edit chart* on a chart's page, *Save chart*
  under a drafted question, and the empty board's proposals (`canWrite`). A
  viewer still drafts and previews a question (`POST /api/spending/draft` is a
  viewer's route) and sees *Only a member, an admin or an owner can save a
  chart.* where Save would be; the empty board says *No charts yet.* with the
  same sentence, and asks for no facet counts
- held emails' *Ingest anyway* and *Dismiss* (`canWrite`); a viewer keeps the
  list, the filter and each trace
- the dashboard's to-do strip as a whole (`canWrite`): each task on it, marking
  documents reviewed or acting on a held email, is a member's. A viewer's
  dashboard asks for neither count

Everything else shows to every role. Where a control still shows to a role
the server refuses, the server answers `403` ([api.md §1.9.6](api.md)).

**Demo accounts.** The public demo (issue #252; [admin.md §1.1.8](admin.md),
[ADR 0003](adr/0003-public-demo-throwaway-accounts.md)) signs a visitor in as
a throwaway viewer of the demo household.
`UserOut.is_demo` marks the account, and the auth store reads it as `isDemo`.
The server refuses a demo account the routes below with `403` *Not available
in the demo.* ([api.md §1.9.6](api.md)), so the UI leaves out every control
that would lead to one:

- *Create household* in the user menu and on the choose page (`HouseholdList`
  without `can-create`): a demo account may not own a household
- *Leave household* on the household page: its only household is the demo's
- in Settings, the Account tab's *Change password* and *Delete your account*
  cards (the account has no password, and the daily reset deletes it), and
  the *Notifications* and *Connected apps* tabs with their panels: both reach
  outside the app
- the routes `new-household`, `invite` and `oauth-consent`, which carry
  `meta.notForDemo`. The `authGuard` sends a demo account that opens one to
  `/`, next to the `writerOnly` check. It does so only when the account has a
  household to land in, so a demo account without one (the reset deletes demo
  accounts first, so none is expected) never bounces between those pages and
  the dashboard

Everything a viewer may not do is already hidden by the role (above), since a
demo account is always a viewer.

**The demo banner.** `DemoBanner` is the design system's information Banner
(`tile` ground, `ink` text, an info icon, `role="note"`, no heading): ***Demo
library.*** *The documents are made up, and everything resets every day.*
(mockup `261205-demo-banner`, option B). No time is named, because the reset
runs on a UTC schedule that moves an hour against Amsterdam at the clock
change. The three Ask routes carry `meta.fullHeight` and leave it out: their
layout fills the screen under the 4rem header, so a line above would push the
composer off a phone's screen. No other layout assumes the header's height
inside the content box.

**Try the demo.** While `GET /api/auth/demo` answers `200`, `LoginView` adds an
*or* rule, a full-width secondary *Try the demo* button (`#try-demo`) and the
line *A library of made-up documents. No account needed.* under the sign-in
form (option D). The button calls `auth.startDemo()` (`POST /api/auth/demo`,
no body), which holds the new account and its household as signing in does,
then loads `/` fresh with `hardNavigate`, as switching household does. A `429` or `503` shows the server's sentence in the
page's error summary (*The demo is full. Try again tomorrow.*), and the button
is disabled while the request is out. A `404` (the demo turned off since the
page loaded) says so.

**Tests.** `stores/__tests__/auth.spec.ts`, `api/__tests__/account.spec.ts`,
`LoginView.spec.ts`, `DemoBanner.spec.ts`, `layouts/__tests__/DefaultLayout.spec.ts`,
`guard.spec.ts` (which pins the `notForDemo` list against the real route
table), and demo-against-non-demo cases in the `AppHeader`, `ChooseHouseholdView`,
`HouseholdSettingsView`, `SettingsView` and `AccountPanel` specs. The Charts,
held-email and dashboard specs check a viewer against a member;
`stores/__tests__/signedIn.ts` puts either in the store. `e2e/demo.spec.ts` runs
on all three projects: signed out, *Try the demo* lands on the dashboard with
the banner and seeded documents; the user menu offers no *Create household*;
Settings shows no password, delete, Notifications or Connected apps;
`/households/new` and `/invite` send the account home; on `/ask/new` there is
no banner and the composer is inside the viewport; a member still sees Settings
in full; axe on chromium. It needs `LIBRARY_DEMO_ENABLED` (set in
`e2e/compose.e2e.yml`) and `library demo setup` run in the worker, which the
CI e2e job does after creating its admin user. When `GET /api/auth/demo`
answers `404` it skips locally, and fails under `CI`, where a skip would
report as a pass.

**Empty household.** A household with no documents shows
`EmptyHouseholdStart` on the dashboard (`empty-library`; mockup decision 2A):
"No documents yet", then a card per way in that the role may use: *Upload*
(member and above, `start-upload` → `/upload`), *Forward mail* (member and
above, once the server has mail-in on, `start-forward` → *Get the address*,
`/household?tab=email-in`) and *Invite someone* (admin and above,
`start-invite` → `/household?tab=invites`). The Forward mail card asks
`GET /api/household/email` first and stays out until it answers `enabled:
true`, and when it fails; a viewer's page never asks. A viewer gets the
sentence only.

**AI budget.** When Ask or a chart draft answers `429`
`household_ai_budget_exhausted` ([api.md §1.26.6](api.md); `budgetExhausted()`
in `api/households.ts`), `AiBudgetBanner` says *AI budget used* with the
server's `detail` as written (what was spent, and when it starts again), not as
a form error. A member and above also get a link to the household's AI usage
(`/household?tab=ai-usage`).

**Deep links.** `?household=<id>` on any signed-in route switches, then loads
the same URL without the parameter. The household in use, a malformed id or a
`403` (not a member) only drops the parameter. The parameter survives the
sign-in redirect. Any site can link one, so any site can move a member's
session between households they already belong to (never into another), and
the page then names the household in the user menu.

**Tests.** `utils/__tests__/hardNavigate.spec.ts`, `api/__tests__/client.spec.ts`,
`stores/__tests__/auth.spec.ts`, `router/__tests__/guard.spec.ts`,
`components/households/__tests__/`, `ChooseHouseholdView.spec.ts`, and
`e2e/household-switch.spec.ts` on all three projects. The e2e plants a note, a
tag and a pinned saved view in each household and checks that after a switch,
a `?household=` link, another tab's switch, and a sign-out followed by another
person's sign-in, none of the other household's markers show on the dashboard,
in the sidebar, in the Tag filter or in search. Each absence is paired with the
same check finding the household's own marker; a search check waits for the
answer and for the household's unmarked second note to drop out. A value left
in `window` shows that switching, signing out and signing in each loaded a
fresh page. It also runs axe on the choose page, the open menu, the create
dialog and the consent page's household choice (chromium), and checks the
menu, the dialog and the consent card fit a 375px screen.

`e2e/household-settings.spec.ts` checks that a member sees only the
read-only tabs (no role select, no Remove, no Rename), and that a person in no
household lands on *Create your household*, gets an empty dashboard with the
Upload, Forward mail and Invite cards, has a Household link and no Admin link,
is sent home from `/admin`, and as owner sees all seven tabs. `e2e/invite.spec.ts` opens an
invite link signed out, signs in, lands back on the invite with its token,
joins, and after the fresh page sees the inviting household's note and not
their own household's; the spent link then says it no longer works and the API
answers `410`. Both run on all three projects, check for sideways scroll on
each page (the phone project is 375px), and run axe on chromium, each only once the tab's content has loaded (your own member row, the email triage settings, the invites list, an enabled *Start an export*), never on a loading placeholder. The width check (`expectNoHorizontalOverflow`, `e2e/fixtures/layout.ts`) measures `#app-content` inside the app shell, which clips rather than scrolls (`overflow-x-hidden`), and the document on a page without the shell. The API
client and the axe and viewport checks they share with
`household-switch.spec.ts` are in `e2e/fixtures/households.ts`.

### `src/components/layout/ThemeToggle.vue`

A `sr-only` checkbox bound to `@vueuse/core`'s `useDark({ selector: 'html' })`,
which adds/removes `.dark` on `<html>` and persists the choice. Sun/moon SVGs
swap via `dark:hidden` / `hidden dark:block`.

## 1.4 The `App*` component library

Thin SFC wrappers, painted with the role utilities (§1.2), live in `src/components/app/`, exported from
the barrel `src/components/app/index.ts`; shared TypeScript interfaces
(`SelectItem`, `ChoiceItem`, `ErrorSummaryItem`, `SummaryListRow`,
`SummaryListAction`) live in `src/components/app/types.ts` (re-exported by the
barrel). Views import from `'@/components/app'`.

Each `App*` component **preserves the public API of the `Gov*` wrapper it
replaced** — same props, emits, slots, and v-model — so the view migration was
largely an import swap. Notable shared conventions carried over: the field error
prop is `errorMessage`; option/choice lists are passed as `items`; form
components use `defineModel()`.

| Component | Replaces | What it does |
|-----------|----------|--------------|
| `AppButton` | GovButton | `.btn` + `variant`: `primary` (`bg-brand-fill text-on-brand`, one per screen), `secondary` (the outline button: `bg-panel`, `control-border` edge), `danger` (`bg-deficit-tint` fill and edge, `text-error-ink`, the edge taking the label's colour on hover: the one action on a screen that destroys something, "Delete document"; its confirming step is still the primary in `ConfirmDialog` or the confirmation page), `caution` (`bg-caution-tint` fill and edge, `text-caution`: an action that redoes work and can change the document's details, "Re-run extraction"; orange, never the to-do yellow), `warning` (an older name that still renders as the outline button, so its call sites keep working; a new destructive action uses `danger`), `inverse` (`text-brand` on `bg-panel`); optional `size` (`sm` → `.btn-sm`, `lg` → `.btn-lg`, default `.btn`); renders `<RouterLink>` for `to`, `<a role=button>` for `href`, else `<button>`. `preventDoubleClick` retained. Two states, as the Button card says (mockup `261212-unavailable-button`, option A; #309): `disabled` is **unavailable** (`aria-disabled="true"`, `opacity-40`, `cursor-not-allowed`, no hover change) and `busy` is **working** (`aria-busy="true"`, full colour, and `busy-label` or the slot says what is happening: "Saving…"). Neither sets the native `disabled` attribute, so the button keeps its place in the Tab order and its focus; a click on either is ignored (no `click` event, no form submit, no navigation). `busy` wins when both are set. `AppButtonUsage.spec.ts` checks that every working button has such a label. |
| `AppInput` | GovInput | `.form-input` with label/hint/error wiring + `aria-describedby`/`aria-invalid`; optional `list` for a `<datalist>`. |
| `AppTextarea` | GovTextarea | `.form-textarea` with the same label/hint/error wiring. Optional `maxlength` sets the native limit (the kind hint uses 300). |
| `AppSelect` | GovSelect | `.form-select`, options from `items: SelectItem[]` (`{value, text, disabled?}` — `disabled` is what lets a caller render a stored-but-invalid value truthfully instead of blank, as `ChartRuleEditor` does). Takes `testid` for the inner `<select>`, like `AppInput`. |
| `AppCheckboxes` | GovCheckboxes | `<fieldset>`/`<legend>` + `.form-checkbox` rows from `items: ChoiceItem[]`; Vue-driven conditional reveals via `conditional-<value>` slots; `string[]` model. |
| `AppRadios` | GovRadios | as `AppCheckboxes`, `.form-radio`, scalar model. |
| `AppChipPicker` | — (new) | Pick several values from a **closed** list (design system: ChipPicker). A box the inputs' height shows every chosen value as a chip with an × (`Remove <name>`); **+ Add**, or a press on the box, opens a native `<dialog>` (`.app-form-dialog`, a drawer on a phone; `36rem` from `sm` and `52rem` from `lg`) with a search field that only filters, a checklist in CSS columns (one, two from `sm`, three from `lg`: viewport breakpoints are right here because the dialog sits in the top layer) that scrolls inside a `div` (a `fieldset` will not shrink as a flex item), a count, Cancel and Done. Ticks go to a draft that Done applies and Cancel or Escape drops. A chosen value missing from `items` stays as a flagged `attention` chip and is listed ticked at the end of the checklist (`missingHint`). Its scrim is lighter than the other dialogs' (`ink/15`, `canvas/50` in dark): a chooser, not a warning. Focus starts in the search, or on the title under `(pointer: coarse)` so a phone keyboard does not cover the list, and returns to **+ Add**. `string[]` model; `dialogTitle` names the dialog. |
| `AppDateInput` | GovDateInput | **3-field** day/month/year inputs; v-model is an ISO `YYYY-MM-DD` string or `null`. Parse/format logic kept verbatim (no date-picker dependency). |
| `AppBadge` | GovTag | Pill chip (design system: TagChip). Keeps GovTag's `colour` prop and maps it to a meaning (brand.md §6.2): `yellow`/`orange` → `attention` on `attention-tint`, `red` → `error-ink` on `deficit-tint`, everything else → `ink` on `tile`. `green` and `turquoise`, the finished states, stay neutral and add a check icon. |
| `AppPanel` | GovPanel | Confirmation panel in `brand-fill` with `on-brand` text (title + body slots). |
| `AppDetails` | GovDetails | Native `<details>` disclosure with a `text-brand` summary. |
| `AppPopover` | — (new) | Behavioural primitive for the app's dropdown overlays: controlled `v-model:open`, Escape-closes-with-focus-return, outside-mousedown close, one `--z-popover` stacking token. `#trigger` slot (scoped `{ open, toggle, triggerRef }`) + panel default slot; `align` (`left`/`right`/`auto`/`none`) + caller-owned `panelClass`/`panelAttrs`. Anchored **in-flow** (no Teleport), so class-based alignment and the header dropdown's responsive positioning are preserved. Backs `FilterPill`, `DashboardFieldsMenu`, `SaveViewMenu`, the `JobsView` columns menu, and both `AppHeader` dropdowns; `SearchModal` stays a native `<dialog>` (a modal, not a popover). |
| `ConfirmDialog` | — (new) | Confirmation modal for destructive, irreversible actions. Native `<dialog>` + `showModal()` (same convention as `SearchModal`): focus containment, Escape/backdrop cancel. Parent owns `:open`; props `title`/`message`/`confirmLabel`/`busy`, emits `confirm`/`cancel` (Cancel is focused on open so a stray Enter never fires the destructive default). The confirming button is the primary `AppButton`. Drives permanent-delete confirmation in `RecentlyDeletedView` and the detail-view trash banner. |
| `AppBackLink` | GovBackLink | Chevron back link; `<RouterLink>`/`<a>`. |
| `AppBanner` | GovNotificationBanner | Banner with no coloured edge: `variant="error"` → `error-ink` on `deficit-tint`, success and information → `ink` on `tile`. Success and error carry `role="alert"`; only success focuses on mount. |
| `AppErrorSummary` | GovErrorSummary | Summary card in `error-ink` on `deficit-tint` listing `errors: ErrorSummaryItem[]`; **focuses itself on mount** and each link moves focus to its field (a11y preserved). |
| `AppErrorMessage` | GovErrorMessage | Standalone field-error paragraph with a visually-hidden "Error:" prefix. |
| `AppSummaryList` | GovSummaryList | Key/value rows with optional per-row "Change" action links. |
| `AppPagination` | GovPagination | Numeric pagination; props `{ page, totalPages }`, emits `change(page)`. **Still exported from the barrel but no longer mounted** — `DocumentListView` moved to infinite scroll (§1.5). |
| `AppFileUpload` | GovFileUpload | Drop-zone; v-model is `File[] \| null`; `multiple`/`accept` props. Below the zone it lists the **pending selection** (count + name + size per row, `[data-testid="selected-file"]`) with a per-row remove button, so the user can confirm/prune before submitting. In `multiple` mode new picks **accumulate** into the selection (de-duped by name+size+mtime); single mode replaces. Removing the last file resets the model to `null`. |
| — | GovServiceNavigation | **Removed** — its job is now split between `AppSidebar` (nav) and `AppHeader` (search trigger, theme toggle, user menu). |

Two retained custom components, on the same role utilities:

- `src/components/SearchModal.vue` — the search-and-filter modal (§1.5).
- `src/components/AppProgressBar.vue` — upload progress bar; a
  `bg-brand-fill` fill on a `bg-tile` track, `role="progressbar"` with `aria-valuenow`/`aria-label`.

## 1.5 Views and routes

The app's views live in `src/views/`; routes and the auth guard are in
`src/router/index.ts`. Search is **not** a route — it is a modal opened from
several entry points (see "Search modal" below).

| View | Route | Notes |
|------|-------|-------|
| `DocumentListView` | `/` (`documents`) | Dashboard of documents in the per-machine **Layout** (rows, tiles, table or list; see §1.2 "Dashboard layouts"). The default is **Rows**. What follows describes the **Tiles** layout, a grid of elevated `.app-doc-card` surfaces (§1.2), where most of the view's features first appeared; per-tile metadata is driven by the user's saved `dashboardFields` preference, rendered **in the stored order** (the shared `DocumentFields.vue` iterates `auth.dashboardFields`, with the ungated "Needs review" badge pinned first — see the dashboard fields picker in §1.5); `AppBadge` tags; a clamped 3-line **summary excerpt** (`[data-testid="doc-summary"]`, hidden when an active search snippet is shown so the snippet wins); a one-shot flash `AppBanner`. **Infinite scroll** (not numbered pagination): the list *accumulates* — an `@vueuse/core` `useIntersectionObserver` on a foot sentinel appends the next batch (`PAGE_SIZE = 25`) as it scrolls into view, with a visible **Load more** button (the a11y / no-`IntersectionObserver` fallback — jsdom has none) and a **Loading more…** indicator. A filter change resets the list to empty and re-fetches; an in-flight fetch from a superseded filter is discarded via an `AbortController` plus a `generation` guard. A deep-linked `?page=N` loads the first N batches' worth (`limit = N × PAGE_SIZE`) in one go so the link round-trips, then scrolling appends one batch at a time from `offset = items.length`. The whole tile is a click target via a **stretched title link** (`after:absolute after:inset-0` over the `relative` card — a single anchor, no nested links). Tiles with no thumbnail show the file-type label, except PDFs with no thumbnail (unrenderable, usually password-protected) which show a **padlock placeholder** (`isLockedPdf`). **Any text document** (`text/*` — both `text/plain` and `text/markdown`, e.g. email bodies, notes, plain-text uploads) that has metadata instead renders a **metadata "facsimile"** in the preview area (`[data-testid="markdown-preview"]`) — built purely from existing list-item fields: the **title** as a heading line (`text-base`), then one line each (`text-sm`) for **Kind, From (sender), To (recipient), Date (`document_date`)**, with empty fields omitted — sized up for readability — rather than the generic "Text" placeholder; a text document with no metadata still shows "Text". All search/filter state lives in the URL query. **Live status:** watches `jobsStore.lastEvent` and patches a tile's `status` (its Processing/Failed badge) **in place** as that document advances — no refetch, so scroll position and accumulated pages are preserved. |
| `DocumentDetailView` | `/documents/:id` (`document-detail`) | The page opens with one **top row** (`[data-testid="doc-toprow"]`): a **Documents** back link, the **previous/next document** nav (`[data-testid="doc-neighbors"]`: 34px icon buttons `doc-prev`/`doc-next`, named "Previous document" and "Next document" by `aria-label`, → the neighbouring `document-detail` routes; a missing neighbour keeps its place as a faded, inert arrow) and **Arrange**. Neighbours are computed by the **`useDocumentNeighbors`** composable (`src/composables/useDocumentNeighbors.ts`) and navigate **by document id** — Next → next-higher id (N+1), Previous → next-lower id (N-1), independent of the list sort (stepping in id order reads as intuitive; following the default newest-first sort sent "Next" to an *older*, lower id). There is no server neighbour endpoint and no `id` sort, so it scans `GET /api/documents` by `added_date desc` (effectively id-descending, since `created_at` and the autoincrement id are both set at insert), paginating (100/page, capped at 20 pages) and reading the nearest ids either side of the current one **numerically** — correct even if two documents tie on `added_date`. It is self-contained (survives a cold deep-link), degrades to no-neighbours on a fetch error, and hides a direction at the ends of the list. **Since #140 the scan follows the ACTIVE FILTER SET** when the detail route carries one: a document tile links with the dashboard's current query (`detailQuery`, only when `hasActiveFilters`), the detail view parses it back with the same `parseDocumentQuery` the dashboard uses, and both neighbour links carry it onward so stepping keeps following the set. With no filter params — a cold deep-link, a shared URL — empty filters read as "not filtered" and the whole-archive scan is unchanged, with no special case. Note this is **not** a reversal of the decision against following the list *sort*: that was rejected because the *direction* read wrong, and order within the set is still id-ascending; only membership changed. The early-exit optimisation survives filtering because a filter is a `WHERE`, not an `ORDER BY`, so a filtered scan is still id-descending. A scope indicator (`[data-testid="doc-neighbors-scope"]`) makes the mode visible rather than silent: **"2 of 3"** for a single-page filter set (position counts id-ascending, so Next increases it), **"In your filtered results"** when the set spans more than one page — counting it would cost round-trips navigation does not need, so the position is withheld rather than guessed — and **"No longer matches this filter"** when the open document has dropped out of its own set, which happens naturally when you relabel it from this very page; navigation still walks the set, but no false position is claimed. The API-filter mapping (`toDocumentFilters`) lives in `utils/documentQuery.ts` and is shared with `DocumentListView`, so the neighbour scan cannot drift into following a subtly different set from the list itself. The whole bar is hidden while in **review-queue** mode (the queue bar owns navigation there) and for **trashed** documents (excluded from the list, so they have no neighbours). Then a full-width **hero header card** (option E; see "The hero, the top row and the Actions card" below): on the left the title (`h1#document-title`, an in-place title field: see "Editing in place, and Arrange" below), the summary, an **"Ask about this document"** button (`[data-testid="ask-about-document"]`) — a **primary (violet) `AppButton`** (secondary in review-queue mode, where the queue bar's **Next** is the one primary) with a chat icon — and the stamp line; on the right the property list, which drops under the left column on a narrow card. That button opens the Ask view in a **new tab** (`target="_blank"`) at `{ name: 'ask', query: { q: <prompt> } }` — `AppButton` gained a `target` prop that passes through to its `RouterLink`/anchor form and auto-adds `rel="noopener"` for `_blank`. The pre-filled prompt reads `Tell me about the document "<title>" (<kind> from <sender>, <date>): ` — any missing kind/sender/date is gracefully omitted (no empty parentheses), and the title falls back to `original_filename` then a generic `this document`. This is **pre-fill only**: there is no backend change and no document-scoped retrieval — the prompt just names the document so the existing Ask RAG surfaces it (see [ask.md §1.2](ask.md)). Both the hero button and the floating **Action dock** (below) render as real `target="_blank"` anchors sharing one `askHref` computed (`router.resolve({ name: 'ask', query: { q: askPrompt } }).href`), so native new-tab affordances (middle-click, cmd/ctrl-click, "open in new tab") work on either. Once the hero has scrolled off screen — tracked by an `IntersectionObserver` on `#document-hero` — the **`ActionDock.vue`** component mounts (extracted from this view and renamed from the earlier inline "island"): a `sticky` (not `fixed`) full-content-width wrapper (`[data-testid="action-dock-wrapper"]`, `v-if` on the whole component, not `v-show`, so it is fully absent from the DOM while the hero is visible) keeps it inside the page's own scroll container rather than floating over the sidebar, and holds a pill (`[data-testid="action-dock"]`) with the hero's two primary actions: an **Ask** anchor (`[data-testid="action-dock-ask"]`, the same `askHref`/new-tab anchor as the hero button); its **Edit/Done** toggle went on 2026-12-11, when fields began to edit in place. The dock's on-screen position is a per-user preference — one of `top-left` / `top-middle` / `top-right` (default) / `bottom-left` / `bottom-right` — read from `dockPosition` on the auth store and set via **Settings → Appearance → Action dock position** (`PUT /api/settings/appearance`; see [api.md §1.10.3](api.md)); the `top-*` positions carry a `top-16` offset so the dock clears the sticky, fixed-height (`h-16`) `AppHeader` instead of rendering underneath it. The pill row is then inset from that edge (`top-4` / `bottom-4`) so it floats with a comfortable gap rather than squished flush against the header / viewport bottom, and its horizontal padding matches the navbar (`px-4 sm:px-6 lg:px-8`) so a left/right-anchored dock lines up with the header's outermost elements (which span the full content width) rather than the narrower, max-width-capped main column. The hero's **property list** (Kind · Sender · **Recipient** · Date on document · Amount, plus opt-in Language / Due date / Expiry date hidden by default) is rendered from the per-machine `useDocumentLayout` field list (see **Arrange** in the component-structure section below); for a viewer it shows only fields that are both *visible* in the saved layout and *populated* (no em-dash filler), and for a writer an empty visible field reads *Not set*. When the document was added (`created_at`) and last edited (`updated_at`, which bumps on any change incl. tags/projects) are not fields: they are the **stamp line** under the summary ("Added 11 Dec 2026, 21:25 · Edited 11 Dec, 21:26", `DocumentStampLine.vue`). In the panel, the document's **tags are neutral `AppBadge` chips** (`colour="grey"`: a tag is read by its name, brand.md §6.2), and its **projects are `AppBadge` pills wrapped in `RouterLink`s** (`[data-testid="project-badge"]`, each → `/?project=<slug>` to filter the dashboard to that project). Below the hero, **two columns on desktop**: the **metadata panel on the left** and the **preview pane on the right**. The panel is one card, `DocumentMetadataEditor.vue`, holding every field group the hero does not show as a collapsible section, then the facets and a read-only System block (see "DocumentDetailView component structure" below; it was four tiles from 2026-07-09 to 2026-09-06). **Topics** sit in its Classification section. Each field is a row, label beside value once the panel is wide enough (an `@md:` container query), with `line` hairlines between rows (design system: SummaryList); an open editor takes the value's place in its row. Values are `text-base`, and labels are sentence-case 13px semibold `text-ink-secondary`; an empty value reads *Not set* for someone who may write it and an em-dash for a viewer. Every value **edits in place** (see "Editing in place, and Arrange" below): each field **autosaves independently** the moment its edit commits (native `change` bubbles from the input to the field wrapper; one-line fields also commit on Enter), PATCHing **only that field** via the existing per-field endpoint. There is **no global Save/Cancel**. A dirty-check guards against needless PATCHes, a server-canonicalised value (e.g. slugified tags) is re-synced back into the editor, a brief **"Saved"** indicator with a check icon (`text-ink-secondary`) appears per field (`[data-testid="saved-<field>"]`), and validation/save errors show **inline per field** (`fieldError[field]`). Rows keep their `row-<field>`/`row-value` hooks; the **Tags** row (`#edit-tags`, in the Classification section) is a **token multiselect** (`AppMultiSelect`) over tag **slugs** — selected tags show as removable chips, an input filters existing tags (from the shared taxonomy cache) into a menu, and typing a slug that matches nothing offers a **"Create …"** option; every add/remove autosaves the full-replacement slug list and refreshes the taxonomy cache, and at rest tags render as `AppBadge` chips linking to the tag-filtered dashboard (`[data-testid="tag-badge"]`, `/?tag=<slug>`). The **Projects** row (`#edit-projects`, in the Classification section) is a **token multiselect** (`AppMultiSelect`): selected projects show as removable chips, an input filters existing projects (from the shared taxonomy cache) into a menu, and typing a name that matches nothing offers a **"Create …"** option — every add/remove autosaves the full-replacement `projects` list via PATCH (unknown names upserted server-side), then refreshes the taxonomy cache so a newly created project is offered everywhere. In the **Sender & recipient** section, the **Recipient** field — like Kind — is an `AppSelect` dropdown ("Not set" + every known recipient, options from the shared taxonomy cache via `GET /api/recipients`) with an inline **"Add recipient…"** affordance (a sentinel option that reveals a text input to name a brand-new recipient without leaving the page); both paths PATCH `{recipient: <name>|null}`, upserted case-insensitively server-side, and after an inline add the dropdown options reload so the new name appears. The System group's **OCR confidence** (`[data-testid="ocr-confidence"]`) shows the engine score as a percentage, or — when null — distinguishes provenance: **"Imported (Paperless) — text layer reused from Paperless — no OCR re-run"** when `source === 'import'`, otherwise **"Not applicable — born-digital text — no OCR run"** (born-digital PDFs and plain-text uploads skip OCR, so no confidence is recorded — see [ingestion.md](ingestion.md)). The refined per-page **markdown** is a **first-class reader card** ("Document text", `[data-testid="markdown-content"]`) **eagerly fetched on load** from `GET /api/documents/{id}/markdown` (no longer a collapsed `View markdown` disclosure): pages render continuously with `marked` + `DOMPurify`, a "Page N" separator only when `page_count > 1`. For a born-digital `.md`/`.txt` with no PDF/image, this reader **is** the primary pane — the "No preview is available" fallback is suppressed when readable text exists (`hasReadableText`). The raw `ocr_text` is not surfaced in the UI (it still backs full-text search). The preview card has a slim **header bar** with **Open** (new tab → inline URL) and **Download** (attachment → searchable PDF when present, else original; a `DownloadLink`, see §1.6.1 for the iOS home-screen behaviour) buttons, so the document window itself stays chrome-free. PDF rendering is handled by **`DocumentPdfPreview.vue`** (`pdfjs-dist`): pdf.js decodes the file in a Vite-bundled worker and renders every page to a `<canvas>`, scaled to fit the container width (`devicePixelRatio`-aware). Pages load lazily via `IntersectionObserver` (300 px root-margin look-ahead), so only visible pages are rendered; a faded first-page thumbnail (`poster` prop, when a thumbnail exists) is shown while loading. This produces identical output across Chrome, Firefox, and Safari — there is no native viewer chrome, no per-engine toolbar quirk, and no UA-sniffing. Three fallback states: **loading** (spinner + optional poster), **password** (padlock icon + Open link), and **error** (Open + Download links). Stacks on mobile, preview first; both columns are `min-w-0` and text containers `break-words` so long titles/values wrap rather than widen the page (which made iOS Safari zoom in). **Deleted (trash) documents:** the view fetches with `getDocument(id, { includeDeleted: true })`, so a title click from **Recently Deleted** opens a soft-deleted document **read-only** instead of 404ing. When the loaded document has `deleted_at` set, a neutral **trash banner** (`bg-tile`, `[data-testid="trash-banner"]`) renders above the hero with **Restore** (`[data-testid="trash-restore"]` → `POST .../restore`, clears the banner) and **Delete permanently** (`[data-testid="trash-purge"]`, opens a `ConfirmDialog` → `DELETE .../permanent`, then routes back to `/deleted`); the ordinary soft-delete link is hidden while deleted. **Live status:** watches `jobsStore.lastEvent` and, on an event for *this* document, refetches it (`getDocument`) so the Status pill and any pipeline-filled metadata refresh without a reload — suppressed while a re-extraction poll is running, which owns refreshes then. A **Comments** card (`DocumentComments.vue`, `[data-testid="document-comments"]`) sits in the metadata column, by default after the metadata section tiles and before Actions: an "Add a comment" `AppTextarea` + submit button, then a newest-first list of existing comments (each showing its dated `created_at` timestamp — a comment's recorded date, not the document's own date — plus per-comment **Edit**/**Delete** controls, `[data-testid="comment-item-{id}"]`/`comment-edit-{id}`/`comment-delete-{id}`); at most one comment is in edit mode at a time (singleton `comment-edit-body`/`comment-edit-save`/`comment-edit-cancel` testids, mirroring `NoteEditorPanel`'s pattern). A comment is a NEW concept, distinct from a note: a note is its own `source='note'` Document, while a comment is user-authored dated text attached to an *existing* document via `POST`/`PATCH`/`DELETE /api/documents/{id}/comments[/{cid}]` ([api.md §1.19](api.md)); every add/edit/delete re-fetches the parent document (`@changed`) and queues a re-embed so `/ask` can find the document through its comments. The card is registered as card id `'comments'` in `useDocumentLayout`'s `DEFAULT_CARD_COLUMNS` (in the left/metadata column by default; see the component-structure section below), so it participates in **Arrange**'s free-form drag like any other section card. The **Actions** card (`DocumentActionsCard.vue`) has the two downloads, a **View job history** link (`[data-testid="view-job-history"]`) → `/jobs?document_id=<id>`, and, for a writer, **Re-run extraction** and **Delete document** (see "The hero, the top row and the Actions card" below). Below it, a **History** card (`DocumentHistoryTimeline`, `[data-testid="document-history"]`) renders the document's `events` audit trail as a **reverse-chronological** timeline of **humanized milestones** (newest first — the most recent event sits at the top; equal timestamps keep their incoming order via a stable sort) (Ingested, OCR complete, Description & metadata added, Indexed for search, Edited, Projects changed, …). It is meant to be the **self-sufficient record of how the document was processed**, so processing-relevant steps carry a small breakdown rather than a bare label: the **extraction** milestone (`extraction_completed`) shows a **method sentence** describing how the input was sent — distinguishing normal OCR-text extraction, the "OCR was unusable → original file sent" case, the **model-only escalation**, and, set in medium-weight `text-ink` against the others' `text-ink-secondary`, the **vision fallback** (`[data-testid="history-extraction-method"]`, when the low-confidence retry re-read the original file — `escalated` + `input_mode` ∈ {document, image}) — plus a wrapped row of small labelled **chips** (`[data-testid="history-extraction-chip"]`: model, confidence, and cost). An **`extraction_skipped`** step is now surfaced as its own milestone (labelled "Extraction skipped") with its reason (budget skips show spent-of-budget; input/file skips show the detail string), and **failure** steps (`extraction_failed` / `ocr_failed` / `markdown_failed` / `embedding_failed`) surface their carried error message (`[data-testid="history-secondary"]`). The noisy per-stage `status_changed` transitions and the low-signal `*_skipped` events (`embedding_skipped`, …) remain hidden by default; only `extraction_skipped` graduates to a milestone. A **"Show all events"** disclosure (`[data-testid="history-show-all"]`) still reveals the complete raw log (including raw token counts, which stay out of the curated view). **Topics** (the auto-extracted subject phrases) render as **read-only** neutral `AppBadge` chips (`[data-testid="topic-badge"]`) inside the panel's **Classification** section (below its fields, shown whenever non-empty) — there is **no topics editor** (topics are owned by extraction and indexed for search; see [api.md §1.5](api.md)); only `tags` remain editable. **Notes** (`source === 'note'`) get a dedicated surface instead of the generic per-field editor: a page-wide note **Edit** toggle reveals a markdown-body draft (no separate title field — the title is the body's first line via `deriveNoteTitle`) with the **same edit / split / preview view-mode toggle** as the note-create view (shared via the `useMarkdownEditorMode` composable and the `library:note-editor-mode` storage key, so the preference is global) and a live sanitised preview pane (`[data-testid="note-edit-preview"]`), that `PATCH /api/notes/{id}` in place (`updateNote`, sending `{title: deriveNoteTitle(body), body_markdown}`), and a collapsible **version-history** panel (`listNoteVersions`) lists each snapshot with a per-version **Restore** action (`restoreNoteVersion`) — see [api.md §1.17](api.md). |
| `DocumentDeleteView` | `/documents/:id/delete` (`document-delete`) | A confirmation page (its own URL, not a JS modal): the confirming **Yes, delete this document** is the primary `AppButton` (the red `danger` button on the document page opens this page; the primary here carries the delete out), with an `AppBackLink` cancel. Its warning says the document moves to **Recently deleted**, where it can be restored until it is permanently removed: the delete is a soft delete (`deleted_at`). |
| `RecentlyDeletedView` | `/deleted` (`documents-deleted`) | The **Recently Deleted** holding area: an `.app-doc-grid` mosaic of soft-deleted documents (`GET /api/documents/deleted`), each tile (`[data-testid="doc-card"]`) showing the title (→ detail), kind·sender, the deleted date, and a countdown (`[data-testid="purge-countdown"]`, "Purges in N days" / "Purges soon" at 0). A per-tile **Restore** button (`[data-testid="restore-<id>"]`) calls `POST /api/documents/{id}/restore`, removes the card, and shows a success `AppBanner` (`[data-testid="flash-banner"]`). A per-tile **Delete permanently** button (`[data-testid="purge-<id>"]`) opens a `ConfirmDialog`; confirming calls `DELETE /api/documents/{id}/permanent`, removes the card, and flashes. Permanent delete is a household admin's: for anyone else the server's `403` text is flashed as it is, since trying again would not help. The title links to the detail route, which opens the deleted document **read-only** (the detail view fetches with `?include_deleted=true` and shows a trash banner) rather than 404ing. Loading / error / empty (`[data-testid="deleted-empty"]`) states; an intro line names the `retention_days` window. Reached from the sidebar **Recently Deleted** link (`[data-testid="sidebar-deleted-link"]`). See [api.md §1.6](api.md). |
| `UploadView` | `/upload` (`upload`) | `AppFileUpload` drop-zone (`accept` covers images, PDF, and **text/markdown notes** — `.md`/`.markdown`/`.txt`); each file uploads independently with its own `AppProgressBar`, then polls until `indexed`/`failed`; duplicate/error states via `AppBanner`/`AppErrorSummary`. A household at its storage quota (`403` `household_storage_full`) and an upload past the hourly limit for the person or the household (`429`) get the server's `detail` as written ([api.md §1.2.1](api.md), [§1.26.9](api.md)). |
| `NewNoteView` | `/notes/new` (`note-new`) | In-app **note authoring**: a `#new-note-form` with an `AppTextarea` markdown body (`#note-body`) and a **live preview** (`[data-testid="note-preview"]`) rendered through the same `marked` + **DOMPurify** sanitise pipeline as the detail-view reader. The "first line becomes the title; Markdown supported" guidance lives in the **`PageHeader` description** (not a hint above the editor), so the edit and preview panes start at the same top edge and stay vertically aligned. An **edit / split / preview** view-mode toggle (Split is the default; the wide-only Split button hides on narrow screens) controls which panes show — sourced from the shared **`useMarkdownEditorMode`** composable (`src/composables/useMarkdownEditorMode.ts`) and persisted per-machine under the `library:note-editor-mode` storage key, so the same preference drives the in-place note editor in `DocumentDetailView` (a display-size preference — [frontend-view-principles.md](frontend-view-principles.md) §4). There is **no separate title field** — the **title is the first line of the body** (`deriveNoteTitle` in `src/utils/noteTitle.ts`: first non-empty line, leading markdown heading marker stripped, capped at 200 chars). Save (`#note-save`, disabled until that first line is non-empty) `POST`s `{title: deriveNoteTitle(body), body_markdown}` to `/api/notes` (`src/api/notes.ts`) and routes to the new note's `document-detail`; API failures surface in `AppErrorSummary`. Reached from the sidebar **New note** link (`data-testid="sidebar-notes-link"`). |
| `AskView` | `/ask` (`ask`), `/ask/new` (`ask-new`), `/ask/:threadId(\d+)` (`ask-thread`) | **Chat-app layout** (2026-10-22; see [ask.md §1.6](ask.md) *Web UI*). One frameless column fills the area under the app header on every breakpoint (`#ask-page`: `-mx-4 -my-8 sm:-mx-6 lg:-mx-8`, `h-[calc(100dvh-4rem)]`, cancelling `#app-page`'s padding): `AskThreadBar` (title ▾ switcher `[data-testid="ask-switcher"]` with `thread-search` + `thread-item`s, ⋯ `ask-title-actions` → Rename / two-step Delete, the `lg+`-only `ask-view-mode` toggle, `ask-search-conversations`, ＋ `new-conversation`), the transcript (`ask-transcript`, the only scroll area) and `AskComposer` docked at the bottom. Transcript and composer share one centred `max-w-3xl` column with the side padding OUTSIDE it, so answers and composer have identical edges (`e2e/ask-chat-layout.spec.ts`). There is no conversation rail and no mobile list screen: `/ask` and `/ask/new` both show a new conversation (greeting + `ask-example-prompt`s). Each `AskTurn` is a question (`ask-doc-block` + `ask-doc-role` in document view, the `lg+` default since 2026-12-26; the bubble `ask-question-bubble` in conversation view and on every narrower screen) over plain answer text (`ask-answer`, sanitized markdown via `components/ask/renderAnswer.ts`, tables wrapped in `.ask-table-wrap`), then closed `<details>` rows `ask-tools` ("Used N tools") and `ask-citations-disclosure` ("Citations (N)", label in its own span for an anchored e2e match), then `ask-actions`: `ask-copy` (markdown to clipboard), `ask-retry` (latest turn only) and `ask-meta` (cost: "API-equivalent: $x" when the turn's `backend` is `subscription`, "Estimated cost: $x" otherwise). `ask-edit-start` opens an inline editor (`ask-edit-input` / `-submit` / `-cancel`, with `ask-edit-note` counting the turns it will drop). Retry and edit send `replace_from_turn_id`; the pending replacement shows at once and the previous turns are restored on failure. `AskComposer` is one rounded box (`ask-form`): image previews, auto-growing `#ask-question`, `ask-image-attach` (＋) left, `ask-submit` right (↑ Send, disabled when empty; ■ Stop while answering, `aria-label` tells them apart), with `ask-model-chip` ("Opus 4.8 · Subscription", from the household's `GET /api/settings/llm-backends`: the model and the backend that answers in this household, never the host's fields, which are null for a member) under it and a canvas-coloured fade above it. Keys: Cmd/Ctrl+Enter always sends, Shift+Enter / Ctrl+J insert a newline, plain Enter sends at `lg+` only, never mid-IME. Layout preference `library:ask-view-mode-v2` (default conversation; clamped, not overwritten, below `lg`). Errors render in `AppErrorSummary` inside the column; a 503 shows the server's `detail`, and only a body-less 503 gets the generic "unavailable right now". A successful answer never shows an error: URL sync and the new thread's title fetch run after the answer renders, outside its `catch`. Opening a thread scrolls to its top; a new answer scrolls to the bottom. |
| `SettingsView` | `/settings` (`settings`) | Tabbed settings, **personal only** (`role="tablist"`): the household's shared settings are on `/household`, the operator's on `/admin`. **Account** tab, first and open by default (`components/account/AccountPanel.vue`, mockup `261203-account-pages`, decided 3A): three cards in view. *Email*: the address from `/api/auth/me` and a *Confirmed* / *Not confirmed yet* pill (`account-email-state`); while not confirmed, *Send the link again* (`account-resend`) → `POST /api/auth/verify-email/resend`; an account with no address says so. *Change password*: current and new password in place → `POST /api/auth/password`; a `403` goes on the current field, a `422` (the policy's reason) on the new one; every other session is signed out, this one stays. *Delete your account* (`account-delete`, a heading in `error-ink`): what goes (every household where you are the only member, with its documents; your Ask conversations, saved views, exports, sign-ins and connected apps; in shared households your documents, notes and comments stay without a name), the password, then a `ConfirmDialog` → `DELETE /api/auth/me` with the password, and on `204` a fresh page at `/login` (`hardNavigate`). A `403` goes on the password field and a `409` (the only owner of a household with other members, or the last operator) shows the server's sentence. **Dashboard** tab: the shared **`DashboardFieldsEditor`** (checkbox per field **plus drag/Up-Down reorder** and "Reset to defaults" — the same component the dashboard "Fields" popover uses, see §1.5), with an explicit **Save changes** → `PUT /api/settings`. **Appearance** tab: page-canvas tone swatches (`BACKGROUND_TONES`) **and** a document-tile preview choice (`TILE_PREVIEWS`: full-width top crop, the default, vs whole-page letterbox), both applying live and auto-saving per click → `PUT /api/settings/appearance` (optimistic store update so the canvas/tiles repaint instantly; reverts on failure). The same tab also has an **Action dock position** card (`[data-testid="settings-dock-position"]`, `role="radiogroup"`): five buttons — `dock-position-top-left` / `dock-position-top-middle` / `dock-position-top-right` (default) / `dock-position-bottom-left` / `dock-position-bottom-right` — choosing where the document-detail page's floating **Action dock** (§1.5, `DocumentDetailView` component structure) appears; picking one auto-saves the same way, optimistically updating `auth.dockPosition` → `PUT /api/settings/appearance`. A **Phone columns** card (`[data-testid="settings-phone-columns"]`, `role="radiogroup"`, buttons `phone-columns-1`/`phone-columns-2`/`phone-columns-3`) sets how many dashboard tile columns render on phone-width screens (`< 641px`; default **2**, was 1 before this preference existed — existing users' phones flip to 2 columns) — a server-synced account preference (`phone_columns` on `auth.phoneColumns`, stored in the `user.preferences` JSON blob, no DB migration) driving the `--doc-grid-cols-phone` CSS var read by `.app-doc-grid` (§1.4); the tablet band stays fixed at 2 and the desktop `--doc-grid-cols` "tiles per row" control (a separate, `localStorage`-only preference) is unaffected. Picking a count auto-saves the same optimistic way → `PUT /api/settings/appearance`. A **Tile description on mobile** card (`[data-testid="hide-summary-mobile"]`, a `.form-checkbox`) toggles `hide_summary_mobile` (on `auth.hideSummaryMobile`, default off) — a server-synced account preference that, when on, removes each dashboard tile's description on phone-width screens (`<= 640px`) via a reactive `v-if` in DocumentListView (§1.4); larger screens always show it. Toggling auto-saves the same optimistic way → `PUT /api/settings/appearance`. Also a **Document type colours** card: one row per kind (loaded via `GET /api/kinds`, ordered most-used first) with a native colour picker, one-click `SUGGESTED_COLORS` swatches, a per-kind **Default** reset and a **Reset all**, saving the sparse override map → `PUT /api/settings/kind-colors` (optimistic; `resolveKindColor` in `utils/kindColor.ts` resolves override → `DEFAULT_KIND_COLORS` → neutral). All three surface success/error via `AppBanner`/`AppErrorSummary`. **Ask** tab (`[data-testid="tab-ask-btn"]` / panel `tab-ask`): one **About you** card — a free-text `AppTextarea` (`ask-profile`, seeded from `auth.askProfile`) for facts the documents never state (who lives with the user, current address, whose car, employer) that the Ask system prompt carries on every turn as authoritative personal context ([ask.md §1.2, *Archive context*](ask.md)). Free text, so an **explicit Save** (`form[data-testid="ask-profile-form"]`) rather than the Appearance tab's save-per-click — typing never saves, and a half-typed note never reaches the prompt. Saves with `PUT /api/settings/ask-profile` ([api.md §1.10.11](api.md)), mirrors the echoed value onto the store, and shows `ask-profile-saved`; a failure shows `ask-profile-error` (a 422 names the character cap, `ASK_PROFILE_MAX_CHARS`) and keeps the typed text. **Notifications** tab (`[data-testid="tab-notifications-btn"]` / panel `tab-notifications`): the per-user push/forward preferences — a master `enabled` switch, Pushover app token / user key (write-only: the read model returns only `pushover_app_token_set` / `pushover_user_key_set`, and sending "" keeps the stored secret) and optional device, a checkbox per notifiable event (`NOTIFICATION_EVENTS`: document processed, processing failed, needs review, duplicate, email held), an **Include a picture of the first page** checkbox (`notifications-include-image`, off by default, with a hint that the picture goes to Pushover), and a list of email-forward addresses — saved with `PUT /api/settings/notifications` and mirrored onto `auth.notificationSettings`. Credentials are validated at save time, so a bad token is a `422` rather than a push that silently never arrives. **Connected apps** tab (`[data-testid="tab-connected-apps-btn"]` / panel `tab-connected-apps`, last): the MCP clients the user approved over OAuth, fetched **lazily on the tab's first show** from `GET /api/oauth/grants` ([api.md §1.9.4](api.md)). One row per app (`connected-app-<id>`): the name (*Unnamed app* when the client registered none), **Connected** and **Last used** (`formatDateTime`, or *Not used yet*). *Disconnect* (`connected-app-revoke-<id>`) opens an inline confirmation on `attention-tint` in the row (`connected-app-confirm-<id>`, never a browser `confirm()`) whose *Disconnect <app>* (`connected-app-confirm-revoke-<id>`) sends `DELETE /api/oauth/grants/{id}` and drops the row with a success banner (`connected-apps-revoked`); a `404` there also drops the row (already gone). Empty state `connected-apps-empty`; a `404` on the list means OAuth is off and shows `connected-apps-off` (naming `LIBRARY_PUBLIC_BASE_URL`) instead of an error; any other failure shows `connected-apps-error` with *Try again*. With six tabs the tablist (`#settings-tablist`) is wider than a phone, so it scrolls sideways (`overflow-x-auto`, tabs `shrink-0 whitespace-nowrap`) instead of clipping the last tabs; its tabs drop AdminView's `-mb-px`, which inside a scroll container became a 1px vertical scroll. | 
| `SpendingBoardView` | `/charts` (`charts`) | **The spending board.** One `SpendingCard` per saved `Chart`, ordered by `ordinal` then name — never by document count, which lives on a card's *data* (`ChartData.documents`), not on `Chart` itself, and must never leak into sort order. Reorder is one function, two triggers (spec §4.2): a card's overflow-menu **move up** / **move down**, and whole-card drag via SortableJS (the `DashboardFieldsEditor.vue` pattern); only the ordinals that actually moved are `PATCH`ed. Every chart's data loads in parallel (`Promise.allSettled`) so one chart's fetch failure renders inline on that card (`SpendingCard`'s own `error` prop) rather than as a page banner hiding the ones that loaded; a card whose first load hasn't resolved shows a skeleton (`spending-card-placeholder`) instead of an empty rectangle. The header's `#controls` slot holds **`QuestionDraft`** (free-text "ask a question" → `POST /api/spending/draft` → save) and a labelled `CurrencySelect` bound to **`useChartsCurrency()`** (`library:charts-board-currency`, per-machine, defaults to `useCurrencyOptions()[0]`): every card's `/data` is fetched with `currency` set to it, a change reloads every card, it is the currency new charts (the empty state's "All spending" included) are created in, and `SpendingWorkspaceView` opens in it and writes a change back to it. Zero charts renders **`SpendingEmptyState`** instead of the grid. Above all of it, in every state of the board (loading, a failed list, no charts, the grid), sits the fixed **Documents added** card (`DocumentsAddedChart`, below): not a saved chart, so it is outside the sortable grid and never reordered. Reachable from the sidebar **Charts** link (`[data-testid="sidebar-charts-link"]`). See "Spending board and workspace" below for the component set and the container-query geometry. |
| `SpendingWorkspaceView` | `/charts/:chartId(\d+)` (`spending-workspace`) | **One saved chart, examined in full**: a toolbar (grain / split / date range / currency), an **Edit chart** trigger (`workspace-edit-rule`, opening `ChartRuleEditor`: name, split and rule), the stacked `SpendingChart`, `SpendingLegend`, the `SpendingFooter` accounting statement, and `SpendingDrillPanel` (opened from a bar, a folded "Other" segment, or a footer bucket). The editor trigger is in `PageHeader`'s `#actions` slot, **not** in `workspace-toolbar` — that element is `hidden` below `@3xl/workspace`, and editing what a chart matches has to be reachable at every width. This is the only entry point: there is none on the board card. Fetches the chart once by id (`fetchChart`) and re-fetches `/data` on any toolbar change; the date range is sent to the API (`from`/`to`) rather than clamped client-side, so the headline and the drawing can never disagree. `split` is always sent **explicitly** — the API reads an omitted `split` as "use the chart's default" and `split=` (empty) as "no split axis", so turning the split control off must send the empty string, never drop the key. A rule edit is the one mutation that does **not** flow through that toolbar watcher: `currentArgs` is built from grain / split / currency / from / to, and a rule change moves none of them — so `onRuleSaved` replaces `chart.value` and calls `loadData()` **explicitly**, and deliberately does **not** call `initControlsFromChart`, which would reset `from`/`to` and grain and silently discard the range being looked at. It stops the args watcher around the mutation so re-deriving `splitValue` cannot race that reload. Both halves are pinned by tests that were observed failing under the obvious wrong version. Legend isolation/exclusion is a client-side display filter only — the headline always reads `data.total` untouched. While a refetch is in flight the previous render stays on screen, dimmed (`data-busy`), rather than flashing: `SpendingChart` never keys its `<Bar>` on `data`. Its `\d+` constraint is what keeps `/charts/anything-else` from resolving here; it no longer competes with a sibling, the `/charts/legacy` and `/charts/:seriesId` routes having been deleted with the series stack on 2026-08-31 (`router/__tests__/spending-routes.spec.ts` pins both as unresolvable). See "Spending board and workspace" below for the container-query geometry that picks the toolbar's and drill panel's presentation. |
| `VocabularyView` | `/vocabulary` (`vocabulary`), `/vocabulary/:facetKey/:valueKey/merge` (`vocabulary-merge`) | The client for the facet CRUD, colour and suggestion-queue routes ([facets.md](facets.md) §8). The page shows to every role. The API lets any member of the household read, a member and above create facets and values, set a sender's colour and accept or dismiss suggestions, and only an admin or owner rename, alias, merge or delete a value ([admin.md §1.1.3](admin.md)). The page hides each control from the roles that cannot use it (`v-if`): a viewer sees the vocabulary read only, with a line saying who can change it; a member sees create, a sender's colour and accept or dismiss, but not rename, alias, merge, delete or a value's colour (the same admin-only `PATCH` as rename); the merge page tells a non-admin that only an admin or an owner can merge, loads nothing and offers no *Apply*. `e2e/role-controls.spec.ts` checks a viewer and a member on all three projects, with axe on chromium. A `role="tablist"` shell (local `tab` ref, no sub-routes, the pattern `AdminView.vue` already uses) over three `v-show`n panels — Facets (`FacetsPanel.vue`: rename/alias/merge/delete/colour, plus creating a facet or a value; the UI says **Name**, **Internal ID** and **Synonyms** for label, key and aliases, and the Create a facet card explains when the labeller picks up a change, [facets.md](facets.md) §8), Senders (`SendersPanel.vue`: a sender's split colour only — renaming/merging/deleting one stays in `/admin`'s taxonomy panel), Suggestions (`SuggestionsPanel.vue`: accept/dismiss the pending queue). Each panel loads **lazily on first activation**, not on mount: `watch(() => props.active, ..., { immediate: true })` with a `loaded` flag, the same shape `AdminMetadataPanel` uses — `{ immediate: true }` is the one deliberate deviation from that literal pattern, added because the Facets tab is active the instant `VocabularyView` mounts, which the literal (non-immediate) form would never fetch for. **Merge** (`ValueMergeView.vue`, the second route) is a full confirmation page rather than a modal — the GOV.UK destructive-action convention `router/index.ts` states on document-delete — whose Apply button is gated on a dry-run preview that is **target-specific**: selecting a new target in the `<select>` nulls the previous count synchronously, before the new `POST .../merge?dry_run` resolves, and a stale response for an already-superseded target is dropped rather than allowed to attach (`if (target.value !== next) return` inside the watcher) — without that guard a slow response for a target the owner has since changed away from could silently re-enable Apply against the wrong target. Of the rendered diff, only the moved-document count is server-sourced; the alias and colour-loss lines are computed from the vocabulary already loaded client-side (`facets.md` §8). The Facets tab's value row uses a **container query**, not a viewport one (`@container` on the card, `@md:flex-row` on the row) — the row sits inside a card inside the viewport-minus-sidebar content column, so a viewport breakpoint would answer for a width the row is never actually rendered at; see [frontend-view-principles.md §5.1](frontend-view-principles.md) for the canonical statement of why, and `e2e/vocabulary.spec.ts`'s three-viewport-project run for where this one is proved. |
| `ProjectsListView` | `/projects` (`projects`) | **Projects index**. The `PageHeader` carries a one-sentence lede (`[data-testid="page-lede"]`) saying what a project is for — a collection you put documents into yourself — since the bare title and a list of names explains nothing to a first-time visitor. Lists every project (`GET /api/projects`) as a card (`[data-testid="project-row-<slug>"]`) with its **document count** (`project-count-<slug>`) and a **name link** (`project-link-<slug>` → `/?project=<slug>`, the project-filtered dashboard); archived projects show an **Archived** badge. A **Show archived** toggle (`project-archived-toggle`) re-fetches with `?include_archived`. Members (`auth.canWrite`) get a **+ New project** form (`project-new-button` → `project-create-form` with name + optional description → `POST /api/projects`), and household admins (`auth.isHouseholdAdmin`) the per-row management controls, each refreshing the shared taxonomy cache after the mutation: **Edit** (inline rename + description → `PATCH`), **Archive/Unarchive** (`project-archive-<slug>` → `PATCH {archived}`), and a **two-step Delete** (`project-delete-<slug>` reveals `project-delete-confirm-<slug>` → `DELETE`; no blocking dialog). A viewer gets the read-only list. Reachable from the sidebar **Projects** link (`[data-testid="sidebar-projects-link"]`). See [api.md §1.16](api.md). |
| `MattersListView` | `/matters` (`matters`) | **Matters index**. As on `/projects`, the `PageHeader` lede states what a matter is for — an evergreen subject documents are filed into automatically — in one sentence. Lists every business matter (`GET /api/matters`) as a row (`[data-testid="matter-row-<slug>"]`) with its **document count** (`matter-count-<slug>`) and a **name link** (`matter-link-<slug>`). Mirrors `ProjectsListView`. The route is open to every role, a viewer included; the create button (`matter-new-button`) shows for members (`canWrite`), and the rename/archive/delete affordances (`matter-archive-<slug>`, `matter-delete-confirm-<slug>`) for household admins (`isHouseholdAdmin`), as the route policy gates the endpoints ([admin.md §1.2.1](admin.md)). A **Show archived** toggle (`[data-testid="matter-archived-toggle"]`) sits in the `PageHeader` **`#controls`** slot beside the create button, rather than in a band of its own below the header. Empty state: `matters-empty`. |
| `SavedViewsView` | `/saved-views` (`saved-views`) | **Manage saved views**: lists the caller's saved views (`GET /api/saved-views`, via the `savedViews` store) as rows (`[data-testid="saved-view-row"]`) with **Apply** (navigate home with the saved query), inline **rename** (`rename-view-<id>`), **pin/unpin** toggle (`toggle-pin-<id>`, `PATCH {pinned}` — pinned views become sidebar dashboards), two-step **delete** (`delete-view-<id>`), and **up/down reorder** (`view-up-<id>`/`view-down-<id>`, sends the full reordered id list to `POST /api/saved-views/reorder`). Empty state (`saved-views-empty`). Reached from the homepage **Saved views** button (`[data-testid="manage-saved-views-link"]` → `/saved-views`, in the dashboard controls row beside the Save-view / Fields menus) — there is no longer a sidebar link. Views are created from the homepage **Save view** popover (`SaveViewMenu.vue`, `[data-testid="save-view-menu"]` beside the card-fields menu) which serialises the current `buildDocumentQuery(applied)` state; pinned views render as **first-class sidebar links** (one `sidebar-dashboard-<id>` RouterLink each → `/` with the saved query) directly under the **Documents** entry — no "Saved views" heading, no separate subsection. See [api.md §1.20](api.md). |
| `JobsView` | `/jobs` (`jobs`) | Background-jobs dashboard: a **single ordered table** — active (queued/running) rows sort to the top and carry a spinner, finished rows follow in the server's order — one row per document (the server collapses a document's jobs to its latest — [api.md §1.8](api.md)). A household's finished export and erasure stay in the default list, though they have no document; the periodic tasks' successes do not. **Document-less system rows** (e.g. the email poll) render a grey **`System` chip** + humanised task name in the Document cell (`[data-testid="jobs-system-label"]`) instead of empty em-dashes. A **filter bar** (`[data-testid="jobs-filter-bar"]`) rides in the `PageHeader` **`#controls`** slot, sharing one toolbar row with **Show system tasks** and **Columns** rather than opening a band of its own. It offers a **task-type** `<select>` (`[data-testid="jobs-task-filter"]`, options from `GET /api/jobs/task-names`) and a **document typeahead** (`#jobs-document-filter` / `[data-testid="jobs-document-filter"]`, searches `GET /api/documents?q=`, guidance in its placeholder). Both are raw `.form-select` / `.form-input` + `.filter-label` rather than `AppSelect`/`AppInput`: those carry the stacked-form label, which would clash with the header's own controls now that they share a row ([frontend-view-principles.md §5.1](frontend-view-principles.md)). Choosing a document switches the server to **history mode** (every job for it, newest first — the heading becomes **History**) and shows a removable chip (`[data-testid="jobs-document-chip"]`). Both filters live in the **URL query** (`?task=&document_id=`), so `/jobs?document_id=<id>` deep-links a document's history (the detail page's **View job history** link). A **Columns** menu toggles per-column visibility (persisted to `localStorage`). **Live updates:** the view watches `jobsStore.lastEvent` and refetches on *every* document event (catching intra-pipeline stage changes that leave `activeCount` unchanged); while **Show system tasks** is on it also polls every 10 s, since system tasks emit no SSE event. |
| `HeldEmailsView` | `/held-emails` (`held-emails`) | The **hold-for-review queue**: emails the ingest pipeline held instead of filing (semantics in [ingestion.md](ingestion.md), "Held for review"; endpoints in [api.md §1.21](api.md)). A status filter (`[data-testid="held-emails-status-filter"]`: Held *(default)* / Ingested / Dismissed / All) over rows (`held-email-row`) showing sender/subject/date, a **verdict chip** (`held-email-verdict`) + reason line, and a lazy-expanded **structured per-item decision trace** (loaded via GET detail; parallel markup to `DocumentHistoryTimeline`'s "Email triage" breakdown — one line per item: `filename ?? '<body>'` → stage → verdict (reason), plus From/Subject chips). Row actions, a member's and up (`canWrite`; a viewer gets none): **Ingest anyway** (queues the override task; the row shows a queued state while the `heldEmails` store polls it to resolution) and **Dismiss** (DB-only, immediate). Resolved rows show the outcome, links to any created documents, and `last_error`. Fed by `src/api/heldEmails.ts` + `stores/heldEmails.ts`. Reached from the dashboard's held-emails affordance (below) or directly. |
| `AdminView` | `/admin` (`admin`, `meta.operatorOnly`) | **The operator's alone**: the `authGuard` sends anyone else to `/`, and the sidebar link shows only when `auth.isOperator`. An operator in no household still reaches it. A `role="tablist"` page (`overflow-x-auto`, as Settings) with seven tabs (`[data-testid="admin-tab-<id>-btn"]` / panels `admin-tab-<id>`), each backed by an `/api/admin/*` or settings endpoint ([api.md §1.18](api.md)): **Users** (every account, with an *Admin*/*User* badge for the operator flag and an active badge, per-row promote/demote, activate/deactivate and a two-step delete, and a create-user form; the current user's self-actions are hidden, and the last-operator `409` surfaces inline. The form's **Household** select (`new-user-household`) offers *This household* (the one the operator works in; it sends no household), every other household by name from `GET /api/admin/storage` (`household_id`; an erased household is left out) and *A new household…*, which asks for its name (`new_household_name`; the user owns it). An operator in no household is not offered *This household*, which the server would refuse with `422`. For an existing household a **Role** select defaults to the server's choice (owner for an administrator, else member). The success line says where the user went and as what, [api.md §1.18](api.md)), **AI spend** (`AdminAiSpendPanel`: every household's spend this month against its cap, `GET /api/admin/ai-usage`, and a per-row cap edit or *Use the default*, `PATCH /api/admin/households/{id}/ai-cap`, [api.md §1.26.6](api.md)), **Storage** (`AdminStoragePanel`: every household's space and documents against its limits, `GET /api/admin/storage`, and a per-row *Change limits* (space in GB, sent in bytes; documents as a count; a limit left on its default stays on it) or *Use the defaults*, `PATCH /api/admin/households/{id}/storage-quota`; an erased household reads *Deleted household* with no edit; lowering a limit below the use removes nothing, [api.md §1.26.9](api.md)), **LLM backend** (`AdminLlmBackendPanel`, moved from Settings: how each LLM surface reaches Claude, metered API or subscription, read from the operator's `GET /api/admin/llm-backends` (the instance's view with the subscription's credential status; the household's read leaves that out for everyone but the operator) and changed with `PUT`/`DELETE /api/settings/llm-backends/{surface}`, which answer with the same view, [api.md §1.10.8](api.md), [llm-backends.md](llm-backends.md); the credential line is left out when the answer has none; a rejected change re-reads the stored state, then shows the server's `detail` verbatim in `llm-backend-error`, since it names the command to run on the host), **Architecture** (`architecture.md`/`ingestion.md` rendered through the shared `marked` + DOMPurify pipeline), **Coverage** (backend/frontend % vs gate, or an "unavailable" banner) and **System** (version + git sha, deployment topology, redacted config table, DB stats). AI spend and LLM backend take `:active` and load on first opening. Every household's storage use and quota (`/api/admin/storage`, [api.md §1.26.9](api.md)) has no tab; the operator reads and sets it through the API. The household's taxonomy, Admin's former **Metadata** tab, is the household page's **Taxonomy** tab. See [admin.md §1.2.3](admin.md). | 
| `HouseholdSettingsView` | `/household` (`household`) | **The household this session works in** (mockup `261203-household-settings`, decided 1A: a sidebar item beside Settings). Head: the name (`household-name`), "You are its owner." or "You are a member here." (an admin, a viewer; `household-your-role`) and, for an admin and above, **Rename** (`household-rename` → `RenameHouseholdDialog`, `PATCH /api/household`; the new name also lands in the auth store, so the user menu shows it at once). A `role="tablist"` (`overflow-x-auto`) whose tabs (`household-tab-<id>-btn` / panels `household-tab-<id>`) each show only to the roles that may use them: **Members** (member and above; `MembersPanel`: name, role, joined, Remove; the role is a select only where your role may change it, [api.md §1.26.2](api.md), and nobody changes their own row; with **Leave**, `LeaveHouseholdCard`, disabled for the only owner), **Invites** (admin and above; `InvitesPanel`: email + role → `POST /api/household/invites`, the link shown once, made whole against this page's origin when the server sends a path (with a note that it then works only where this page's address does), copy to clipboard; an answer with neither link nor token is an error; a refusal shows the server's sentence, including the `429` once the household or the address has had its invites for the day; the waiting list with Withdraw), **Email-in** (member and above; `EmailInPanel`, mockup `261203-email-in`, decided A; every call in `api/householdEmail.ts`, [api.md §1.26](api.md)): the household's own address, read only with **Copy address** (`email-in-address`, `email-in-copy`), and the senders it accepts mail from (`email-in-sender-row-<address>`), with a link to Held emails, where mail from anyone else waits. Both the card and its empty state say that the confirmed addresses of the household's people who can add documents pass too, without being listed ([api.md §1.26.8](api.md)). When mail-in is on but no address can be shown (the stored token was made with another `LIBRARY_SECRET_KEY`; [deployment.md §1.7.6](deployment.md)), the card says *No address yet* (`email-in-no-address`) instead of an empty box, and the server logs which household it is. For an admin and above, **Get a new address** (`email-in-rotate`) asks first (`email-in-rotate-dialog`), since the old address stops 7 days later; with no address shown it gets one straight away, and afterwards the card says "The old address keeps working until …" (`email-in-grace`) while that is still ahead; and each sender has **Remove**, with an Email field and **Add sender** below (`email-in-add-form`) and a count up to 100. The server replaces the whole list on each save, so every add or remove sends the list as the server last answered it, one save at a time: the list's controls are disabled while it saves and a change that gets through anyway is dropped. A refused address shows on the field. While the server has mail-in off (`enabled: false`, or a `503` from Get a new address), the tab says "Mail-in is not set up on this server" (`email-in-off`) and offers nothing to press. A member sees the address and the list, with nothing to change. **AI usage** (member and above; `AiUsagePanel`: this month's spend against the cap, a meter, and spend by feature, `GET /api/household/ai-usage`), **Storage** (member and above; `StoragePanel`: the space the originals take, the trash included, and the documents held, each against its limit, *No limit* for `0`, and whether the limit is the instance's default, `GET /api/household/storage`, [api.md §1.26.9](api.md); read only), **Email triage** (member and above; `EmailTriagePanel`, moved from Settings unchanged: the read-only pipeline view, `GET /api/settings/email-triage`, and recently skipped items), **PDF passwords** (admin and above; `PdfPasswordsPanel`: how many passwords the household keeps for its encrypted PDFs, never what they are; a list of password fields, up to 50, saved as the whole list in that order, which replaces every saved one (the page says so when there are some); *Clear* asks first and sends `[]`; the fields empty after a save; a `503` says this server cannot store passwords, [api.md §1.26.7](api.md)), **Taxonomy** (admin and above; `AdminMetadataPanel`, Admin's former Metadata tab, see "Household → Taxonomy tab" below) and **Export and delete** (owner; `ExportPanel`: start an export, poll it (a `4xx` other than `404` stops the polling and shows why), download the zip; delete the household by typing its name, then a fresh page). A viewer, who may not list the members, sees the name and Leave only; the Email triage API would answer a viewer, but the view is about how mail is filed, which a viewer cannot act on, and the decided mockup gives a viewer the name and Leave; the same holds for Email-in's address. Every allowed tab is mounted, shown with `v-show`, and told when it shows (`active`), so each loads on first opening. `?tab=<id>` opens a tab the role may see; any other is ignored. The household's PDF passwords and its storage use against the quota have API routes ([api.md §1.26.7](api.md), [§1.26.9](api.md)) and no tab on this page. |
| `NewHouseholdView` | `/households/new` (`new-household`, `meta.bare`) | For a signed-in person in **no household**: the guard sends them here, and away from it once they have one. One `max-w-lg` card, as the choose page: *Create your household*, a Name field (`new-household-name`), *Create household* → `POST /api/households`, then a switch to it and a fresh dashboard (§1.3.1). A retry after a failed switch only switches. Also says an invite link is the other way in, and offers *Sign out*. |
| `InviteView` | `/invite` (`invite`, `meta.bare`) | An **invite link**, `/invite#token=…` ([api.md §1.26.3](api.md)). The token is in the fragment, which no server sees; signed out, the guard keeps it in this tab's `sessionStorage` and signs in with plain `redirect=/invite`, so the live token never reaches a query string, an access log or a `Referer` header (`utils/inviteToken.ts`); the page reads the link's own token first, else the kept one, and forgets the kept one after a join, a `404` or a `410` (on opening or on joining). Signing out forgets it too, so the next person to sign in in the same tab cannot join with it. Open to a person in no household. `POST /api/invites/preview` shows only the household's name, the role and the expiry: *Join <name>?*, signed in as whom, *Not now* (to the dashboard) and *Join <name>* (`invite-join`) → `POST /api/invites/accept`, then a switch and a fresh dashboard (joining does not switch on its own). A `410` (used, withdrawn or expired) says *This invite link no longer works*; a `404` or a link with no token says *This invite link is not right*; a `409` on joining (already a member) shows the server's `detail`. A join whose switch then failed only switches on a retry. |
| `OAuthConsentView` | `/oauth/consent` (`oauth-consent`, `meta.bare`) | The MCP OAuth consent page ([mcp.md §1.2](mcp.md), API in [api.md §1.9.4](api.md)). `/mcp/authorize` sends the browser here with `?request=<id>`; the route is **not** public, so a signed-out visitor goes to `/login?redirect=/oauth/consent?request=…` and comes back with the query intact (pinned by `router/__tests__/guard.spec.ts` against the real route table). Bypasses the shell like `LoginView`: one centred `max-w-lg` card (`#oauth-consent-card`). States, one at a time: loading; **ready** (`consent-request`) — the app name (the redirect host when `client_name` is null), the redirect host in monospace on a `bg-tile` panel (`consent-redirect-host`, the security-relevant fact), *Connect as* the signed-in user (`consent-account`) with *Not you?* (`consent-switch-account`: `auth.logout()` loads `/login` fresh with this URL as `redirect`, §1.3.1), the household the app will work in, what the app can do in it (`consent-access`), and **Deny** / **Approve** (`consent-deny`/`consent-approve`) in a two-column grid at every width. The household comes from the request's `households`: with one, it is named (`consent-household`) and Approve sends no body; with several, an `AppRadios` group *Connect it to* (`consent-household-choice`, nothing preselected) replaces it, listed as the user menu lists them: by name, each with the person's role as the radio's hint, read from `GET /api/households` (without it, by name and no roles), Approve with none picked shows *Choose the household to connect it to.* on the group without calling the API, and with one picked sends `{"household_id": n}`; with none, `consent-no-household` says why, the access list is hidden and only Deny shows. A `403` or `422` on approve (a household the user is not in, or none chosen) shows the API's `detail` in `consent-submit-error` and leaves the buttons enabled, since the request is still pending; **expired** (`consent-expired`, from `expired: true` or a `410` on approve) — only *Return to <app>* (`consent-expired-return`), which denies so the app gets an answer; **not-found** (`consent-not-found`, a `404`, or no `request` in the URL) — the API's `detail` sentence-cased, which already says to start again from the app; **load-error** (`consent-load-error`) with *Try again*. Approve and Deny call `api/oauth.ts` and then `window.location.assign(redirect_to)`; both buttons disable on the first click and stay disabled after a success (the request is consumed and the browser is leaving), and re-enable after an error (`consent-submit-error`). |
| `LoginView` | `/login` (`login`, `meta.public`) | **Bypasses the shell** — a centred `w-full max-w-md` `.card` on `bg-canvas`, with `AppLogo` above the "Sign in" heading; `AppInput` + `AppButton` + `AppErrorSummary`. The first field is *Email or username* (`#username`; the server takes a confirmed email as the username). A `401` says to enter a correct email or username and password; a `429` shows *Too many tries* with the server's own sentence, which names the wait; any other `4xx` with a `detail` shows it (a `403` for a signup not yet confirmed); anything else says the service did not answer. *Forgot your password?* (`login-forgot`) sits under the password field; *New here? Create an account* (`login-signup`) shows only while `GET /api/auth/signup/config` answers `200`. Under the form, *Try the demo* (`#try-demo`) shows only while `GET /api/auth/demo` answers `200` ("Demo accounts", §1.3.1). Signing in loads the `redirect` target fresh, kept only when it is a path on this origin (`safeRedirect`, §1.3.1). |
| *The account pages* | `/signup`, `/verify-email`, `/forgot-password`, `/reset-password`, `/terms`, `/privacy` (all `meta.public`) | Every call is in `api/account.ts` ([api.md §1.9](api.md)); every page is the sign-in card (`components/account/AccountCard.vue`) and words a refusal the same way (`components/account/refusal.ts`: a `429` is *Too many tries* plus the server's wait, another `4xx` the server's `detail`, a fault *The service did not answer*). A `422` from request validation carries a list (`[{loc, msg}]`); `api/client.ts` `readError` turns it into a sentence per item (*Email: field required.*) and keeps the list on `ApiError.body`, so no page shows raw JSON. A signed-in person is sent from `/signup` and `/forgot-password` to the dashboard; the other four open either way, so a mail's link works wherever it is opened. A mail's token is in the fragment (`#token=…`), which no server sees, and leaves the address bar once spent. **`SignupView`** (mockup `261203-account-pages`, decided 1A): while signup is off (`GET /api/auth/signup/config` is `404`) it says new accounts are not open. Signup is off in production (`LIBRARY_SIGNUP_ENABLED` defaults to false), so there `/signup` shows only that and the sign-in page has no signup link. Switching it on needs the terms and privacy pages, an SMTP provider for account mail, the ALTCHA secret, the enforced Content-Security-Policy and the flag set through the deployment config ([accounts.md §1.7](accounts.md)). Otherwise email, name, password (hint: 15 to 64 characters), *I agree to the terms and the privacy notice* (both open the app's own `/terms` and `/privacy` in a new tab, `LEGAL_PAGES`; the config's `terms_url` and `privacy_url` name the API routes; the box shows only when the operator has set up terms, `termsApply`: with the config's terms fields `null` there is no box and the form sends no terms fields, [accounts.md §1.8](accounts.md)), then the visible ALTCHA check, `<altcha-widget challengeurl="/api/auth/signup/challenge">` from the `altcha` package 2.x (the version that solves the server's v1 challenge; Vite treats `altcha-*` tags as custom elements; `hidelogo`, because the widget's logo is a link inside an `aria-hidden` wrapper, which axe reports as `aria-hidden-focus`), then *Create account* → `POST /api/auth/signup` with the terms version and the widget's proof. The widget fetches its challenge through the page (`customfetch`), so a `429` there says how long to wait (the server's sentence, or `Retry-After` in minutes) under the check instead of only *The check failed*. A proof is good for one try, so any refusal asks for the check again. A `422` goes on the field it is about: a validation list by its `loc`; a sentence by exact match against the route's four fixed sentences (`SIGNUP_REFUSALS` in `api/account.ts`; *The terms have changed* goes to the summary and fetches the new version); any other sentence is the password policy's reason, the route's only other `422`. `api/__tests__/account.spec.ts` reads `src/library/api/auth.py` and fails when its wording drifts from that table. `202` shows *Check your email*. *Signed up, but no mail came?* opens the resend form (`components/account/ResendLinkForm.vue`), since an unconfirmed signup cannot sign in. **`VerifyEmailView`** (decided 2B): posts the token alone on open; only a `403` (an account made by signing up) shows the password field, and a second `403` says it is not the signup password. A `429` offers *Try again* without the field. A broken link (`400`, or no token) shows the resend form. Signed in, it leads back to Library and asks `GET /api/auth/me` again: the answer does not say whose address the link confirmed, so only when the server says the signed-in person's own address is confirmed does it mark the store's `email_verified` and say *Your email address is confirmed*; otherwise *The address on this link is confirmed*. Signed out, it leads to sign in. **`ForgotPasswordView`**: the address, then *Check your email*, never saying whether the address has an account. **`ResetPasswordView`**: a new password with the token; on `204` every session is signed out, so it leads to sign in by a plain link, a fresh page: a router push would keep the store's user, signed in before the reset, and carry it past `/login` to pages that answer `401`; a `400` says the link does not work and leads to `/forgot-password`; a `422` stays on the field. **`LegalView`** (`kind` prop `terms` or `privacy`): `GET /api/legal/{kind}` (`{version, markdown}`), the operator's own text rendered as Markdown with raw HTML off (`components/account/legalHtml.ts`: a tag in the text shows as written, then DOMPurify), with *Try again* when it fails. A `404` means the operator has not published it yet, and the page says so with nothing to retry. |
| `ChooseHouseholdView` | `/households/choose` (`choose-household`, `meta.bare`) | For a person in several households whose session has not chosen one (every household route answers `409` until it does, [api.md §1.9.5](api.md)). The guard sends them here with `?redirect=`. Bypasses the shell like `LoginView`: one `max-w-lg` card with `AppLogo`, *Choose a household*, and the user menu's `HouseholdList` rows (`roomy`) plus *Create household* (not for a demo account). Choosing switches and loads the `redirect` target fresh (§1.3.1). |

### Search modal (`src/components/SearchModal.vue`)

A native `<dialog>` (`showModal()`) mounted once in `DefaultLayout`. Three
entry points, all funnelling into the same instance: the header search button,
the sidebar **Search** nav item (both emit `open-search` →
`searchModal.open()`), and pressing **`/`** anywhere outside a form field.
It exposes `open()` via
`defineExpose`, pre-fills its fields (`AppInput` query, `AppSelect`
kind/sender/tag/**matter**/language fed lazily from the cached taxonomy endpoints,
`AppDateInput` from/to) from the current route query, and on submit pushes the
query to the documents route. Tag and matter are single-select in the modal even
though both are multi-value in the URL: opening pre-fills the select only when
exactly one value is active, and submitting **preserves the original multi-value
set** unless the user picks a specific one (which replaces it) — so a
multi-matter filter set on the dashboard survives editing an unrelated field in
the modal. Native dialog semantics give focus containment,
ESC-to-close and `::backdrop`; focus is handed back to the opener on close.
Layout lives in `.app-search-modal` (`utility-patterns.css`): a centered
`max-w-2xl` card on desktop, full-screen below 640px. It reasserts
`margin: auto` because Tailwind Preflight zeroes the margin that the browser
otherwise uses to centre a modal `<dialog>`.

The inline filter bar (below) has the same filters at every screen size,
behind its Options button.
The modal remains available at any size (e.g. via the `/` shortcut) and writes
the same URL query.

### Dashboard filter bar (`src/components/DocumentFilterBar.vue`)

The search field, an **Options** button and the filters behind it, rendered by
`DocumentListView` at the top of the dashboard.

- **The filters start closed**, on every load and every device, so opening the
  app shows the documents. That holds with filters on too: their chips stay in
  sight below the search, so a short list always says why it is short.
- **Focusing the search opens them**, and **Options**
  (`[data-testid="filter-options"]`, `aria-expanded`) opens or closes them.
  Nothing else closes them: a panel that shut on an outside click would move
  the list under the pointer.
- **The panel** (`#filter-panel`) is one card holding the pills, the matters row
  and the facet selects described below. It uses `v-show`, so a closed panel
  keeps its state. Sort, Layout, Saved views and Fields are not part of it.

The URL remains the single source of truth; all reading/writing of query
parameters goes through `src/utils/documentQuery.ts` (`parseDocumentQuery` /
`buildDocumentQuery` / `hasActiveFilters`), so the modal and the bar stay
in sync automatically.

- **Search input:** debounced 300 ms — typing pushes `?q=` via
  `router.replace`; pressing Enter applies immediately via `router.push`.
- **Filter pills:** Kind, Sender, **Recipient** (single-select —
  `?recipient_id=<id>`, `[data-testid="pill-recipient"]`, options from the
  shared taxonomy cache — `src/composables/taxonomyOptions.ts`, whose
  `useTaxonomyOptions` / `refreshTaxonomyOptions` back every pill's option list —
  via `GET /api/recipients`), Date range, Tag (multi-select —
  `?tag=a&tag=b`), **Project** (multi-select via `AppCheckboxes`, mirroring the
  Tag pill — `?project=a&project=b`, which **OR**-compose, unlike Tag's AND;
  options from the shared taxonomy cache), **Matter** (multi-select via
  `AppCheckboxes` — `[data-testid="pill-matter"]`; the same axis as the
  quick-filter row below, in the standard pill form), and a **More** pill
  covering Language + Status.
- **Business-matter quick filters:** a pill row directly below the main pills
  (`[data-testid="matter-filters"]`), one pill per **matter** that has documents
  (`[data-testid="matter-filter-<slug>"]`), ordered **most-numerous first** (by
  `document_count` from the shared taxonomy cache / `GET /api/matters`, ties
  broken by name); zero-count matters are omitted. The row is a **single line
  that scrolls sideways** rather than wrapping (`overflow-x-auto whitespace-nowrap`,
  pills `shrink-0`). Unlike the single-select Kind pill, matters **multi-select**
  (OR-compose): clicking toggles a matter in/out of `?matter=a&matter=b`, so a
  second pill keeps the first active; clicking an **active** pill (violet,
  `aria-pressed="true"`) removes just that one. Resets to page 1 like any other
  filter change. (A document-type quick-filter row was removed 2026-07-20 to
  declutter the bar — kind filtering remains via the **Kind** dropdown pill.)
- **Active-filter chips:** each applied filter, facets and the review state included, renders as a
  removable chip below the panel, whether it is open or closed; a **Clear all**
  button removes every active filter at once.
- **Mobile:** inside the panel the pill row **wraps** onto multiple rows; the
  search, Options and the chips stay visible at every width.
  On `DocumentListView`, the result count sits on its own row above the
  sort/tiles/save-view controls, which also wrap, so nothing is clipped on a
  narrow screen.
- **`FilterPill` primitive** (`src/components/app/FilterPill.vue`, exported
  from `@/components/app`): a rounded pill button + slotted dropdown panel,
  `v-model:open`. It builds on **`AppPopover`** (§1.4) for the shared overlay
  behaviour — closes on Escape (focus returns to the pill) or outside mousedown,
  viewport-aware alignment — and adds the pill's active/value-label styling.
- **`status` filter** and **multi-tag** (`tags: string[]`) are new additions
  to `AppliedFilters`; the `DOCUMENT_STATUSES` options array lives in
  `src/api/documents.ts`.

### Facet filter bar (`src/components/facets/FacetFilterBar.vue`)

One `<select>` per facet, rendered by `DocumentFilterBar` directly below its
business-matter quick-filter row and above its active-filter chips,
following the same mosaic field-row pattern as everywhere else in this bar
(`.filter-label` + `.form-select`, `items-end gap-3` —
`docs/frontend-view-principles.md` §5). The controlled vocabulary itself
(what a facet is, the shipped values, the closed-set rule) is
`docs/facets.md`; this only documents the component.

- **Facets with no values render nothing.** The shipped `vehicle`, `property`
  and `person` facets ship empty (`docs/facets.md` §2), and `FacetFilterBar`
  filters them out (`usable`, `facet.values.length > 0`) rather than showing an
  empty, unusable select — an empty select is worse than an absent one.
- **AND-composition.** Each facet is its own `<select data-facet-select>`
  (`[data-testid="facet-select-<key>"]`); picking a value for one facet and a
  value for another narrows by both, matching the API's `?facet=key:value`
  AND semantics (`docs/api.md` §1.23.4). A facet's own select is single-value,
  so there is no way to pick two values of the same facet from this bar.
- **URL- and saved-view-driven, like every other filter.** `DocumentFilterBar`
  fetches the vocabulary once (`GET /api/facets`, best-effort — the bar just
  renders no selects if that call fails) and carries the *selection* in
  `applied.facets` / `?facet=key:value` (repeatable, one pair per facet) via
  `src/utils/documentQuery.ts`, exactly the mechanism tags/projects/matters
  use — so it survives refresh, back/forward, and "Save view" without any
  facet-specific persistence code.
- **Its own "Clear facets" button** (`[data-testid="facet-clear"]`, shown only
  when a facet is selected) clears every facet selection at once. To clear one,
  remove its chip (`[data-testid="chip-facet-<key>"]`, "Category: Energy") in the
  bar's chips row, or choose "Any" in its select. A facet the vocabulary no
  longer has shows its keys in the chip, since it still narrows the list.

### Dashboard sort control (`DocumentListView.vue`)

A mosaic sort control sits in the results-count row: a field `<select>`
(`[data-testid="sort-field-select"]` — Date on document / Date added to library) plus an outline
asc/desc toggle (`[data-testid="sort-dir-toggle"]`). It round-trips through the
URL like the filters — `sort`/`dir` are added to `AppliedFilters`,
`parseDocumentQuery`/`buildDocumentQuery` (omitted at their defaults:
`added_date`/`desc`), and unknown values fall back to the defaults. The choice is
also **remembered** per machine in `localStorage['library:doc-sort-v1']`:
`setSort` writes the preference, and `parseDocumentQuery` takes it as the
fallback whenever the URL carries no `sort`/`dir`, so a bare `/` reproduces the
last selection. Because the frontend default (`added_date`) differs from the
API's own default (`document_date`), `buildFilters` **always sends `sort` +
`direction` explicitly** to the list endpoint. Sort is deliberately **excluded
from `hasActiveFilters`** (it is not a filter). While a search query is active
the control is disabled, because the backend orders by relevance rank when `q`
is present. The **Fields** button (§ dashboard fields picker) sits in this same
right-aligned controls row, alongside the Layout and tiles-per-row selects and a
**Saved views** link (`[data-testid="manage-saved-views-link"]` → `/saved-views`).
The row wraps on narrow screens, so the Fields and Save view popovers use
`AppPopover`'s `align="auto"`: a button in the left half of the screen opens its
panel rightward, one in the right half leftward. Below `sm` both are a bottom
sheet (`max-sm:inset-x-2`).

### Dashboard "Needs review" affordance (`DocumentListView.vue`)

Above the results, an **attention row** (`[data-testid="attention-row"]`) appears
when something waits on the owner, for a member and up only (a viewer can act
on none of it, "Roles" in §1.3.1): a `bg-attention-tint` band led by "To do" in
`text-attention` (brand.md §6.2). Its first item is the **"Needs review"**
button (`[data-testid="needs-review-filter"]`), which toggles the
`review=needs_review` URL filter. It reads as a sentence with the **count** ("*N*
documents need review.") then a `text-brand` action ("Show them", or "Showing
these · Clear" while the filter is on). The count is a cheap total-only probe
(`listDocuments({ review_status: 'needs_review', limit: 1 })`, refreshed on each
list load) independent of the current filter. When the count is zero and the
filter is off the button is **hidden**. Beside it, a `text-brand` **"Review them
one by one"** button (`[data-testid="start-review-queue"]`, shown when the
count > 0) enters the step-through review queue (below).

On each flagged tile, a short **plain-language reason** (`[data-testid="review-reason"]`)
sits next to the "Needs review" badge — e.g. *"Unlikely date"* — sourced from the
new `review_findings` on the list row and humanised by `summarizeReviewReasons`
(`utils/validationReason.ts`, the single source of finding wording shared with
the detail why-panel and the queue).

### Dashboard held-emails affordance (`DocumentListView.vue`)

Beside the "Needs review" button in the same attention row, an **"N emails
held. Review them"** link (the action in `text-brand`) (`[data-testid="held-emails-button"]`, → `/held-emails`)
appears whenever the `heldEmails` store's count probe is non-zero (refreshed on
each list load, like the needs-review count). Hidden at zero — the hold queue
is invisible until there is something to review. Held emails are deliberately
**not** part of the needs-review count: *held* means "no document was filed
yet", not "a filed document needs checking" (see [ingestion.md](ingestion.md),
"Held for review").

### Step-through review queue (`stores/reviewQueue.ts` + queue mode on `DocumentDetailView`)

The **"Review these one by one"** button loads every `needs_review` id into the
`reviewQueue` Pinia store (ordered ids + a cursor) and opens the first document
with `?queue=1`. In **queue mode** `DocumentDetailView` shows a queue bar on `attention-tint`
(`[data-testid="review-queue-bar"]`), led by "To do", with the position ("Reviewing *X* of *N*")
and controls: **← Prev**, **Verify & next** (accepts as-is via the verify
endpoint), **Next →**, and **Exit**. Editing is the page's normal per-field
autosave — which now revalidates server-side (api.md §1.5) — so fixing a field
drops the document off `needs_review`; **Next** then removes the resolved
document from the queue and advances, while an unfixed document is kept for a
later pass. When the queue empties the view returns to the dashboard. No new
route or editor: queue mode is a query flag reusing the whole existing detail
page. Covered by `stores/__tests__/reviewQueue.spec.ts`, queue-mode cases in
`DocumentDetailView.spec.ts`, and `e2e/review-queue.spec.ts`.

### DocumentDetailView component structure

The view keeps the top row, the hero, the two-column grid, the preview column +
markdown reader and the history timeline. Two components do the editing:
**`DocumentMetadataEditor.vue`** and **`NoteEditorPanel.vue`** (the in-place
note editor + version history). Two draw without editing:
**`DocumentStampLine.vue`** (when the document was added and last edited) and
**`DocumentActionsCard.vue`** (the Actions card; the view keeps the extraction
poll and the verify call, and the card only emits `rerun` and `verify`).

`DocumentMetadataEditor` renders **three surfaces from one component**, chosen
by its `variant` prop:

- **`panel`** (the default, and the default matters — the view mounts it without
  naming a variant) is the document's single **metadata card**, titled
  **Metadata**: every field group as a titled, **collapsible** section, then the
  facet editor, then a read-only **System** provenance block. One card, one drag
  handle, one place a field lives.
- **`hero`** is the hero's property list, drawn by the *same* component so the
  intricate per-field bodies — the list menus with their *Add …* row, the
  typed date with its calendar, the one-field amount, the per-field
  validation ⚠ badges and Resolve ticks — exist once rather than twice.
- **`summary`** is the hero's lead: the summary alone, under the title, in
  `type-lead` and `ink-secondary`, edited in place like every other value. Its
  label is `sr-only` unless a finding flags the summary, when the label shows
  to carry the ⚠ badge. It draws no controlled list, so it loads none of the
  option lists (`listKinds` and the rest), and it has its own root id
  (`document-hero-summary`) so the page never holds two `document-hero-fields`.

Between 2026-07-09 and 2026-09-06 the metadata card was **four independent
tiles** (Content / Sender, recipient & dates / Financial / System) plus a
separate Facets card. That split was made on aesthetic grounds and its own
journal entry left the aesthetic result unverified; the verdict, two months
later, was that the page had become undisciplined. `Financial` held exactly one
field (`amount`) and spent a whole card, an accent colour and a drag handle on
it. The tiles are one card again, and the groups survive as titled sections
inside it.

**Subsections, spacing and folding.** The panel's sections are
`classification` (language, tags, projects, matters, plus kind when the hero
gives it up), `parties` (sender, recipient), `dates`
(document/due/expiry), `facets` and `system` — the ids in
`METADATA_SECTION_KEYS`. Every one is wrapped in the single `SECTION_WRAPPER`
class string (a top rule plus equal padding, dropped on the first section via
`first:`), so the panel has **one** vertical rhythm rather than each group
setting its own margins. Before 2026-09-06 they were bare `min-w-0` divs with no
gap and no rule, so a heading butted straight onto the previous group's last
field and the structure was invisible.

Each heading is a `button` (`[data-testid="section-toggle-<key>"]`, with
`aria-expanded` and `aria-controls`) that folds its section; the body is removed
with `v-if`, not `v-show` — `isVisible()` against a `v-show` ancestor is
unreliable in jsdom and reported a folded row as visible while `aria-expanded`
had already flipped. Collapsed keys persist per-machine in
`library:doc-layout-collapsed-sections-v1` as a **key list**, so "expanded" is
the default for a new and a returning user alike and adding a section needs no
migration; `reconcileCollapsedSections` drops keys that are no longer sections
(`content`, renamed to `classification`, is the first such case). **Reset
layout** expands everything.

Two group notes. `Sender, recipient & dates` was **one** group until
2026-09-06, which put two unrelated kinds of fact under one heading and buried
the dates; it is now `parties` + `dates`. And a group whose fields are *all*
hero-owned is **dropped**, not rendered as a heading over nothing — with the
shipped hero defaults that is exactly what happens to `parties`, since sender
and recipient both sit in the hero.

**The de-duplication rule.** A field renders in exactly ONE surface. The hero
owns `summary`, `title` (as the page's `<h1>`) and whatever the hero field
picker currently makes **visible**; the panel is handed those keys as
`excludeFields` and renders everything else. Before this, 8 of the 10 picker
keys ALSO rendered in a metadata card, because the hero's field list and the
editor's field groups were two unrelated literals with nothing relating them.

Two properties of that rule are load-bearing, and both fail silently if changed:

1. **The split is computed from the picker's `visible` flag, never from "does
   this field have a value".** An is-it-populated predicate would be reactive on
   the *document*, so a field would jump from panel to hero the instant a save
   populated it — unmounting the input the user was typing in, taking focus with
   it and possibly a keystroke whose `change` had not yet fired.
2. **For someone who may write, the hero renders every visible field, empty
   ones included, as a "Not set" button.** For a viewer the hero omits an empty
   field (it is a summary, not a form), and the panel omits whatever the hero
   owns — so a visible-but-empty field the hero also dropped would be editable
   **nowhere**. `amount` on a non-financial document is the everyday case.
   Edit mode used to reveal it, and the four-tile layout before that revealed
   an empty Financial tile; `DocumentDetailView.spec.ts`'s "keeps an empty
   hero-owned field reachable" pins the current form.

`title` and `summary` are deliberately **not** picker keys:
`reconcileHeroFields` appends a newly-added key **last** for every existing user
(so a picker `title` would land after `expiry_date`, however high it sat in the
defaults). `DocumentMetadataEditor` has **no title row at all**: the `<h1>` is
the title and its one editor (`InlineTitle`), so `#edit-title` exists exactly
once on the page — the strict-mode Playwright locator in `library.spec.ts`,
`projects.spec.ts` and `document-title.spec.ts` depends on it.

Field values render at one size. `amount` briefly rendered at `text-2xl
font-semibold`, which was right while **Financial** was a card of its own
showing a single large number and wrong once `amount` moved into the hero's stat
grid beside Kind and Sender — and with the Financial group gone that branch could
only ever fire in the hero.

`created_at` and `updated_at` are **not** picker keys and have no row anywhere
(D4 of the 2026-12-11 redesign): they render once each, in the hero's stamp
line. Until then they were read-only hero rows, as heavy as the amount. A saved
layout that still names them needs no migration: `reconcileHeroFields` drops
any key absent from `DEFAULT_HERO_FIELDS` (pinned in
`useDocumentLayout.spec.ts`). The System block does not repeat them.

#### The hero, the top row and the Actions card

Built from options E and B of the decided mockup
(`brand/design-system/mockups/261211-document-detail/`), out of the system's
roles and type.

- **The top row** (`doc-toprow`): the **Documents** back link, the scope label
  ("2 of 3") and the Previous/Next icon buttons (`doc-neighbors`), and
  **Arrange** (`arrange-toggle`, an outline button that turns `brand-tint`
  while arranging), on one line. It wraps rather than overflows when a long
  scope label meets a phone. In review-queue mode the queue bar owns
  navigation, so the row holds the back link and Arrange only.
- **The hero** is one card in two columns: `hero-main` on the left (the
  `<h1>` in `type-title-1`, the summary instance, **Ask about this document**,
  the stamp line) and the `hero` property list on the right, 300px wide with a
  `line` rule on its left. Each row is a 120px label (`type-label`,
  `ink-secondary`) beside its value (`type-body`, `ink`), at least 32px tall,
  with no hairlines; an open editor stays in its row's value column, the size
  of the text, and a menu or the calendar floats over the page instead of
  widening the row. Below a **40rem container** (`@min-[40rem]:` on a wrapper inside the
  card, not a viewport query) the list drops under the left column and loses
  its rule. With every field hidden the left column takes the whole card.
- **The stamp line** (`document-stamp`, `DocumentStampLine.vue`) reads "Added
  11 Dec 2026, 21:25 · Edited 11 Dec, 21:26" in `type-small` and
  `ink-secondary`, in the browser's time zone, each moment a `<time
  datetime>`. Dates are the system's short form: three-letter months
  ("Sept" clamped to "Sep"), the year said once on Added and again on Edited
  only when it differs. Edited is left out when it reads the same as Added.
- **The Actions card** (`DocumentActionsCard.vue`, a container): the downloads
  (**Download original**, **Download searchable PDF** when there is one) as
  outline buttons with the download icon, and **View job history** as a link.
  Resolving a review finding is not here: it is on the review strip and beside
  the flagged field (below). Then, under a
  `line` rule and for a writer only (a viewer gets the read-only note instead),
  two rows: **Re-run extraction** (`AppButton variant="caution"`, refresh
  icon) and **Delete document** (`variant="danger"`, bin icon, → the
  confirmation page; absent for a trashed document). Each button names its
  caption with `aria-describedby`: "Reads the document again and fills in its
  details." and "Moves it to Recently deleted. It can be restored from there."
  (`type-caption`, `ink-secondary`). The caption sits beside the button from a
  24rem card width (`@sm:`) and under it below that. While extraction runs the
  button is `busy`: it keeps its colour, says "Extraction running…" and carries
  `aria-busy="true"`, with no `disabled` (design system: Button, Working); a
  press then does nothing.
- **Icons** are drawn inline: a 24px grid, 2px round strokes in
  `currentColor`, 16px, `aria-hidden` (the `ICON` attribute object in the view
  and the card).

Every field **autosaves independently** on commit — native `change` on blur
for the summary, Sender and the amount (its currency suffix too), a choice in
a menu, Enter, a day picked on the calendar, or focus leaving the row. There
is **no global Save/Cancel**. Because every save
**replaces** the parent-owned `doc` wholesale, both
editors are wired **`v-model:doc`** so the parent's other regions re-render (a
one-way prop would freeze them on the pre-save snapshot). `NoteEditorPanel`
additionally emits **`reload-markdown`** because the note body lives in the
parent's reader (`markdownData`), not on `doc`. Shared `marked`+DOMPurify/format
helpers live in `src/utils/documentFormat.ts`. A field's draft is hydrated
when that field **opens** — never on a `watch(doc)`, so a background refresh
mid-edit cannot clobber an in-progress draft.

The panel's rows, the hero's two columns and the Actions card's rows are
**container** queries (`@md:`, `@min-[40rem]:`, `@sm:`), not viewport ones:
each sits in a column that is viewport-minus-sidebar, so a viewport query
breaks at the wrong width ([frontend-view-principles.md](frontend-view-principles.md) §5.1).

The detail page leads with the **review strip** (`[data-testid="validation-findings"]`,
an `attention-tint` region named "Why this needs review", shown while
`review_status` is `needs_review`; mockup `261213-review-in-place`). It lists
**every** finding in plain language, field-mapped ones included:

- **Each reason is a button** (`reason-go`): the field-label chip
  (`reason-field`, "Amount", mapped from the finding's storage field in
  `utils/validationReason.ts`), the title and the detail, and, from a 32.5rem
  strip, "Edit Amount" in `brand`. A click brings the field's row into view
  and highlights it (`.row-highlight`, an `attention-tint` fill with an
  `attention` outline, `data-highlighted`), with focus on its value, unfolding
  a folded panel section first (`DocumentMetadataEditor`'s exposed
  `showFromOutside`). It does not open the editor: the value stays on screen
  to be checked, and Enter opens it. The highlight goes when focus leaves the
  value or the field opens. A reason with no field brings the hero into view.
- **Resolve** (`resolve-reason`, `AppButton variant="confirm"`, named "Resolve
  Amount") says the value is right: `POST /findings/resolve` with the
  finding's rule and field. It counts only once the server takes it: a
  refusal leaves the reason open, reloads the document and says why. A
  finding the stored run lists but that no longer fires resolves too. **Resolve
  all** (`resolve-all`, `variant="confirm-outline"`) appears with two or more
  open reasons.
- **The flagged row** carries the same green Resolve button at the end of its
  value (`resolve-field-<field>`, named "Resolve Amount"), so the person
  finishes where they checked the value. Below 640px its word hides
  (`max-sm:hidden`) and the tick stands alone, keeping the value's width,
  and once resolved its ⚠ becomes a green tick (`resolved-badge`, `confirm`
  on `confirm-tint`).
- **Only Resolve resolves.** Saving an edit to a flagged field never
  resolves its finding or verifies the document: a finding still firing stays
  open with its Resolve, and one the edit cleared leaves the document as the
  server's revalidation sets it (`unreviewed` once none fire).
- A reason that leaves the open findings **stays** on the strip
  (`reason-done`): struck through, with a green tick, and "Resolved" after a
  Resolve; in plain `ink-secondary` text, "No longer flagged", when it stopped
  firing without one (an edit changed the value, or an earlier run stored a
  finding validation no longer finds). Only a Resolve turns a row's ⚠ green.
  The server drops a resolved finding from `validation.findings`, so the
  strip keeps its own list for the document on screen.
- When a Resolve takes the last reason the document is **verified** and the strip becomes
  the **Verified line** (`review-verified`, `confirm-tint`, "It has left the
  review queue.") with **Undo** (`review-undo`, `POST /findings/reopen`).

The queue's **Verify & next** still verifies in one press. An `unreviewed`
document has nothing flagged, so it shows no strip and no Resolve.

#### Editing in place, and Arrange

Nothing on the page needs a mode to edit (2026-12-11, after the tracker app's
TitleField and Linear's issue page). Only a member and up (`canWrite`) gets any
of it; a viewer gets plain text.

- **The title** is the `<h1>`'s own field: **`InlineTitle.vue`**, a
  `contenteditable="plaintext-only"` span with `role="textbox"`,
  `aria-label="Title"`, `id="edit-title"` and `data-testid="inline-title"`,
  inside `h1#document-title` so the heading still reads as the title. Enter
  saves and leaves the field (not while an input method is composing), a click
  or Tab away saves, Escape puts the stored title back, an emptied title is
  never saved, and spaces, line breaks and pasted text run together onto one
  line. It emits `save` only for a trimmed, changed title; the view sends the
  same one-field PATCH (`updateDocument`) and replaces `doc` with the answer,
  as `v-model:doc` does for every other field. A failed save keeps the typing
  and says why under the heading (`#edit-title-error`). An untitled document
  shows *Untitled document* until the field is focused. Keyed by document id,
  so a draft never survives into the next document.
- **Every other value** in `DocumentMetadataEditor` (hero and panel alike) is
  a `<button>` (`data-testid="edit-field-<field>"`, named "Change Sender,
  Example B.V." or "Change Due date, not set"). At rest it reads as plain text;
  hover gives a `tile` fill (`rounded-sm`, a negative inline margin matching
  its padding so the text does not shift). A click, or Enter on the focused
  button, opens **that field's** editor in place, focused, with its text
  selected. One field is open per component instance (`activeField`).
- **The editors keep the value's size, font and place** (`.inplace-field`: a
  `focus` ring on a `panel` fill; `.inplace-input`: a borderless control in the
  value's type, 16px on a phone). By kind of value:
  - **Kind, Recipient, Language**: `InlineCombobox.vue` in `pick` mode. The
    value stays put and a menu opens under it with a search box (`#edit-kind`
    and so on), the list with the current item ticked, and for Kind and
    Recipient an *Add "…" as a kind* row (`combo-add`) for text that matches
    nothing. Arrow keys move, Enter picks. A new kind is `POST /api/kinds`
    first; a near-duplicate keeps the menu open with the server's reason.
  - **Sender**: `InlineCombobox` in `suggest` mode. The value becomes the text
    field (`#edit-sender`) and known senders are suggested as you type.
    Nothing is highlighted until an arrow key moves into the list, so Enter
    saves what was typed.
  - **Dates**: `InlineDateField.vue` (`#edit-document-date` and so on). Typed
    text is read by `utils/inplaceParse.ts` `parseTypedDate`: day before
    month, Dutch or English month names, and a year left out means the
    nearest such date. A line under the field says "Saves as 5 December 2026";
    text it cannot read keeps the field open with what to write. A Monday-first
    calendar under the field follows the typing; a day clicked there saves.
  - **Amount**: one field, the number (`#edit-amount`, read by `parseAmount`:
    "187,17", "1.250,00" and "€ 99" all work) with the currency as a quiet
    suffix select (`#edit-currency`).
  - **Summary**: a textarea in the summary's own type that grows as it fills.
    Enter is a new line; Cmd/Ctrl+Enter or leaving it saves.
- **Chip fields** (tags, projects, matters) keep their badges as links to the
  filtered dashboard and open from a small Edit button beside them ("Edit
  tags"); an empty one shows the *Not set* button. Their editor stays open
  across chip adds and removes.
- **Closing.** A one-line input closes on Enter, a menu on choosing, and any
  editor when focus leaves its row (`focusout` whose `relatedTarget` is outside
  the row) or a pointer goes down outside it. Focus moving within the row —
  a menu's search box, the amount's currency, a chip's × — keeps it open; a null `relatedTarget` (WebKit gives a
  clicked button no focus) is left to the pointer check. Leaving saves the
  draft first; a failed save keeps the editor open with its error ("Couldn't
  save the sender: …"). Escape puts the stored value back and closes it with no
  PATCH. Enter, Escape and a menu's choice return focus to the value.
- **Another document.** The view is reused by prev/next and the review queue
  (unkeyed `RouterView`), so each editor closes and forgets its errors when
  `doc.id` changes, and a save that lands after the document changed (or the
  view unmounted) is dropped rather than emitted — emitting it would put the
  old document back on the page. The title's save is guarded the same way.

**Arrange** is the page's one mode, and it only rearranges:
`[data-testid="arrange-toggle"]` in the top row, labelled **Arrange** / **Done**,
with `aria-pressed`. It flips the **`useMetadataEditMode`** singleton (its name
is historical: until 2026-12-11 this was the page-wide *Edit mode*, which also
opened every field's editor at once). Arranging shows, at the foot of the hero,
a **chooser** listing each known field with a show/hide checkbox
(`hero-field-toggle-{key}`) and a drag handle (`[data-testid="hero-field-{key}"]`),
with **Reset layout** (`[data-testid="reset-layout"]`) under it; and on each
card, a drag handle (`card-drag-handle-{id}`) over its wrapper
(`section-card-{id}`).
It opens no editor. The view resets it on unmount and on prev/next, and reads
it as the flag *and* `canWrite`, so a viewer never sees the controls even if
the flag is left on. The floating Action dock holds only **Ask** now.

#### Card layout and its migrations

Section cards use a **free-form, cross-column** layout: `useDocumentLayout`
persists `cardColumns: { left: string[], right: string[] }`
(`library:doc-layout-card-columns-v1`) rather than one flat order, and the
metadata (left) and preview (right) columns' two SortableJS instances share one
`group` (`'doc-cards'`), so a card can be dragged from either column into the
other. Both columns render from **one shared card template** — defined once via
VueUse's `createReusableTemplate` — so a card draws its body in **whichever
column currently holds it**. (Before this, the two columns had *disjoint*
`v-if cardId===…` chains, so dragging a card into the other column dropped it.)
Each column filters its persisted id list through `cardPresent(id)`: `notes`
only for note docs, `preview` only when it would render real content. The
metadata panel needs no rule — it carries System, which every document has, so
it can never be empty.

The default split is left: `notes` · `metadata` · `comments` · `actions` ·
`history`, right: `preview` · `markdown`. On drop, `onCardDragEnd` reverts
SortableJS's own DOM move (so Vue's re-render from `cardColumns` is the only
thing that ever places the node) and translates the rendered drop index back
into a full-list index before calling `moveCard`.

Three migrations run on **every** load, in this order, and all are idempotent:

1. `migrateCardOrderToColumns` splits a pre-column flat order
   (`library:doc-layout-card-order-v1`) into two columns along the
   preview/metadata boundary. The legacy key is then left untouched.
2. **`collapseMetadataCards`** rewrites the four `metadata-*` tiles and the
   `facets` card into the single `metadata` id, **in place**: the first retired
   id encountered (columns walked left then right) claims the slot and every
   later one is dropped. Without it `reconcileCardColumns` drops all five as
   unknown ids and appends the panel at the **end** of its default column —
   below History for anyone who had ever rearranged their layout, with a
   customised `facets` placement silently lost.
3. `reconcileCardColumns` drops any stored id absent from `DEFAULT_CARD_COLUMNS`
   (preserving the order of the survivors) and appends known-but-unplaced cards
   to the end of their default column.

**`metadata` is deliberately the same string the original pre-split Details card
used.** That is what lets an ancient layout from before 2026-07-09 pass through
untouched, and it is why the old expansion migration (`migrateMetadataCard`)
could be **deleted** rather than maintained alongside its own inverse — two
migrations that must never disagree are worse than one.

Note the contrast with `facets` becoming a card in #139, which needed **no**
migration: there, reconciliation's landing spot (the end of the left column) and
the intended position happened to coincide, so listing it last in the defaults
was the whole fix. For the collapse they do **not** coincide, which is exactly
when a real in-place migration is required. Covered by
`DocumentDetailView.spec.ts` and `useDocumentLayout.spec.ts`.


### Facet editor (`src/components/facets/FacetEditor.vue`)

The controlled-vocabulary label editor for one document (`docs/facets.md`;
`[data-testid="facet-editor"]`, `#document-facets-card`). Since 2026-09-06 it is
a **section of the document's metadata panel**, not a card of its own.
`DocumentDetailView` loads the vocabulary (`GET /api/facets`, best-effort — the
editor renders no facets if it fails) and the document's own labels
(`GET /api/documents/{id}/labels`) and passes both to `DocumentMetadataEditor`,
which mounts this component with `flat` set.

- **`flat` drops the card chrome and heading** so the editor reads as one more
  group in the panel rather than a box inside a box. It defaults to **false**,
  which is what keeps the second consumer working: the spending drill-through
  (`components/spending/DrillCellBody.vue`) mounts this component directly, with
  no panel around it, and still needs its own card.
- **Renders EVERY facet, including ones with no values yet**, as a disabled
  select (`[data-testid="facet-edit-<key>"]`, `disabled` when
  `facet.values.length === 0`) with a "No values yet" hint underneath. This is
  deliberately the **opposite** of the filter bar above, which omits an empty
  facet entirely: there an empty select would just be noise, but here the owner
  needs to **see** that a facet such as `vehicle` exists before they can ask for
  a value to be added to it.
- **Each facet autosaves on selection. There is no Save button.** Every other
  field in the metadata panel commits on change, and a section that needed a
  button press was the inconsistency the 2026-09-06 consolidation removed. The
  in-flight facet key is held in `saving`, so one slow write disables only its
  own select.
- **A cleared facet is sent as an explicit `null`, never omitted.**
  `PUT /api/documents/{id}/labels` applies exactly the keys it is given
  (`docs/api.md` §1.23), so an omitted key leaves the previous label in place
  and clearing would silently do nothing. Only the touched facet is sent.
- **A failed save keeps the draft and shows the server's own message**
  (`[data-testid="facet-error"]`, `role="alert"`). It previously replaced the
  response with a fixed "Could not save these labels", discarding the only part
  of a 422 that says what to change; it now matches the metadata fields beside
  it, which surface `detail`.
- **The `touched` guard survives autosave.** It exists because `labels` can
  arrive AFTER a selection: the view feeds this component from two independent
  fetches and nothing orders them, so on a cold backend the label map can land
  while the write is still in flight and reset the draft to the server's
  (usually empty) map. Autosave shortens the draft's life but does not close
  that window. The regression tests target it specifically — a deferred promise,
  and no flush before the late map arrives; written the easy way (settle the
  save first) they pass without exercising the race at all, which is how the bug
  shipped originally (#144).


### Dashboard fields picker (`DashboardFieldsMenu.vue` / `DashboardFieldsEditor.vue`)

A **Fields** button (`[data-testid="dashboard-fields-button"]`) on the dashboard
opens a popover to toggle and reorder the metadata fields every dashboard
layout shows. The stored `dashboard_fields` list is **order-significant**:
`DocumentFields.vue` renders the tile, row and list meta by iterating that
ordered list, and the table gives each field a column in the same order (the
ungated "Needs review" badge stays pinned first, outside the field set). The
reusable `DashboardFieldsEditor` provides a checkbox per field, drag reorder
(SortableJS via the `sortablejs` dependency), accessible Up/Down move buttons +
aria, and "Reset to defaults". Changes persist immediately through the existing
`PUT /api/settings` → `auth.applyPreferences` path — no new endpoint. The
Settings → Dashboard tab reuses the same `DashboardFieldsEditor`.

The field catalog (`DASHBOARD_FIELDS` in `api/settings.ts`) names the same **five document dates**
the document page shows (three in the hero's property list, Added and Edited on
its stamp line), so both surfaces distinguish the same set:
**Date on document** (`date`, the document's own date — value kept for back-compat),
**Due date** (`due_date`), **Expiry date** (`expiry_date`), **Date added to library**
(`added_date` → `created_at`) and **Last edited** (`last_edited` → `updated_at`).
On a tile every date renders with a short muted prefix (Date / Due / Expires /
Added / Edited, no colon) so several dates stay unambiguous and tile metadata
reads consistently as key: value — Amount stays bare (currency self-identifies)
and Sender stays a plain name. **Added** and **Edited** are moments, so they
show the date in the reader's own time zone, and Added carries the time for
the first 48 hours ("Added 23 December 2026, 14:05"), in every layout. The
document's own dates (Date, Due, Expires) have no time zone. Only `date` is enabled by default. The list API returns all five dates on
every item (see api.md §1.10.2).

### Household → Taxonomy tab (`AdminMetadataPanel.vue`)

Admin's former Metadata tab, on the household page for an admin and
above (`HouseholdSettingsView.vue`); the FX seeding controls still show only to
the operator. It manages the reference taxonomy with full CRUD, grouped into
**Senders**, **Recipients**, **Kinds**, and **Currencies** cards (lazy-loaded on
first open). Senders and recipients share the id-keyed create / rename-or-merge /
delete-with-reassign UI (`sender-*`, `recipient-*` testids); kinds are slug-keyed
with an Edit of the name and the hint (a name collision is a row error — no merge) and
reassign-by-slug delete (`kind-*` testids). The **Currencies** card lists codes
in use with counts and offers a **normalise** form (from-select +
to-input) behind a confirm step, surfacing the per-table result, an FX-missing
warning (`currency-fx-warning`), or a refusal listing override conflicts
(`currency-conflict`). It also carries an **FX rates** subsection
(`GET /api/admin/fx-rates`) listing each in-use code's rate status
(`fx-row-{code}`, `fx-status-{code}`): USD as base, a seeded rate + as-of, or
**No rate** with a **Fetch rate** button (`fx-fetch-{code}`, live provider) and
an **Enter manually** fallback form (`fx-manual-toggle-{code}` →
`fx-manual-input-{code}` + `fx-seed-submit-{code}`), which also opens
automatically when a live fetch fails. All mutations go through
`src/api/admin.ts` and refresh the shared taxonomy cache.

**Component structure.** `AdminView.vue` and `HouseholdSettingsView.vue` are
thin shells (PageHeader + tablist + one `v-show` section per tab); each tab is
its own component, under `src/views/admin/` (`AdminSystemPanel`,
`AdminArchitecturePanel`, `AdminCoveragePanel`, `AdminUsersPanel`,
`AdminAiSpendPanel`, `AdminLlmBackendPanel`, and `AdminMetadataPanel`, which the
household page mounts) or `src/components/household/`. The eager tabs
self-load on mount; the others take an `:active` prop and load on first open. The Senders/Recipients/Kinds cards are three instances of one
generic **`TaxonomyCrudPanel.vue`** driven by a `TaxonomyDescriptor`
(`src/views/admin/taxonomyCrud.ts`): the descriptor captures every point the
three entities diverge — `keyOf` (id vs slug), `hasMerge` (kinds have none),
`parseReassign`, and the API callables — so the shared panel stays
behaviour-identical to the original three inline blocks. A descriptor with
`hint` (only kinds set it) adds a hint field to the add and edit forms
(`AppTextarea`, three rows, 300 characters), shows each row's hint under its name
(two lines at most, `[data-testid="kind-hint-<slug>"]`) and renames the row
button from Rename to Edit: the hint is what extraction reads when it picks a
kind (mockup `261212-kind-hint`, option A; #307). An emptied hint field clears
the hint. Adding a name that already exists does not change that kind's hint
(`POST /api/kinds` returns the row there is), so the add form then says the
hint was not saved and keeps what was typed. A row with a running action marks only that action's button as
working (`pendingActions`). Currencies + FX stay
inline in `AdminMetadataPanel` (a different per-row-state idiom, not taxonomy).

### Spending board and workspace (`components/spending/`)

The board and workspace views above are built from a dedicated component set
under `src/components/spending/`, plus two pure modules under `src/spending/`
that own money arithmetic and band/colour derivation so no component computes
either itself:

- **`spending/money.ts`** — exact arithmetic over the decimal-string amounts
  the spending API sends (`toCents`/`fromCents`/`formatMoney`). Money crosses
  the wire as a string (`"1284.50"`), never a JSON number: subtracting two
  amounts as floats loses cents (`1284.50 - 1142.20` is
  `142.29999999999998` in IEEE754), so every money computation on this
  surface — ranking split values for the fold, the headline's
  period-over-period delta — is done in integer cents and formatted back.
- **`composables/facetVocabulary.ts`** — the controlled facet vocabulary,
  fetched once and shared, as a Pinia store behind a `useFacetVocabulary()`
  wrapper. Modelled on `composables/taxonomyOptions.ts` deliberately (same
  `ensureLoaded()` promise latch, same best-effort failure) — a second caching
  idiom would be a worse outcome than a second fetch. The reason it exists is
  not the app-wide request count but that two consumers appear on **one
  screen**: the workspace's drill panel needs the vocabulary for its label
  editor and `ChartRuleEditor` needs it for its clause rows, and two independent
  snapshots of a mutable list can disagree about which values still exist —
  which is exactly the state the editor is built to show and repair. Adopted in
  those two; the four unrelated `fetchFacets` call sites keep their local refs.
  Because it is a Pinia store and there is no global `setupFiles`, every spec
  that mounts a consumer needs `setActivePinia(createPinia())`.
- **`spending/ruleText.ts`** — `ruleSummary()` / `splitSummary()`, a rule
  rendered as one line of English. Shared because there are two renderers of the
  same rule — `QuestionDraft`'s summary line and `ChartRuleEditor`'s — and two
  copies would drift into visibly disagreeing about one rule. Its `facets`
  argument defaults to none, in which case it prints raw facet and value
  **keys**: that is what `QuestionDraft` does, since it holds no vocabulary and
  adding a fetch there for labels alone would not pay. A key the vocabulary
  cannot resolve falls back to the key rather than disappearing — the same rule
  the editor's chips follow, defined once here.
- **`spending/palette.ts`** — `bands()`, the one place that turns a chart's
  raw splits and cells into the ordered, coloured stack bands every chart
  component draws: sums cell totals per split value in exact cents, folds
  whatever doesn't fit the shared five-slot palette
  (`@/utils/splitPalette` — see below) into a single "Other" band without
  losing a cent, fixes one band order (largest first by the range's total,
  Other last) that the stack, the legend and the tooltip all follow, and assigns each band a colour (a stored colour wins its slot
  first; everything else is hash-derived and de-collided against what's
  already claimed). Every consumer — `SpendingChart`, `SpendingLegend`,
  `SpendingCard`, the drill panel — reads `bands()`'s output; none derives a
  colour of its own. Colours are assigned by value before the sort, so a
  band keeps its colour when the order changes.
- **`spending/periods.ts`** — `fillPeriods()`: every period from the first to
  the last at the chart's grain, because the API sends no cell for an empty
  one. **`spending/money.ts`** `formatTick()` writes the y ticks ("EUR 200",
  "−EUR 100").
- **`utils/chartStyle.ts`** — the drawing rules both bar charts share
  (`SpendingChart` and `DocumentsAddedChart`): bar width (about two thirds of
  a period's slot, at most 120px), the 2px surface-coloured segment gap,
  `chartFonts()` (the tick font: the brand's `--font-sans`, read when a chart
  is set up, since a canvas does not inherit the page's font) and `emptyPeriodStub()`,
  the Chart.js plugin that draws the 3px `quiet` stub on an empty period.
  One copy, so the two charts cannot drift apart.
- **`utils/chartTooltip.ts`** and **`components/charts/ChartTooltip.vue`** —
  both bar charts' tooltip, in HTML over the page (#294). Chart.js draws its
  own tooltip inside the canvas and clamps it there, so on a 112px card chart
  a bar with three bands lost its last rows and the total. Each chart sets
  `enabled: false` and passes `useChartTooltip().external`: Chart.js still
  builds the model (`mode`, `itemSort`, `filter`, `callbacks`), `tooltipView()`
  turns it into rows with their swatch colours and an anchor in viewport
  pixels, and `ChartTooltip` teleports to `body`, fixed, placed by
  `placeTooltip()` beside the bar (right, else left) and clamped 8px inside
  the viewport. A design-system popover (`panel`, `line` edge, `radius-lg`,
  `shadow-pop`, `type-body`, the period and the total at 600), with
  `pointer-events: none` so a click under it still drills. A scroll re-anchors
  it on its bar. `e2e/chart-tooltip.spec.ts` measures it on a mocked
  six-band card at all three widths, light and dark.
- **`SpendingChart.vue`** — the stacked-bar mark (Chart.js via
  `vue-chartjs`). Draws `band.light`/`band.dark` verbatim; the one exception
  is the unsplit chart (`bands` is `[]`), which draws its single series in
  `SPLIT_PALETTE[0]`. Never keyed on `data`, so a parent can hold the
  previous render on screen (dimmed) through a refetch without a flash. An
  empty period draws a 3px `quiet` stub (a plugin, not a dataset, so it has
  no tooltip or click); hovering a bar lists every band in it, top segment
  first, then the bar's total.
- **`SpendingLegend.vue`** — a display filter over the same `bands` prop the
  chart draws from. Click **isolates** a band; modifier-click (Cmd/Ctrl)
  **excludes** just that one. Both are client-side filters the parent also
  applies to the chart — this component never removes a hidden row from its
  own list, only marks it, so there is always a way back to "Show all". Each
  row's `aria-pressed` is repurposed to mean "this band is visible", not the
  conventional pressed/active toggle reading — deliberate, documented at the
  call site.
- **`SpendingFooter.vue`** — the "nothing is excluded silently" accounting
  statement: every document a chart's rule touched but its total did not
  count, in three labelled blocks. A refund is **netted**, not excluded — it
  stays inside the header total and lowers it, and must never appear here.
- **`SpendingCard.vue`** — one saved chart as it appears on the board: name
  (a link to `/charts/{id}`, the only route from the board into the
  workspace) + overflow menu, headline figure (the most recent *complete*
  bucket, never the last one drawn — the current period is always partial),
  compact chart, legend ribbon, a needs-attention line. A click on a bar of
  the compact chart navigates to `/charts/{id}` with the bar in the query
  (`spending/drillQuery.ts`: `drill=<period>` plus `value=<split value>`, or
  `segment=none` / `segment=other`); `SpendingWorkspaceView` opens the drill
  panel on it once `/data` has loaded and then drops those keys with
  `router.replace` (#296). Fetches nothing about
  the chart's *data* — `data` / `error` / `busy` are handed down by
  `SpendingBoardView`, which is what keeps one card's failure from taking
  down the rest of the grid. The overflow menu is **Move up / Move down /
  Edit / Rename / Delete**; Edit pushes `/charts/{id}?edit=1`, which
  `SpendingWorkspaceView` reads to open `ChartRuleEditor` for a member and then
  drops with `router.replace`; Rename and Delete are each two-step in place (an inline
  name input with Save/Cancel; a Confirm/Cancel pair) rather than firing on
  one click — Rename issues its own `PATCH /api/spending/{id}` (the one
  action this card fetches for itself) and emits `renamed`; Delete still
  emits `delete` for the board to act on, only gated behind the confirm step.
  An earlier Edit item only navigated to the chart and edited nothing, and was
  removed; this one opens the editor (2026-12-07). Renaming is on both: the
  chart's own page renames it through `ChartRuleEditor`'s Name field.
- **`SpendingDrillPanel.vue`** and its three bodies — the drill-through
  shell (a native `<dialog>` opened with `showModal()`, side-panel or
  bottom-sheet presentation) plus `DrillCellBody` (one bar: period × split
  value; between an invoice and a receipt listed as two payments of the same
  amount it offers **Count once**, which calls `mergePayment` for a member,
  emits `changed` so the workspace refetches `/data`, and reloads the cell),
  `DrillBucketBody` (a footer exclusion bucket, paginated past the
  server's page cap), and `DrillOtherBody` (the folded "Other" band's
  second step — reads cells `/data` already fetched for the clicked period
  and issues no request of its own, which is the entire reason the fold
  "costs no request"). Each body owns its own fetch; the shell fetches
  nothing and knows nothing about drill content.
- **`QuestionDraft.vue`** — the board header's "ask a question" free-text
  flow (`POST /api/spending/draft`), rendering exactly one of three states:
  expressible (preview, save enabled), partly-expressible (the same preview,
  labelled an approximation, plus `unknown_terms`), or collapsed
  (`unknown_terms` and a message only, **no preview**, save disabled — a
  fully-dropped rule would preview as "every document in the archive",
  which is the most confidently wrong answer this feature can give).
- **`ChartRuleEditor.vue`** — the workspace's chart editor (**Edit chart**): a
  Name field, the split-axis picker, and a saved chart's rule as editable rows
  (facet / `is`–`is not` / values), previewing through
  `POST /api/spending/preview` and saving all three with one
  `PATCH /api/spending/{id}`. The name is sent only when it changed, is checked
  client-side for blank and for the API's 120 characters, and a `409` (the
  route's only one: a name another chart has) shows under the Name field. The
  split picker lists no split, every facet, then **Sender** (`SENDER_SPLIT` in
  `api/spending.ts`, mirroring `library.charts.query.SENDER_SPLIT`); sender is
  not a facet, so it is never judged stale against the facet list. It owns its own write, the way `SpendingCard` owns
  its rename, because a failed save must leave the edited rows on screen and
  only the component holding them can promise that.

  The invariant it is built around: rows are seeded from `chart.rule.all`
  **verbatim**, and the vocabulary only *labels* and *offers* — it never
  filters. A chart naming a value deleted since it was saved still loads, and
  this editor is what repairs it, so a lost value renders as a flagged,
  removable chip (`AppChipPicker` flags any chosen value missing from the items
  it is given, and lists it ticked in its checklist) and a lost facet as a
  disabled placeholder option. Filtering the rows against the live vocabulary is a
  one-line change that would silently delete the clause the owner came to fix.

  The values column is `AppChipPicker`: every chosen value is a chip with an
  ×, and values are picked in a dialog with a search field ("Choose values for
  Category"), so a long facet scrolls inside the dialog rather than down the
  page. It replaced a `FilterPill` that
  read `Values: <first name> +N` and hid the rest (#300, the owner's pick in
  `brand/design-system/mockups/261207-chart-values-field/`). **`AppMultiSelect`
  was rejected**: it offers to *create* a typed value, and the facet vocabulary
  is closed — the API 422s on a value that does not exist — so its primary
  affordance would be a guaranteed error. Above `@lg/workspace` the row gives
  the values the spare width: Filter on (`w-44`) and Match (`w-28`) are fixed,
  the values field is `flex-1`, and the row aligns to the top so a field that
  wraps onto a second line leaves the selects in place. The row stacks below
  `@lg/workspace`, and the geometry (no overflow at 375, 656 and 1280 with the
  dialog closed and open, the dialog inside the viewport, one, two and three columns at 375, 656 and 1280, and the values field
  wider than the facet select at 1280) is asserted in Playwright, never jsdom
  (§1.7.3).
- **`SpendingEmptyState.vue`** — the board's zero-charts screen. "All
  spending" is pinned first, created through the ordinary `POST
  /api/spending` path (not a migration seed — see §2.2 of the design spec
  for why a seeded row is wrong: a display currency nobody chose, and a
  one-shot that means "gone once deleted"). Its split axis degrades to
  whatever vocabulary actually exists: `default_split: 'category'` only
  works once the household's `category` facet has been seeded (`library
  label-archive --household <id>` — an operator step, never automatic on
  migrate/startup), so a fresh household proposes the chart **unsplit** instead, keyed on
  whether `GET /api/facets/counts` returned anything at all rather than on
  the literal `category` (a probe for that one facet by name would stay
  broken for an archive whose vocabulary exists but happens to have no
  `category` values yet). Every other proposal comes from that same counts
  route, ranked by document count.
- **`components/stats/DocumentsAddedChart.vue`** — the fixed **Documents
  added** card at the top of the board (`id="documents-added"`,
  `data-testid="documents-added-card"`, with `data-state` set to `loading`,
  `error`, `empty` or `ready`). It fetches its own data through
  `api/stats.ts` (`GET /api/stats/documents-over-time?interval=month&date_field=added&split=source&date_from=…`,
  docs/api.md), with `date_from` the first day of the month 11 months back,
  so it shows 12 months ending in the current one. The server zero-fills the
  months and buckets them in Europe/Amsterdam, so the card fills no gaps of
  its own. It draws:
  - one stacked bar per month, in the order the rows came. Each source has a
    **fixed slot by identity**, never by rank: email `category-1`, upload
    `category-2`, inbox (`inbox`) `category-3`, import `category-4`,
    note `category-5`, and api, mcp and any later source folded into
    **Other** in `category-other`. Bands stack largest first by the range's
    total, Other on top, and a source keeps its colour when the order
    changes. Colours reach the canvas through `chartColour()`.
  - a month with no documents as the `quiet` stub;
  - the y axis in whole numbers (`precision: 0`, `1,200`), and a tooltip that
    lists each source in the bar, top segment first, then the month's total;
  - a headline total ("12 documents") and a legend under the chart
    (`documents-added-legend`), each source with its swatch, its name and its
    total over the range; the Other row says it holds "API and MCP";
  - for a month still running (`timeline.partial_last_period`), "(so far)"
    after its label ("Dec 2026 (so far)") and a line saying its bar is not a
    full month, so a half month never reads as a drop;
  - a visually hidden table (`documents-added-table`, `sr-only`) of the same
    numbers: month, total and one column per source shown. A canvas is
    unreadable to a screen reader and to axe, so the canvas's `aria-label`
    points at the table.

  Loading says "Loading…"; a failed fetch says "Document counts didn't load.
  Check the connection, then try again." with a **Try again** button; a range
  with no documents says "No documents were added in the last 12 months."
  and draws no chart. Tests: `DocumentsAddedChart.spec.ts` (bars, slots by
  identity, stub, partial label, legend, table, states),
  `api/__tests__/stats.spec.ts` (the query), `SpendingBoardView.spec.ts` (the
  card above the board in every state), and `e2e/documents-added.spec.ts` on
  all three device projects (the card above the board, the legend's Note
  total equal to the table's Note column, no sideways scroll).

`@/utils/splitPalette` (`SPLIT_PALETTE`, `deriveSlot`, `resolveSplitColour`) is
a **shared** five-slot palette module, not owned by this feature. Its slots are
the design system's `category-1` to `category-5` roles, and the folded tail is
`category-other`. Chart.js paints a canvas, which cannot read `var()`, so
`chartColour()` reads each role's value for the current theme at runtime. The
split-vocabulary picker uses the same colours, so there is exactly one
mapping from a split value to a slot rather than two that could disagree.

#### Two container-query thresholds, not one

`PageHeader`'s `#controls` merge (§1.3, `@5xl`) already gates the header
toolbar on a **container** query rather than a viewport one, because the
content column is the viewport minus a sidebar the user collapses
independently. The workspace repeats that pattern at a second, smaller
threshold (`@3xl`, 48rem = 768px, spec §4.13) for its own toolbar and drill
panel, and adds two things the header toolbar never needed. Measured directly
in the real stack via Playwright (Task 10/12), not read off a class list:

| viewport | sidebar | `#app-page` border box | padding | content box |
| --- | --- | --- | --- | --- |
| 1280 | expanded | 1024 | 32 | **960** |
| 1280 | collapsed | 1200 | 32 | **1136** |
| 656 | overlay | 656 | 24 | **608** |
| 375 | overlay | 375 | 16 | **343** |

Three facts worth stating explicitly, each of which cost something to learn:

1. **A container query on `inline-size` evaluates against the content box**,
   so the padding comes off. Reading the border box predicts the wrong side
   of the threshold for the 1280-expanded case at the header's own `@5xl`
   (1024px = 64rem) boundary: the border box (`#app-page`) is **exactly**
   1024px, which reads as "at or above the threshold, should merge" — but
   the content box the query actually evaluates is 960px, **below** it, and
   the header correctly stacks. Reading the border box would have predicted
   the opposite outcome from the one the browser produces. This is why the
   table records the content box explicitly rather than leaving it to be
   inferred from the border box.
2. **The workspace uses a named container** (`@container/workspace` on the
   view root, `@3xl/workspace:` on its classes), not an unnamed one, because
   `PageHeader` already opens its own **unnamed** `@container` around the
   `#controls` slot. An unnamed `@3xl:` inside the workspace would silently
   bind to PageHeader's container instead of the workspace root — caught
   before shipping (Task 10), not after.
3. **The drill panel cannot use a container query at all.** A `<dialog>`
   opened with `showModal()` is in the browser's **top layer**, so it is not
   a descendant of any container in the document — no `@container` rule
   reaches it and no custom property inherits into it. `SpendingWorkspaceView`
   instead runs a `ResizeObserver` on its own content column
   (`SHEET_THRESHOLD_PX`, the same 768px constant the `@3xl/workspace` class
   is keyed to) and hands the panel a resolved `sheet` boolean as a prop.
   Never the viewport — `matchMedia`, `innerWidth`, and a `lg:` class are all
   wrong here for the same reason as fact 1: none of them can distinguish a
   960px column from a 1136px one at the same 1280px viewport width.

Both guards were watched failing before being trusted, not merely written and
assumed correct. Swapping the workspace's `@3xl:` for `lg:` and running
`e2e/spending-layout.spec.ts` reds at a 1024px viewport with the sidebar
expanded — "column is 704px (<768px) — the chip must show" — where the chip
resolves to hidden instead, because `lg:` (1024px) reports the viewport is
wide enough while the 704px content column is not. The pre-existing `@5xl` →
`lg:` swap on `e2e/header-toolbar.spec.ts` reds the same way at the header's
own threshold: at 1280px with the sidebar expanded the column is too narrow to
merge, expected `false` (stacked) received `true` (merged).

## 1.6 Dark mode

Dark mode is class-based: `.dark` on `<html>`, driven by `ThemeToggle` /
`useDark`, which persists the choice in localStorage. `tokens.css` declares every
colour role twice, light on `:root` and dark on `.dark`, and the role utilities
read the variables. A component therefore flips with no `dark:` colour class of
its own, and `no-raw-colour.spec.ts` fails a `dark:` palette twin like any other
palette class (§1.7). The `dark` custom variant in `main.css` stays for the one
non-colour swap, `ThemeToggle`'s sun and moon icons (`dark:hidden` /
`hidden dark:block`). The spending charts paint a canvas, so `chartColour()`
reads a role's dark or light value at runtime (§1.5, spending board).

## 1.6.1 PWA wiring

The app ships an installable web-app manifest — `frontend/public/manifest.webmanifest`
(`display: minimal-ui`, `scope`/`start_url` `/`, theme and background
`#f4f5f7`, the design system's canvas) plus three icons under
`frontend/public/icons/` (192, 512, and a 512 maskable). `frontend/index.html`
links the manifest, the `apple-touch-icon`, both favicons (`favicon.ico` at
48px and `favicon.svg`), and sets `<meta name="theme-color" content="#f4f5f7">`.

The icons come from two SVG sources in `frontend/public/` (brand.md §5):
`favicon.svg`, the rounded square for tabs, and `app-icon.svg`, the mark
full-bleed inside the central 80% that a maskable crop keeps.
`frontend/scripts/build-app-icons.sh` rebuilds the rasters from them:
`favicon.ico` (16, 32 and 48px), `apple-touch-icon.png` (180px),
`icons/icon-192.png`, `icons/icon-512.png` and `icons/icon-512-maskable.png`. It
needs `rsvg-convert` and ImageMagick 7. The rasters are committed, so the image
build needs neither. `src/__tests__/app-icon.spec.ts` checks each raster's size
and both SVGs' colours against `tokens.json`.

There is no service worker and no offline mode: installability is the whole
offline story — Library is a network-backed archive and an offline shell would be a
lie. Lighthouse's installability audit needs a served origin and a headed
Chrome, so it is deliberately not in CI; `frontend/src/__tests__/pwa.spec.ts`
covers the regression that actually bites instead — the manifest stays linked,
parseable and complete, and every icon it references really ships.

**Downloads in a home-screen app.** iOS gives a home-screen web app no
download manager: following an attachment link opens the file in a viewer with
no save or share control ([WebKit bug 290847](https://bugs.webkit.org/show_bug.cgi?id=290847)).
So every Download link is a `DownloadLink` (`components/DownloadLink.vue`). It
renders a plain `<a :href>` and leaves the click to the browser everywhere
except when `navigator.standalone === true` (iOS's home-screen flag) and the
Web Share API exists, and only for a plain primary tap. There a tap fetches the
file (the link reads **Preparing…** and ignores further taps meanwhile), names
it from the `Content-Disposition` header (`utils/contentDisposition.ts`; just
`document` when the header names nothing) and passes it to
`navigator.share({ files })`, whose sheet offers **Save to Files**. iOS refuses
a share that starts too long after the tap (`NotAllowedError`, typically after
a slow fetch), so the link keeps the file and reads **Tap again to save**; the
second tap shares it at once. A dismissed sheet does nothing. Anything else —
the fetch fails, `canShare` refuses the file, the share errors — falls back to
following the link, which is the old behaviour. The detail view is reused
across previous/next navigation, so a change of `href` drops a kept file and
discards a fetch still in flight: one document's file is never shared from
another's page. The Web Share API exists only
in a [secure context](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/share),
so this works only for a home-screen app installed from the HTTPS origin; one
installed from the plain-HTTP LAN address keeps the old dead end. The **Open**
buttons are unchanged. `e2e/pdf-preview.spec.ts` fakes the standalone flag
and the share API against the real stack to prove the fetch and the filename.
It taps *Download* only once the preview has painted page 1, as a person would
(a tap during loading missed one run in six on mobile-webkit under load, #270).

## 1.7 Tests and checks

- `npm run test:unit` — Vitest component/behaviour specs (`ThemeToggle` dark
  toggle, `AppSidebar` nav, `AppHeader` search/hamburger emits, the `App*` form
  components incl. error-summary focus, conditional reveals, date-input ISO
  emission), plus the unchanged API-client/store/router/view specs. Every view
  spec also asserts its page heading — the unit-speed guard for the
  acceptance-contract copy (`Sign in`, `Upload documents`, `Documents`, …).
- `npm run test:coverage` — Vitest with V8 coverage. Gated in CI:
  lines/statements/functions ≥ 85%, branches ≥ 75% (branches run structurally
  lower). CI surfaces the report on the run summary, as an HTML artifact, and
  as a sticky PR comment.
- `npm run type-check` (`vue-tsc`), `npm run lint` (ESLint).
- Design-system guards (brand.md §6.4), all in the unit suite except the last.
  `src/__tests__/no-raw-colour.spec.ts` fails on any Tailwind palette class
  (`text-gray-500`, `dark:bg-violet-500`), a white or black colour class
  (`bg-white`, `fill-white`, `ring-offset-gray-100`), or a literal colour
  (3-, 4-, 6- or 8-digit hex, `rgb()`, `hsl()`, `oklch()` and the other
  colour functions) outside its allow-list of data files
  (`tokens.css`, `main.css`'s page tones, `api/settings.ts`,
  `utils/splitPalette.ts`). `src/assets/__tests__/canvas-tones.spec.ts` and
  `src/__tests__/app-icon.spec.ts` hold the page tones and the icon to
  `tokens.json`. `e2e/a11y.spec.ts` runs axe's WCAG 2 A/AA rules
  (`@axe-core/playwright` 4.10.2) on sign-in, the six signed-out account pages
  (plus `/verify-email`'s password step, reached by answering its first post
  with the server's `403`) and nine signed-in screens (`/`, `/ask`, `/charts`, `/upload`, `/vocabulary`,
  `/jobs`, `/settings`, `/household` and its Email-in tab), in light and dark,
  on the chromium project only. Its first test fails if flipping
  `.dark` leaves `--canvas` unchanged, so a dark audit cannot silently re-run
  light.
- `npm run build && npm run check:assets` — `scripts/check-assets.mjs` was
  **repurposed** from a GOV.UK-licensing gate into a **govuk-residue gate**: it
  scans `dist/` and fails if any file name or text content reintroduces
  `govuk-`, GDS Transport, or crown/crest references (guarding against a partial
  reskin regression).
- `npm run test:e2e` — Playwright against the real stack. Five projects: desktop Chromium, mobile WebKit (375 px, iPhone 14), tablet WebKit (iPad gen 11), **desktop Firefox**, and **desktop WebKit** (Safari). The chromium/mobile/tablet projects run the full suite; the two desktop-engine projects are **scoped (via `testMatch`) to `e2e/pdf-preview.spec.ts` only** — they exist to prove the self-rendered PDF preview behaves identically across all three engines, without forcing the rest of the suite onto Firefox. That spec proves canvases paint and scrolling reveals page 2 on each engine, and — with `navigator.standalone` and the Web Share API faked — that the detail page's header **Download** hands the named file to the share sheet without navigating away (§1.6.1). Recent flows have their own specs in `frontend/e2e/`: **`markdown-reader`** (upload a `.md` → the reader renders), **`projects`** (create → assign via the token multiselect → see it on the `/projects` index → filter the dashboard by it), **`notes`** (author a note → edit in place → restore a version), **`topics-readonly`** (topics show as read-only badges with no editor), **`admin-views`** (a person who is not the operator sees no Admin link and is redirected from `/admin`; the operator reaches `/admin` and all seven tabs render, the Storage tab listing household 1; a sender renamed through the API shows on the household page's Taxonomy tab), **`dashboard-layouts`** (a fresh browser starts on Rows, each layout opens a document and the choice survives a reload; the table fits without sideways scroll where it shows and falls back to the list where it does not; a row's computed 4px type band), **`tile-border-colour`** (sets a per-kind override and asserts the tile's *computed* border colour — the cascade-layer regression guard), **`review-queue`** (a future-date edit flags a doc `needs_review`, then the queue is entered, advanced, and exited), **`held-emails`** (navigation + empty state only — the e2e stack has no IMAP, so the hold flows live in vitest + backend tests), **`auth-flows`** (sign up through the real ALTCHA check and confirm the address from the mail; reset a forgotten password from the mailed link in a browser that is signed in, and land on the sign-in form; change the password in Settings → Account, delete the account, and see it refused at sign-in), **`responsive`** (now also the six signed-out account pages and Settings → Account with its delete question open, on every project, so at 375px on mobile-webkit), **`csp`** (below), **`household-stale-tab`** (*Writes from a stale tab*, §1.3.1) and **`household-settings`** (the household page as a member and as an owner, including Storage, and PDF passwords saved, counted after a fresh page and cleared by an owner of a household of their own, including the Email-in tab: a sender added, kept across a reload and removed, then a new address with its grace notice). **The stack runs signup** (`frontend/e2e/compose.e2e.yml`, as [deployment.md](deployment.md) allows on a local test stack): mail goes to a Mailpit sink whose HTTP API (`E2E_MAILPIT_URL`, default `http://localhost:8025`) `e2e/fixtures/mail.ts` reads the links from; the legal pages are placeholders in `frontend/e2e/legal/`; the api and the worker share these settings, because the worker sends the mail; every peer is trusted to name its client, so each account test sends its own `X-Forwarded-For` (a 203.0.113.x documentation address) and signup's per-client limit (10 an hour) counts it alone; mail-in is set up on the api only, so the Email-in tab has an address while nothing polls. **`csp`** loads the app from the api itself (`E2E_API_URL`, default `http://localhost:8000`), the only origin that sends the enforced Content-Security-Policy (the stack sets `LIBRARY_CSP_ENFORCE`; it defaults to report-only): it proves it catches a refusal by planting an inline script, then requires none on the signed-out pages, the signup check solving in its `blob:` worker, the signed-in pages and a PDF drawn by pdf.js; with `blob:` taken out of `worker-src` it fails. The admin spec needs an operator login (`E2E_ADMIN_USERNAME`/`E2E_ADMIN_PASSWORD`; CI creates an `e2e-admin --admin` user). Every spec is gated by `requireStack()` (`e2e/fixtures/require-stack.ts`), which **skips locally and throws in CI** — see §1.7.1. **CI shards the five projects across three parallel jobs**, each with its own stack: `desktop` (chromium + firefox + webkit), `mobile` (mobile-webkit) and `tablet` (tablet-webkit). Playwright stays at `workers: 1` — the specs share a backend and assert on the same household's lists, so concurrent workers would see each other's documents — and a shard still runs its own specs serially; it just no longer waits for the other projects. Selection is by `E2E_PROJECTS` (space- or comma-separated, read in `playwright.config.ts`), which **throws on an unknown name** so a typo in the matrix cannot quietly run nothing; unset — the local default — runs all five. Each shard installs only the browsers it needs, which is why the two WebKit shards no longer download Chromium and Firefox.

### 1.7.0 The nightly retrieval-recall heartbeat

`.github/workflows/e2e-nightly.yml` runs `library eval-recall` nightly rather
than in the PR gate, because it needs a warm embedder. It reports and never
gates.

**Owned by `docs/ask.md` §1.2 *Measuring recall*** — the schedule, the
`/health` wait, why it cannot gate, the corpus, the baseline and what the
numbers mean all live there. This section is deliberately a pointer rather
than a second description: the workflow's entire remaining substance is one
CLI command, and the browser journey that justified describing it beside the
e2e suite was deleted with the series stack on 2026-08-31. Two descriptions of
one workflow, neither declared in the other's `Covers:`, is what #137 was
filed about — both could be green and wrong at once.

### 1.7.1 The e2e job cannot pass without running

`playwright test` **exits 0 when every test skips**, and there is no
`--fail-on-skip`. Every spec used to open with
`test.skip(!BASE_URL, 'E2E_BASE_URL is not set …')`, so deleting `E2E_BASE_URL`
from the workflow made all 19 specs skip and the job report **green having
launched nothing**. Nothing distinguished "the stack was fine and everything
passed" from "the stack was never there".

Two independent guards now, because they fail in different ways:

1. **`requireStack()`** — `throw` when `CI` is set and `E2E_BASE_URL` is not;
   `test.skip` otherwise. The local behaviour is deliberately unchanged: running
   `npm run test:e2e` without a stack still skips cleanly, which is the whole
   reason the original gate existed.
2. **`scripts/assert-e2e-ran.mjs`** — parses the Playwright JSON report and fails
   when too few tests executed, or when any skip reason mentions
   `E2E_BASE_URL`. The floor is 40 unless `E2E_MIN_EXPECTED` overrides it, which
   each CI shard does (desktop 30, mobile 25, tablet 22 — set below the observed
   53/44/40 with headroom). They sum to 77, so sharding tightened this gate
   rather than loosening it. Not redundant: a reporter change, a `--grep` that matches
   nothing, a project-filter typo, or a spec that fails to collect all produce a
   green run with too few tests and none of them trip a throw at module scope.
   A missing or unparseable report exits 2 — distinct from 1, because "no report"
   and "nothing wrong" must not share an exit code.

CI runs **`npm run test:e2e:ci`**, which chains the assertion; local
`npm run test:e2e` is untouched. Every floor is set well below its run's real
count so adding or removing a test does not red it — they answer "did the suite
run at all", not "how many tests are there".

Demonstrated rather than assumed: with `CI=1` and no `E2E_BASE_URL` the run exits
**1**; without `CI` it reports **32 skipped** and exits 0.

### 1.7.2 Accessibility lint

`eslint-plugin-vuejs-accessibility` (`flat/recommended`) runs as part of
`npm run lint`, which CI already gates. The app had 172 `aria-*` attributes, 54
roles and a native `<dialog>` with focus restore, and **nothing protected any of
it**.

Vue's own `flat/essential` is deliberately **kept** rather than upgraded to
`flat/recommended`, which the plan proposed as "near-zero cost". Measured, it is
not: `flat/recommended` adds **1,598 pure-formatting violations**
(`vue/html-indent`, `vue/max-attributes-per-line`, …) against **55** real a11y
ones. That is an enormous diff for no reader benefit, and it would bury the
signal the a11y plugin exists to surface. The formatting upgrade is a separate
decision.

Two real defects were fixed:

- **`ThreadActionsMenu.vue`** announced `role="menu"` with `role="menuitem"`
  children and implemented none of the ARIA menu keyboard contract — no arrow
  keys, no roving tabindex, no focus-in on open. The roles are removed, so it now
  announces as what it is: two ordinary buttons in a container, Tab-reachable and
  Enter/Space-operable. (`AppPopover.vue` implements the contract properly and is
  the model if the roles are ever wanted back.)
- **`AppSidebar.vue`** made the persistent wordmark an `<h1>`, so every
  authenticated page had two competing top-level headings alongside the page
  title's. It became a `<p>`, and is now a `<span>` inside `AppLogo` — a
  screen-reader heading list no longer leads with the wordmark instead of the
  page title. (That page
  `<h1>` has since moved from `PageHeader` into `AppHeader`; it is still exactly
  one per page, and `AskView`'s mobile list screen gave up its own duplicate
  "Ask" heading when it did.)

The remaining rules are **off with a named exit** in `eslint.config.ts`, matching
the mypy ratchet's shape: the gate is real from its first run for everything
else, and new code cannot regress the rules that are on. One is off permanently
rather than as a ratchet, and the reason is worth knowing before someone "fixes"
it: **`no-redundant-roles` fires on `role="list"` on a `<ul>`, and that role is
load-bearing here** — Tailwind preflight sets `list-style: none`, and Safari drops
list semantics from an unmarkered list, so removing the role to satisfy the
linter would silently cost VoiceOver users the list. The genuinely redundant case
(`<fieldset role="group">`) was fixed instead.

### 1.7.3 Layout is asserted in Playwright, never in jsdom

**The rule: layout is asserted against real rects in Playwright. jsdom specs
assert behaviour and data flow only.**

It is written down because breaking it is so easy and so quiet. jsdom has no
layout engine, so `getBoundingClientRect` returns zeros — which means a
component spec can only test layout by *mocking* the rect, and a mocked rect
asserts the mock. Three separate composer fixes (`bf8da0c`, `60a2f06`,
`5a878a0`) each shipped with unit specs that asserted class strings, and none of
them could have caught the next regression.

The layout specs are `responsive.spec.ts`, `ask-layout.spec.ts`,
`detail-layout.spec.ts`, `charts-layout.spec.ts` and `header-toolbar.spec.ts`,
sharing
`e2e/fixtures/layout.ts` (overflow, grid column count, rect reads, docking and
overlap checks, and the internal-scroll helper). Two facts about this app that
those helpers encode, because both cost real time to rediscover:

- **`window.scrollTo` does nothing.** The shell is a fixed-height flex column
  and `#app-content` is the element that scrolls, so the document's own
  `scrollHeight` always equals its `clientHeight`. Use
  `scrollAppContentToBottom`.
- **Some things are not in the DOM until you scroll.** The detail view's action
  dock is `v-if`-mounted by an IntersectionObserver on the hero, so a spec must
  scroll it into existence — and the shared fixture document is exactly one
  viewport tall, so `detail-layout.spec.ts` seeds its own long note first.

The two `App*` specs that mock rects (`AppPopover.spec.ts`, `FilterPill.spec.ts`)
are deliberately left alone: they test open/close behaviour, not geometry.

## 1.8 What did not change

The reskin touched only the presentation layer. Unchanged **as of the reskin**
(2026-06-13) — this is a historical statement, and both directories have grown
since, so read it as "the reskin did not touch these", not as a current
inventory:

- `src/api/` — `client.ts` (fetch + CSRF double-submit), `documents.ts`,
  `taxonomy.ts`, `settings.ts`. API contracts per [api.md](api.md).
  (Since added: `account`, `admin`, `ask`, `facets`, `heldEmails`,
  `householdEmail`, `households`, `matters`, `notes`, `oauth`, `payments`,
  `projects`, `savedViews`, `spending`.)
- `src/stores/` — `auth.ts` (`useAuthStore`: `user`, `isAuthenticated`,
  `ensureLoaded()`, `login`/`logout`, `dashboardFields`, `applyPreferences`)
  and `flash.ts`. (Since added: `heldEmails`, `jobs`, `notifications`,
  `reviewQueue`, `savedViews`; and `auth` has grown the role getters `isOperator`,
  `householdRole`, `isHouseholdAdmin` and `canWrite`
  ([admin.md §1.3](admin.md); `canAdminister` went when Admin became the
  operator's alone), and `backgroundTone`,
  `tilePreview`, `dockPosition`, `phoneColumns`, `hideSummaryMobile`,
  `notificationSettings`, `kindColors`, `askProfile`.)
- `src/router/index.ts` route table and `authGuard` logic (only the rendered
  shell around the routes changed).
- The backend, auth/session/CSRF behaviour, and the snippet/highlight XSS-safety
  helpers in `src/utils/`.
