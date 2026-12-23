// Draws the Documents page into any .dp element, live: focus the search or press Options.
// data-look: card | plain. data-open: start open. data-active: start with two filters on.
(() => {
  const icon = {
    search: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4 4"/></svg>',
    options: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.5"/><circle cx="8" cy="17" r="2.5"/></svg>',
    chev: '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>',
    x: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7L7 17"/></svg>',
  }
  const pills = ['Kind', 'Sender', 'Recipient', 'Date', 'Tag', 'Project', 'Matter', 'More']
  const matters = [['Household', 24], ['Garden', 21], ['School', 18], ['Travel', 15], ['Hobbies', 12], ['Pets', 9], ['Books', 6], ['Bicycles', 3]]
  const facets = ['Category', 'Scope', 'Cost type', 'Vehicle', 'Person']
  const rows = [
    ['Energy statement December', 'Invoice', 'Energiebedrijf Noord', 'Added 23 December 2026, 14:05', '€131.40'],
    ['Letter about the new policy terms', 'Letter', 'Zorgverzekeraar Delta', 'Added 23 December 2026, 09:12', ''],
    ['Receipt winter tyres', 'Receipt', 'Garage Voorbeeld B.V.', 'Added 19 December 2026', '€412.00'],
    ['Water bill fourth quarter', 'Invoice', 'Waterbedrijf West', 'Added 17 December 2026', '€48.75'],
  ]
  let uid = 0
  function draw(el) {
    const id = `dp-panel-${++uid}`
    let open = el.hasAttribute('data-open')
    let active = el.hasAttribute('data-active') ? ['Sender: Energiebedrijf Noord', 'Category: Energy'] : []
    const look = el.dataset.look || 'card'
    el.innerHTML = `<div class="dp-in"><h3>Documents</h3>
      <div class="dp-bar">
        <div class="dp-top"><label class="dp-search">${icon.search}<input placeholder="Search documents…" aria-label="Search documents"></label>
          <button class="dp-btn" type="button" aria-controls="${id}">${icon.options}Options${icon.chev}</button></div>
        <div class="dp-panel ${look}" id="${id}">
          <div class="dp-group"><p class="dp-cap group-cap">Filter by</p><div class="dp-wrap">${pills.map((p) => `<button type="button" class="dp-chip">${p}${icon.chev}</button>`).join('')}</div></div>
          <div class="dp-group"><p class="dp-cap group-cap">Matters</p><div class="dp-scroll">${matters.map(([m, n]) => `<button type="button" class="dp-chip">${m} <span class="n">${n}</span></button>`).join('')}</div></div>
          <div class="dp-selects">${facets.map((f) => `<label>${f}<select><option>Any</option></select></label>`).join('')}</div>
        </div>
        <div class="dp-active"></div>
      </div>
      <div class="dp-todo"><b>To do</b><span>3 documents need review. <span>Show them</span></span><span>1 email held. <span>Review them</span></span></div>
      <div class="dp-tools"><span>120 documents</span><div><button type="button" class="dp-btn">Sort: Date added</button><button type="button" class="dp-btn">Rows</button><button type="button" class="dp-btn">Saved views</button><button type="button" class="dp-btn">Save view</button><button type="button" class="dp-btn">Fields</button></div></div>
      <ul class="dp-rows">${rows.map(([t, k, s, a, amt]) => `<li><strong>${t}</strong><div class="dp-meta"><span class="dp-tag">${k}</span>${s}<span>${a}</span><span style="color:var(--ink)">${amt}</span></div></li>`).join('')}</ul></div>`
    const panel = el.querySelector('.dp-panel'), btn = el.querySelector('.dp-top .dp-btn'), chips = el.querySelector('.dp-active')
    const paint = () => {
      panel.hidden = !open
      btn.setAttribute('aria-expanded', String(open))
      chips.style.display = active.length ? '' : 'none'
      chips.innerHTML = active.map((a, i) => `<button type="button" class="dp-chip on" data-i="${i}" aria-label="Remove filter ${a}">${a}${icon.x}</button>`).join('') + '<button type="button" class="dp-link">Clear all</button>'
    }
    btn.addEventListener('click', () => { open = !open; paint() })
    el.querySelector('input').addEventListener('focus', () => { open = true; paint() })
    chips.addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return
      active = b.dataset.i ? active.filter((_, i) => i !== Number(b.dataset.i)) : []; paint()
    })
    paint()
  }
  window.drawDocuments = draw
  document.querySelectorAll('.dp').forEach(draw)
})()
