// One whole customer call on the real page and the real server in practice mode. Used by page.mjs and practice.mjs.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {readdirSync, readFileSync, writeFileSync} from 'node:fs'
import {createRequire} from 'node:module'

const root = execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim()
export const playwright = createRequire(import.meta.url)(root + '/@playwright/test/node_modules/playwright')

// The page as a person uses it: by mouse, or by keyboard alone. Every screen it stops at is checked.
export function hands(page, keyboard = false) {
    const errors = [], calls = []
    page.setDefaultTimeout(10000)
    const safari = page.context().browser().browserType().name() === 'webkit'
    page.on('console', m => {
        // In WebKit, Playwright adds a stylesheet of its own to type or to take a picture, and the page rightly refuses it.
        const tool = safari && m.text().startsWith('Refused to apply a stylesheet')
        if (m.type() === 'error' && !tool && !/status of 4\d\d/.test(m.text())) errors.push(m.text())
    })
    page.on('pageerror', e => errors.push(e.message))
    page.on('request', req => { if (req.method() === 'POST') calls.push({path: new URL(req.url()).pathname, ...req.postDataJSON()}) })
    const back = safari ? 'Alt+Tab' : 'Tab'
    const idle = () => page.locator('main:not([inert])').waitFor()
    const see = (value, options) => page.getByText(value, {exact: typeof value === 'string'}).first().waitFor(options)
    async function check() {
        await idle()
        assert.deepEqual(errors, [])
        assert.deepEqual(await page.evaluate(() => {
            const wrong = []
            if (document.documentElement.scrollWidth > innerWidth) wrong.push('Sideways scroll')
            if (document.querySelector('header b').offsetHeight > 40) wrong.push('Name wraps')
            if (new Set([...document.querySelectorAll('header nav a')].map(node => node.offsetTop)).size > 1) wrong.push('Menu wraps')
            if (/\.\/niosx|--[a-z]|undefined|\[object|NaN/.test(document.body.innerText)) wrong.push('Words for a programmer: ' + document.body.innerText)
            for (const node of document.querySelectorAll('a, button, input, select, textarea, summary')) {
                if (!node.checkVisibility() || node.matches('.skip')) continue
                const {height, width, right} = (node.type === 'checkbox' ? node.labels[0] : node).getBoundingClientRect() // the words count as the box
                if (width < 44 || height < 44) wrong.push('Too small: ' + node.outerHTML)
                if (right > innerWidth + 1) wrong.push('Cut off: ' + node.outerHTML)
                if (node.matches('input, select, textarea') && !node.labels.length) wrong.push('No label: ' + node.name)
            }
            return wrong
        }), [])
    }
    async function use(locator, key = 'Enter') {
        await locator.waitFor()
        if (!keyboard) return locator.click()
        for (let n = 0; n < 90; n++) {
            if (await locator.evaluate(node => node === document.activeElement)) {
                assert(await locator.evaluate(node => getComputedStyle(node).outlineStyle !== 'none'), 'No focus ring')
                return page.keyboard.press(key)
            }
            await page.keyboard.press(back)
        }
        throw Error('Cannot tab to ' + locator)
    }
    const named = (role, name) => page.getByRole(role, {name, exact: typeof name === 'string'}).first()
    async function press(name) { await check(); await use(named('button', name)) }
    async function go(name) { await check(); await use(named('link', name)); await idle() }
    async function fill(name, value) {
        await idle()
        const field = page.getByLabel(name, {exact: true})
        await field.fill(value)
        assert.equal(await field.inputValue(), value)
    }
    const tick = name => use(page.getByLabel(name, {exact: true}), 'Space')
    const heading = (name, options) => page.getByRole('heading', {name, exact: true}).waitFor(options)
    // See the plan, read it, do it.
    async function agree(action, expected) {
        await press('See the plan')
        await page.locator('.big').waitFor()
        if (expected) await see(expected)
        await press(action)
    }
    return {page, errors, calls, idle, see, check, press, go, fill, tick, use, heading, agree}
}

// The first screen of a new installation, then the front page.
export async function begin({page, press, fill, heading}) {
    await heading('Your initials')
    assert.equal(await page.locator('header nav a[data-off]').count(), 4)
    await fill('Initials', 'sample')
    await press('Save')
    await heading('Build a host')
}

export async function wholeCall(hand, {picture} = {}) {
    const {page, calls, see, check, press, go, fill, heading, agree, idle} = hand
    const steps = async n => { await idle(); assert.equal(await page.locator('.walk .number').count(), n) }
    await go('Demos')
    await heading('Prepare a customer demo')
    await page.locator('option[value="sample-251"]').waitFor({state: 'attached'})
    assert.equal(await page.getByLabel('Lab server').inputValue(), 'sample-251', 'the first usable server is picked')
    assert.equal(await page.locator('option[value="sample-253"]').evaluate(node => node.disabled), true)
    await fill('Customer or call name', 'Acme Bank')
    await see('It will be called sample-acme-bank.')
    await agree('Build demo', '8 things will be made.')
    await see('Ready to show.')
    await heading('acme-bank')
    await steps(5)
    if (picture) await page.screenshot({path: picture, fullPage: true})
    await press('Ask it now')
    await see(/sample-251 answered: www\.acme-bank\S* is at 192\.0\.2\.10/)
    await press('Hide speaking notes')
    assert.equal(await page.locator('.say').first().isVisible(), false)
    await press('Show speaking notes')

    await go('New demo')
    await fill('Customer or call name', 'Acme Bank')
    await press('See the plan')
    await see(/already in this account/)
    assert.equal(calls.at(-1).path, '/api/plan')
    await go('Demos')

    await go('Add a name')
    assert.match(await page.getByLabel('Zone', {exact: true}).inputValue(), /^acme-bank\./)
    await fill('Name', 'loans')
    await fill('Points to', '192.0.2.999')
    await press('See the plan')
    await see('192.0.2.999 is not a valid A value.')
    await idle()
    assert.equal(await page.evaluate(() => document.activeElement.name), 'value', 'the wrong field is ready to correct')
    await fill('Points to', '192.0.2.20')
    assert.equal(await page.locator('#wrong').count(), 0)
    await press('See the plan')
    await see('1 thing will be added.')
    await press('Cancel')
    await heading('Add a DNS name')
    assert.equal(await page.getByLabel('Points to', {exact: true}).inputValue(), '192.0.2.20', 'Cancel keeps what was typed')
    await agree('Add name')
    await heading('A new name')
    await see('“I added loans a moment ago, and here it is.”')
    await steps(6)
    await press('Ask it now: A new name')
    await see(/sample-251 answered: loans\.acme-bank\S* is at 192\.0\.2\.20/)

    await go('Add a network')
    await fill('Subnet and size', '192.0.2.128/25')
    await fill('Name', 'Boston office')
    await fill('DHCP range (optional)', '192.0.2.40-192.0.2.50')
    await press('See the plan')
    await see('The DHCP range must be a first and last address inside 192.0.2.128/25.')
    await idle()
    assert.equal(await page.evaluate(() => document.activeElement.name), 'range')
    await fill('DHCP range (optional)', '192.0.2.140-192.0.2.200')
    await agree('Add subnet')
    await see(/DHCP 192\.0\.2\.140 to 192\.0\.2\.200/)

    await go('Add many names')
    await press('See the plan')
    await see('Paste at least one line, or pick a CSV file.')
    await fill('Paste them here', 'desk 192.0.2.300')
    await press('See the plan')
    await see(/^Line 1: /)
    await fill('Paste them here', Array.from({length: 30}, (_, n) => 'host' + (n + 1) + ' 192.0.2.' + (n + 30)).join('\n'))
    await agree('Add all', '30 things will be added.')
    await see('“These 30 went in together, in one step.”')
    await see(/^30 items, such as host1\./)

    await go('Save a block list')
    await fill('List name', 'gambling')
    await fill('Domains, one per line', 'casino.example\nbets.example')
    await agree('Save list')
    await heading('A domain list')

    await go('Make changes')
    await go('Copy a zone')
    await fill('Name of the copy', 'copy.example.net')
    await agree('Copy zone', 'A new zone will be made with 36 records.')
    await see(/copy of your zone, 36 records/)
    await steps(10)

    await press('Compare with the template')
    await heading('It still matches the template')
    await see(/^Added here since/)

    await go(/^Old zone…/)
    await press('See the plan')
    await page.getByLabel('Type disable to go ahead').fill('delete')
    assert(await page.getByRole('button', {name: 'Disable it'}).isDisabled())
    await page.getByLabel('Type disable to go ahead').fill('disable')
    await press('Disable it')
    await heading('An old zone, disabled')
    await see('Not ready to show.')
    await see(/Turned off: DNS zone acme-bank/)

    await go('Make changes')
    await go('Change a tag on many blocks')
    await fill('Tag to set', 'Site')
    await fill('New value', 'Boston')
    await press('See the plan')
    await see('Fill in “Only blocks inside”, or a tag and its value.')
    await fill('Only blocks inside', '192.0.2.0/24')
    await agree('Change tags', '1 address block in sample-acme-bank will be changed.')
    await heading('Changed tags')
    await steps(12)

    await go('Undo')
    await see(/and these changes since/)
    await press(/^Undo: A record loans/)
    await see('1 thing will be removed.')
    await press('Undo')
    await see(/^Undone: loans/)
    await page.goBack()
    await idle()

    await go('Demos')
    await heading('The site')
    await press('Undo this demo')
    await see(/^78 things will be removed and 2 things will be put back as before\.$/)
    await page.locator('summary').click()
    await see(/^Turn on acme-bank/)
    await see(/^Put back on 192\.0\.2\.0\/24: no value instead of 'Boston'|^Put back on 192/)
    await press('Undo this demo')
    await heading('Nothing of yours is left for acme-bank')
    await go('Undo')
    await see('Nothing to undo. Nothing you made here is left.')
    await check()
}

// Build a host, look at it, put a demo on it, and remove it. The real scripts run against practice's Proxmox.
export async function wholeHost(hand, {picture} = {}) {
    const {page, calls, idle, see, check, press, go, fill, tick, use, heading, agree} = hand
    const row = name => page.locator('tbody tr', {hasText: name})
    const slow = {timeout: 60000} // these start several programs, which takes long on a busy Mac
    await row('sample-254').waitFor(slow)
    await idle()
    assert.equal(await page.locator('header nav a').first().innerText(), 'Hosts')
    await see(/ready to use in 10 to 15 minutes\.$/)
    assert.deepEqual(await page.getByRole('checkbox').evaluateAll(nodes => nodes.map(node => node.value + node.checked)),
        ['dnstrue', 'dhcptrue', ...['ntp', 'anycast', 'cdc', 'msad', 'dfp', 'authn', 'dgw', 'discovery'].map(id => id + 'false')])
    assert.equal(await page.getByLabel('Name', {exact: true}).inputValue(), 'sample-255')
    assert.equal(await row('sample-250').count() + await row('sample-west-252').count(), 0, 'only hosts of this person, in this Proxmox')

    // What cannot be built says why, next to what to change.
    await tick('Discovery Gateway')
    await see('Discovery Gateway needs a host of its own. Untick it, or untick the others.')
    await tick('Discovery Gateway')
    assert.equal(await page.locator('#wrong').count(), 0)
    await tick('Network Discovery')
    await see(/^Network Discovery needs a host of its own/)
    await press('Build host')
    await see(/^Network Discovery needs a host of its own/)
    await tick('Network Discovery')
    assert.equal(await page.locator('#wrong').count(), 0)
    await fill('Name', 'other-1')
    await press('Build host')
    await see(/^Start the name with sample-/)
    await fill('Name', 'sample-lab')
    await see('To put a demo on it later, end the name with a number, such as sample-255.')
    await fill('Name', 'other-1')
    await press('Build host')
    await idle()
    assert.equal(await page.evaluate(() => document.activeElement.name), 'name')
    await fill('Name', 'sample-255')
    await use(page.locator('.size summary'))
    await fill('Memory in GB', '2')
    await press('Build host')
    await see('Use 4 to 256 GB of memory.')
    await fill('Memory in GB', '8')
    await see('3 processors, 8 GB memory, 64 GB disk')
    await tick('Data Connector')
    await press('Build host')
    await heading('sample-255 is being built', slow)
    assert.deepEqual([calls.at(-1).services, calls.at(-1).memory], [['dns', 'dhcp', 'cdc'], '8'])
    await page.locator('.steps .now', {hasText: 'Join the Infoblox Portal'}).waitFor(slow)
    await see(/You can close this page\.$/)
    await see('Start DNS, DHCP and Data Connector')
    await check()
    if (picture) await page.screenshot({path: picture, fullPage: true})
    await page.reload() // The page closes. The build goes on.
    await see('sample-255 is ready.', slow)
    await row('sample-255').getByText('DNS, DHCP, Data Connector').waitFor(slow)

    await press('Turn on: sample-253')
    await see('sample-253 is on.', slow)
    await page.getByRole('button', {name: 'Turn on: sample-253'}).waitFor({state: 'detached', ...slow})
    await press('Build a demo: sample-255')
    await heading('Prepare a customer demo')
    await idle()
    assert.equal(await page.getByLabel('Lab server').inputValue(), 'sample-255')
    await fill('Customer or call name', 'Acme')
    await agree('Build demo')
    await see('Ready to show.')
    await press('Ask it now')
    await see(/sample-255 answered/)

    await go('Hosts')
    await row('sample-255').getByText('acme', {exact: true}).waitFor(slow)
    await press('Remove: sample-255')
    await heading('Remove sample-255?', slow)
    await see('Its services: DNS, DHCP and Data Connector')
    await see(/^It runs DHCP/)
    await see(/^Your demo acme asks this host/)
    await press('Cancel')
    await heading('Build a host')
    await row('sample-255').waitFor(slow)
    await press('Remove: sample-255')
    await press('Remove host')
    await see('sample-255 is removed.', slow)
    await row('sample-255').waitFor({state: 'detached', ...slow})
    assert.equal(await page.getByLabel('Name', {exact: true}).inputValue(), 'sample-256', 'a number is never used twice')

    await go('Proxmox settings')
    await fill('Proxmox address', 'bad address')
    await press('Save and check')
    await see('Use a name or an IP address, without spaces.')
    await fill('Proxmox address', 'pve.example.com')
    await press('Save and check')
    await heading('Is this your Proxmox?', slow)
    await press('Yes, it is the same')
    await see('Saved. Proxmox answers and is ready.', slow)
    await see('pve.example.com')
    await check()
}

// Move DHCP to a host from the list, with a network that has to stay. Then an answer that got lost, and undo. folder: where practice keeps its files.
export async function wholeMove({page, idle, see, check, press, go, fill, heading, agree}, folder, {picture} = {}) {
    const slow = {timeout: 60000}
    const from = page.locator('select[name=from]'), to = page.locator('select[name=to]')
    const picked = node => node.evaluate(node => node.selectedOptions[0].text)
    const focus = () => page.evaluate(() => document.activeElement.name)
    const only = value => fill('Only these networks (optional)', value)
    const change = (file, act) => { const data = JSON.parse(readFileSync(folder + file)); act(data); writeFileSync(folder + file, JSON.stringify(data)) }
    const record = () => 'runs/' + readdirSync(folder + 'runs').filter(name => /^move-.*\.json$/.test(name)).sort().at(-1)
    const undo = async () => { await press(/^Undo: /); await page.locator('.big').waitFor() }

    await page.getByRole('link', {name: 'Move DHCP here: sample-254'}).waitFor(slow)
    assert.equal(await page.getByRole('link', {name: /^Move DHCP here/}).count(), 1, 'only a host that is on and runs DHCP')
    await go('Move DHCP here: sample-254')
    await heading('Move DHCP')
    await idle()
    assert.equal(await page.locator('.jobs a').first().innerText(), 'Move DHCP')
    assert.equal(await picked(to), 'sample-254')
    const names = node => node.evaluate(node => [...node.options].slice(1).map(option => option.text))
    const groups = node => node.evaluate(node => Object.fromEntries([...node.querySelectorAll('optgroup')].map(group => [group.label, [...group.children].map(option => option.text)])))
    const mine = ['sample-207', 'sample-208', 'sample-253', 'sample-254']
    assert.deepEqual(await groups(from), {Yours: mine, 'Everyone else’s': ['old-pair (HA pair)', 'branch-dhcp', 'grid-member', 'old-dhcp-1 (in pair old-pair)', 'old-dhcp-2 (in pair old-pair)']})
    assert.deepEqual(await groups(to), {Yours: mine, 'Everyone else’s': ['old-pair (HA pair)', 'branch-dhcp']}, 'only what can be moved to')
    assert.deepEqual((await names(from)).slice(0, mine.length), mine, 'yours come first')
    await press('See the plan')
    await see('Pick the server or pair to move away from.')
    await idle()
    assert.equal(await focus(), 'from')
    await from.selectOption({label: 'sample-254'})
    assert.equal(await picked(to), 'Pick a server or pair', 'not to itself')
    await to.selectOption({label: 'sample-253'})
    await press('See the plan')
    await see('sample-254 serves no networks or DHCP ranges. There is nothing to move.')
    await from.selectOption({label: 'old-pair (HA pair)'})
    await to.selectOption({label: 'sample-254'})
    for (const [value, words] of [['198.51.100.0/99', '198.51.100.0/99 is not a network and its size, such as 192.0.2.0/24.'], ['203.0.113.0/24', 'Not on the server you move from: 203.0.113.0/24.']]) {
        await only(value)
        await press('See the plan')
        await see(words)
        await idle()
        assert.equal(await focus(), 'subnet')
    }
    await only('198.51.100.128/26')
    await press('See the plan')
    await see(/^Network 198\.51\.100\.128\/26 \(austin\) stays on old-pair, because its DHCP range .* is on branch-dhcp\. Move that range first\.$/)
    await only('198.51.100.0/26')
    await press('See the plan')
    await see('1 network and 1 DHCP range will move from old-pair to sample-254.')
    await page.getByRole('button', {name: 'Move 1 network', exact: true}).waitFor()
    await press('Cancel')
    await heading('Move DHCP')
    await idle()
    assert.deepEqual([await picked(from), await picked(to), await page.locator('textarea').inputValue()], ['old-pair (HA pair)', 'sample-254', '198.51.100.0/26'], 'Cancel keeps what was picked')
    await only('')
    await press('See the plan')
    await see('2 networks and 2 DHCP ranges will move from old-pair to sample-254.')
    await see('old-pair does not start with your initials. Check that it is yours to change.')
    await see(/^Leases do not move\. A device keeps its address until it renews\./)
    await heading('What stays, and why')
    await see(/^Network 198\.51\.100\.128\/26 \(austin\) stays on old-pair/)
    await see(/^DHCP range 198\.51\.100\.100-198\.51\.100\.120 has no server set/)
    await heading('Will be moved')
    await check()
    if (picture) await page.screenshot({path: picture, fullPage: true})
    await press('Move 2 networks')
    await heading('Not everything was moved')
    assert.deepEqual(await page.locator('.items').evaluateAll(lists => lists.map(list => list.children.length)), [4, 1], 'four moved, one did not')
    await check()

    // The answer to the last change got lost: that one needs a person, and the rest can still be undone.
    change(record(), run => { run.made.at(-1).state = 'sending' })
    await go('See Undo')
    await see(/^Network 198\.51\.100\.0\/26 \(boston\), .* and 2 more moved from old-pair to sample-254\. 1 needs a second look\. Not everything was moved$/)
    await undo()
    await see('3 things will be put back as before.')
    await see(/^The answer to moving DHCP range 198\.51\.100\.70-198\.51\.100\.90 was lost/)
    await press('Undo')
    await heading('Not everything was put back')
    await see(/^Network 198\.51\.100\.0\/26 \(boston\) is back on old-pair$/)
    await check()
    change('portal.json', objects => { objects['ipam/range/denver-1'].dhcp_host = objects['ipam/subnet/denver'].dhcp_host })
    await go('See Undo')
    await see(/^Not put back yet: DHCP range 198\.51\.100\.70/)
    await undo()
    await see('Nothing can be put back yet.')
    await press('Undo')
    await heading('Nothing was put back')
    await see(/Undo it again in a minute to make sure it stays there\.$/)
    change(record(), run => { run.made[0].seen -= 61 })
    await go('See Undo')
    await undo()
    await press('Undo')
    await see(/^Undone/)
    await see('Nothing to undo. Nothing you made here is left.')

    // Without anything that has to stay.
    await go('Make changes')
    await heading('Move DHCP')
    await idle()
    await from.selectOption({label: 'old-pair (HA pair)'})
    await to.selectOption({label: 'branch-dhcp'})
    await press('See the plan')
    await see('DHCP range 198.51.100.140-198.51.100.160 is already on branch-dhcp.')
    await see('old-pair and branch-dhcp do not start with your initials. Check that they are yours to change.')
    await press('Move 3 networks')
    await see(/ and 3 more moved from old-pair to branch-dhcp\.$/)
    await press(/^Undo: /)
    await see('5 things will be put back as before.')
    await press('Undo')
    await see(/^Undone: Network/)
    await see('Nothing to undo. Nothing you made here is left.')
    await check()
    // Whose is whose, also when somebody's initials start with yours, and when nothing is yours.
    const listed = async (list, act) => {
        const line = (name, n) => JSON.stringify({step: 'name', state: 'ok', text: name, name, id: 'dhcp/host/' + (n + 1), kind: name.includes('pair') ? 'pair' : 'server', target: true})
        await page.route('**/api/names', route => route.fulfill({contentType: 'application/x-ndjson', body: [...list.map(line), '{"done":true,"ok":true}'].join('\n') + '\n'}))
        try {
            await go('Add a DNS name')
            await go('Move DHCP')
            await heading('Move DHCP')
            await idle()
            await act()
            await check()
        } finally { await page.unroute('**/api/names') }
    }
    await go('Make changes')
    await listed(['samples-1', 'sample-1', 'SAMPLE_pair', 'Sample 3', 'sample', 'the-sample-4'], async () => {
        for (const node of [from, to]) assert.deepEqual(await groups(node), {Yours: ['sample-1', 'SAMPLE_pair (HA pair)', 'Sample 3'], 'Everyone else’s': ['samples-1', 'sample', 'the-sample-4']})
    })
    await listed(['samples-1', 'another-pair'], async () => {
        for (const node of [from, to]) assert.deepEqual(await groups(node), {'Everyone else’s': ['samples-1', 'another-pair (HA pair)']})
    })
    await listed(['sample-1'], async () => assert.deepEqual(await groups(to), {Yours: ['sample-1']}))
}

export async function wholeOld({page, calls, go, press, tick, check, heading, see, idle, use}) {
    const slow = {timeout: 60000}
    await go('Clear old hosts')
    await heading('Clear old hosts')
    await idle()
    assert.equal(await page.locator('nav [aria-current]').innerText(), 'Hosts')
    assert.equal(await page.locator('.old tbody tr').count(), 3)
    assert.equal(await page.getByRole('checkbox').count(), 2)
    assert.equal(await page.getByRole('checkbox', {checked: true}).count(), 0)
    assert(await page.getByRole('button', {name: 'Remove hosts'}).isDisabled())
    await press('Keep it: sample-207')
    await see('Kept: 1')
    await use(page.locator('.old summary'))
    await press('Show it here again: sample-207')
    await idle()
    await tick('Remove sample-253')
    await see('sample-253 goes from Proxmox and the Portal. That frees 64 GB of disk.', slow)
    await tick('Remove sample-249')
    await see('sample-253 and sample-249 go from Proxmox and the Portal. That frees 128 GB of disk.', slow)
    await press('Remove 2 hosts')
    await heading('Build a host', slow)
    assert.equal(calls.filter(c => c.path === '/api/host-clear' && c.hosts.length === 2).length, 1)
    await see('sample-249 is removed.', slow)
    await press('Build it again: sample-249')
    await check()
    assert.equal(await page.getByLabel('Name', {exact: true}).inputValue(), 'sample-249')
    assert.deepEqual(await page.getByRole('checkbox', {checked: true}).evaluateAll(nodes => nodes.map(n => n.value)), ['dns'])
    assert(!calls.some(c => c.path === '/api/host-build'))
    await go('Clear old hosts')
    await press('Keep it: sample-207')
    await see('No unused hosts. A host shows up here when it has been off for 7 days and nothing uses it.')
    await check()
}
