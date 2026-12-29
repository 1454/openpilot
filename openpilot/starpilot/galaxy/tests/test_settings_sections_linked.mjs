import assert from 'node:assert/strict'
const { CONTROL_CATEGORIES, SETTINGS_SECTIONS, SettingsPage } = await import('../web/js/settings.js')

// A settings section that no menu category opens is unreachable, however complete its page is.
const SPECIAL = new Set(['vehicle', 'phone'])  // drawn by their own category, not by cards
for (const section of SETTINGS_SECTIONS) {
  const category = CONTROL_CATEGORIES.find(item => item.groups.includes(section.id))
  assert(category, `${section.label} is in no menu category`)
  const pages = section.pages.map(page => '/controls/page/' + page)
  const opened = SPECIAL.has(section.id) || section.pages.includes(category.landing) ||
    category.cards.some(card => card.group === section.id) || (section.id === 'cameras' && category.tools.some(tool => tool.startsWith('/cameras/')))
  assert(opened, `nothing in ${category.label} opens ${section.label} (${pages})`)
}

// Added Controls is first on the menu and opens its page in one tap; Driving stays the default category.
assert.deepEqual([CONTROL_CATEGORIES[0].id, CONTROL_CATEGORIES[0].landing, CONTROL_CATEGORIES[1].id], ['added', 'added', 'driving'])
const loads = []
const page = { busy: false, state: { category: 'driving', parents: ['slc'], data: { page: 'hub' } }, feed: { load: name => loads.push(name) } }
SettingsPage.methods.selectCategory.call(page, CONTROL_CATEGORIES[0])
assert.deepEqual([loads, page.state.category, page.state.section, page.state.parents], [['added'], 'added', 'added', []])
page.state.data = { page: 'added' }
SettingsPage.methods.selectCategory.call(page, CONTROL_CATEGORIES[1])
assert.deepEqual([loads.at(-1), page.state.category], ['hub', 'driving'])
assert.equal(SettingsPage.computed.controlCategory.call({ state: { category: 'gone' } }).id, 'driving')
