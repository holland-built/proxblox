// node hub-app/tests/page.mjs [webkit|chromium WIDTH mouse|keyboard|faults|mixed|host|hostkeys|hostfaults|purpose|purposekeys|office|move|movekeys|lesson|lessonkeys|old]
// The page on its own practice server: one whole call, what goes wrong, or several demos. Without arguments, all of them, 4 at a time.
import assert from 'node:assert/strict'
import {execFile, spawn} from 'node:child_process'
import {existsSync, mkdtempSync, readdirSync, readFileSync, writeFileSync, rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {fileURLToPath} from 'node:url'
import {begin, hands, playwright, wholeCall, wholePurpose, wholeHost, wholeOffice, wholeOld, wholeMove} from './call.mjs'

const [, self, engine, width, how] = process.argv
if (!engine) {
    const jobs = ['webkit', 'chromium'].flatMap(engine => [1440, 1280, 390, 320].flatMap(width =>
        ({1440: ['mouse', 'keyboard', 'faults', 'mixed', 'host', 'hostkeys', 'hostfaults', 'move', 'movekeys', 'purpose', 'purposekeys', 'office', 'lesson', 'lessonkeys', 'old'], 390: ['mouse', 'keyboard', 'faults', 'host', 'hostkeys', 'hostfaults', 'move', 'movekeys', 'purpose', 'purposekeys', 'office', 'lessonkeys', 'old'], 320: ['mouse', 'host', 'move', 'movekeys', 'purpose', 'office', 'lesson', 'old']}[width] || ['mouse']).map(how => [engine, width, how])))
    let failed = 0
    await Promise.all([1, 2, 3, 4].map(async () => {
        while (jobs.length) {
            const job = jobs.shift()
            await new Promise(resolve => execFile(process.execPath, [self, ...job.map(String)], (error, out, err) => {
                console.log(...job, error ? 'FAILED\n' + out + err : 'passed')
                failed += !!error
                resolve()
            }))
        }
    }))
    process.exit(failed ? 1 : 0)
}

const data = mkdtempSync(tmpdir() + '/proxblox-page-')
const app = fileURLToPath(new URL('..', import.meta.url))
const server = spawn('python3', ['-c', `
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import server
http = server.serve(("127.0.0.1", 0), Path(sys.argv[2]))
print(http.server_address[1], flush=True)
http.serve_forever()`, app, data], {env: {...process.env, HUB_DEMO: '1', PROXBLOX_PRACTICE_PAUSE: '.5'}, stdio: ['ignore', 'pipe', 'inherit']})
const url = 'http://127.0.0.1:' + String(await new Promise(resolve => server.stdout.once('data', resolve))).trim() + '/'

const options = {}
if (!process.env.PW_TEST_CONNECT_WS_ENDPOINT && engine === 'webkit' && !existsSync(playwright.webkit.executablePath())) {
    const cache = process.env.HOME + '/Library/Caches/ms-playwright/'
    const installed = readdirSync(cache).filter(name => name.startsWith('webkit-')).sort().at(-1)
    options.executablePath = process.env.WEBKIT_PATH || cache + installed + '/pw_run.sh'
}
let browser, page
try {
    browser = process.env.PW_TEST_CONNECT_WS_ENDPOINT ? await playwright[engine].connect(process.env.PW_TEST_CONNECT_WS_ENDPOINT, {exposeNetwork: '<loopback>'}) : await playwright[engine].launch(options)
    page = await browser.newPage({viewport: {width: +width, height: +width > 1000 ? 900 : 844}, reducedMotion: 'reduce'})
    const hand = hands(page, how === 'keyboard' || how === 'office' || how === 'old' || how.endsWith('keys'))
    await page.goto(url)
    await begin(hand)
    const open = page_ => async () => { await page.goto('about:blank'); await page.goto(url + page_); await hand.idle() }
    if (how === 'hostfaults') await hostFaults({...hand, open: open('')})
    else if (how.startsWith('purpose')) await wholePurpose(hand)
    else if (how === 'office') await wholeOffice(hand)
    else if (how === 'old') await wholeOld(hand)
    else if (how.startsWith('host')) await wholeHost(hand)
    else if (how.startsWith('lesson')) await lesson(hand)
    else if (how.startsWith('move')) await wholeMove(hand, data + '/practice/')
    else if (how === 'faults' || how === 'mixed') {
        await open('#/demos')()
        await {faults, mixed}[how]({...hand, open: open('#/demos')})
    } else await wholeCall(hand)
} catch (error) {
    if (page) console.log(await page.locator('body').innerText())
    throw error
} finally {
    await browser?.close()
    await new Promise(resolve => { server.once('exit', resolve); server.kill() })
    rmSync(data, {recursive: true, force: true, maxRetries: 9, retryDelay: 200}) // a script it started may still write
}

// The real server answers, and one reply is changed on its way to the page.
async function faults({page, calls, see, check, press, go, fill, heading, agree, open}) {
    async function wrong(path, change, act) {
        const route = '**/api/' + path
        await page.route(route, async route => {
            const real = await route.fetch()
            const body = (await real.text()).trim().split('\n').map(line => JSON.parse(line))
            const changed = change(body)
            await route.fulfill({response: real, body: typeof changed === 'string' ? changed : changed.map(line => JSON.stringify(line)).join('\n') + '\n'})
        })
        try { await act() } finally { await page.unroute(route) }
    }
    const state = change => ([body]) => [{...body, ...change}]

    for (const [key, help] of [['missing', 'Add your key.'], ['rejected', 'The Portal rejected this key.'], ['unreachable', 'Cannot reach the Portal.']])
        await wrong('state', state({key, key_help: help}), async () => { await open(); await see(help); await check() })
    await wrong('state', state({busy: true}), async () => { await open(); await heading('A job is running'); await check() })
    await open()
    await wrong('servers', lines => lines.slice(-1), async () => {
        await open()
        await see(/None of your lab servers can answer now/)
        await fill('Customer or call name', 'Søren & Co')
        await see('It will be called sample-s-ren-co.')
        await fill('Customer or call name', 'A very long customer name that goes on')
        await agree('Build demo')
        await see('Not ready to show.')
        await see(/Choose a host with DNS/)
        assert.equal(await page.getByText('Ready to show.', {exact: true}).count(), 0, 'no proof without a host')
        assert.equal(await page.locator('.walk .number').count(), 4, 'no server, no live answer')
    })
    await wrong('state', state({practice: false, account: 'Sample account'}), async () => {
        await open()
        const links = page.getByRole('link', {name: /^Open in Portal/})
        assert.equal(await links.count(), 4)
        for (const node of await links.all()) assert.match(await node.getAttribute('href'), /^https:\/\/csp\.infoblox\.com\/#\/(perspective\/ipam|dns\/views)\//)
        await check()
    })
    const partial = status => lines => lines.map(line => line.job === 'demo' ? {...line, state: status} : line)
    await wrong('history', partial('building'), async () => {
        await open()
        await see(/The build stopped part way/)
        assert.equal(await page.getByText('Ready to show.').count(), 0)
        await check()
    })
    await wrong('history', partial('clearing'), async () => { await open(); await see(/Undo stopped part way/); await check() })
    await wrong('history', lines => [...lines.slice(0, -1), {...lines.at(-1), text: 'Some run records could not be read.'}],
        async () => { await open(); await see('Some run records could not be read.') })
    await wrong('check', lines => [{step: 'block', state: 'fail', text: 'The address block changed.'}, {...lines.at(-1), ok: false, ready: false}],
        async () => { await open(); await see('Not ready to show.'); await see(/The address block changed/); await check() })
    await wrong('check', lines => [...lines.slice(0, -1), {...lines.at(-1), ok: false, ready: false, unconfirmed: [{text: 'DNS zone', mark: 'mark-1'}]}], async () => {
        await open()
        await see(/If you checked that DNS zone was never made/)
        await press(/^It was never made/)
        await see(/no unconfirmed object/)
        assert.equal(calls.at(-1).forget, 'mark-1')
        assert.equal(calls.at(-1).dry_run, true)
    })
    await open()
    await press('Undo this demo')
    await see(/things will be removed/)
    await wrong('clear', lines => JSON.stringify(lines[0]) + '\n', async () => {
        await press('Undo this demo')
        await heading('This stopped part way')
        await see(/connection stopped/)
        await check()
    })
    await go('See Undo')
    await see('Nothing to undo.')

    // Without a demo the same forms work, starting empty.
    await go('Changes')
    await go('Add a DNS name')
    assert.equal(await page.getByLabel('Zone', {exact: true}).inputValue(), '')
    await go('Add many at once')
    await page.getByLabel('Or pick a CSV file').setInputFiles({name: 'my names.csv', mimeType: 'text/csv',
        buffer: Buffer.from('kind,where,name,type,value\nrecord,example.com,desk,A,192.0.2.12\nreserve,practice,printer,,192.0.2.18\n')})
    await press('See the plan')
    await see('2 things will be added.')
    await press('Cancel')
    await heading('Add many at once')
    assert.equal(await page.getByLabel('Or pick a CSV file').evaluate(node => node.files[0].name), 'my names.csv', 'Cancel keeps the file')
    await agree('Add all', '2 things will be added.')
    await see('Added 2 items.')
    await go('Reserve an IP')
    await fill('IP space', 'practice')
    await fill('Address', '192.0.2.19')
    await agree('Reserve address')
    await see(/^Added 192\.0\.2\.19/)
    await go('Add an address block')
    await fill('IP space', 'practice')
    await fill('Block and size', '198.51.100.0/24')
    await fill('Name', 'branch')
    await agree('Add block')
    await see(/^Added 198\.51\.100\.0\/24/)
    await go(/^Your initials/)
    await see(/Undo it first/)
    await go('See Undo')
    for (let left = 3; left; left--) {
        assert.equal(await page.locator('tbody tr').count(), left)
        await press(/^Undo: /)
        await page.locator('.big').waitFor()
        await press('Undo')
        await see(/^Undone: /)
    }
    await go(/^Your initials/)
    await fill('Initials', 'other')
    await press('Save')
    await heading('Build a host')
    await check()
}

// Two demos and work for neither. Undoing one leaves the rest. Then what Back, a second tab and a deleted zone do.
async function mixed({page, see, press, go, fill, heading, agree, idle, open}) {
    for (const name of ['First', 'Second']) {
        await open()
        if (name === 'Second') await go('New demo')
        await fill('Customer or call name', name)
        await agree('Build demo')
        await see('Ready to show.')
    }
    assert.deepEqual(await page.locator('header nav a').allInnerTexts(), ['Hosts', 'Demos', 'Changes', 'Undo'])
    // A change belongs to a demo only when the person came from it, or chose it.
    const demo = () => page.locator('select[name=call]').evaluate(node => node.selectedOptions[0].text)
    await go('Copy a zone')
    assert.equal(await demo(), 'second', 'from the demo itself')
    await go('Hosts')
    await go('Move DHCP here: sample-254')
    const to = () => page.locator('select[name=to]').evaluate(node => node.selectedOptions[0].text)
    assert.deepEqual([await demo(), await to()], ['No demo', 'sample-254'])
    await page.locator('select[name=call]').selectOption({label: 'first'})
    await idle()
    assert.deepEqual([await demo(), await to()], ['first', 'sample-254'], 'choosing a demo keeps the host')
    const byHand = await page.locator('select[name=to]').evaluate(node => [...node.options].find(row => row.value && row.text !== 'sample-254').text)
    await page.locator('select[name=to]').selectOption({label: byHand})
    await page.locator('select[name=call]').selectOption({label: 'second'})
    await idle()
    assert.deepEqual([await demo(), await to()], ['second', byHand], 'and a host picked by hand')
    await page.locator('select[name=call]').selectOption({label: 'first'})
    await idle()
    assert.equal(await to(), byHand)
    await page.reload()
    await idle()
    assert.equal(await demo(), 'first', 'the address remembers it')
    const address = page.url()
    await go('Add a DNS name')
    assert.match(await page.getByLabel('Zone', {exact: true}).inputValue(), /^first\./)
    await fill('Name', 'linked')
    await fill('Points to', '192.0.2.78')
    await press('See the plan')
    await see('1 thing will be added.')
    await press('Cancel')
    await heading('Add a DNS name')
    assert.equal(await demo(), 'first', 'Cancel keeps the demo')
    await page.goBack()
    await heading('Move DHCP')
    assert.equal(await demo(), 'first', 'so does Back')
    await go('Changes')
    assert.equal(await demo(), 'No demo', 'the tab starts without one')
    assert.deepEqual(await page.locator('.jobs > *').allInnerTexts(), ['DHCP', 'Move DHCP', 'DNS', 'Add a DNS name', 'Copy a zone', 'Addresses', 'Add a network',
        'Reserve an IP', 'Add an address block', 'Change a tag on many blocks', 'More', 'Add many at once', 'Save a block or allow list'])
    await go('Add a DNS name')
    assert.equal(await demo(), 'No demo')
    assert.equal(await page.getByLabel('Zone', {exact: true}).inputValue(), '')
    await fill('Zone', 'example.com')
    await fill('Name', 'alone')
    await fill('Points to', '192.0.2.77')
    await page.locator('.skip').evaluate(node => node.click())
    await heading('Add a DNS name')

    // A second tab spends the plan. The form comes back as it was, and nothing was sent.
    await press('See the plan')
    await see('1 thing will be added.')
    const other = await browser.newPage()
    await other.goto(url)
    await other.locator('main:not([inert]) h1').waitFor()
    await other.close()
    await press('Add name')
    await see('The plan is no longer fresh. See the plan again.')
    assert.equal(await page.getByLabel('Name', {exact: true}).inputValue(), 'alone')
    await press('See the plan')
    await see('1 thing will be added.')
    await page.goBack()
    await heading('Add a DNS name')
    await press('See the plan')
    await see('1 thing will be added.')
    await page.getByRole('button', {name: 'Add name'}).evaluate(node => { node.click(); node.click() })
    await see(/^Added alone\.example\.com/)

    await go('Undo')
    await see('Not part of a demo')
    await press('Undo this demo')       // the newest is first
    await press('Undo this demo')
    await heading('Nothing of yours is left for second')
    await see(/Still there from other work: 2 jobs/)
    await page.goto(address.replace(/first-[^/]*/, 'second-gone'))
    await idle()
    assert.equal(await demo(), 'No demo', 'a demo that is gone gets nothing')
    await go('Demos')
    await heading('first')
    await see('Ready to show.')

    await go('Copy a zone')
    await fill('Name of the copy', 'copy.example.org')
    await agree('Copy zone')
    await heading('A copy of a zone')
    await go(/^Old zone…/)
    await page.locator('select[name=action]').selectOption('delete')
    await press('See the plan')
    await see(/restore it in the Portal, under System > Recycle Bin, for up to 30 days/)
    const act = page.getByRole('button', {name: 'Delete it'})
    for (const word of ['disable', 'Delete']) {
        await page.getByLabel('Type delete to go ahead').fill(word)
        assert(await act.isDisabled())
    }
    await page.getByLabel('Type delete to go ahead').fill('delete')
    await press('Delete it')
    await see(/was deleted\. To get it back, open System > Recycle Bin/)
    await see(/we deleted the old one/)
    assert.equal(await page.getByRole('link', {name: /^Old zone…/}).count(), 0)
    await see('Not ready to show.')
    await press('Undo this demo')
    await press('Undo this demo')
    await heading('Nothing of yours is left for first')
    await go('Undo')
    await press(/^Undo: A record alone/)
    await press('Undo')
    await see('Nothing to undo.')
}

// What a real Proxmox can do to a person: not there yet, no answer, a build that stops, a machine that is gone.
async function hostFaults({page, idle, fill, see, check, press, go, heading, open}) {
    const answer = async (path, change, act) => {
        const route = '**/api/' + path
        await page.route(route, async route => {
            const real = await route.fetch()
            await route.fulfill({response: real, body: JSON.stringify(change(await real.json()))})
        })
        try { await open(); await act() } finally { await page.unroute(route) }
    }
    const setup = change => body => ({...body, setup: {...body.setup, ...change}})
    await answer('hosts', setup({ready: false, address: '', missing: ['Save the join token.']}), async () => {
        await see(/^Proxmox is not set up yet/)
        await see('Save the join token.')
        assert.equal(await page.getByRole('button', {name: 'Build host'}).count(), 0)
        await check()
        await go('Set up Proxmox')
        await heading('Proxmox settings')
        await check()
        await page.goBack()
        await go('Demos')
        await go('New branch office')
        await heading('New branch office')
        await see(/^Proxmox is not set up yet/)
        assert.equal(await page.getByRole('button', {name: 'Build branch office'}).count(), 0)
        await check()
        await go('Build a demo')
        await heading('Prepare a customer demo')
    })
    // Proxmox was installed again: only the right fingerprint is taken. A new address: a person says it is the same machine.
    await open()
    await go('Proxmox settings')
    await page.locator('summary', {hasText: 'Proxmox was installed again'}).click()
    await fill('Its new fingerprint, starting with SHA256', 'SHA256:' + 'A'.repeat(43))
    await press('Save and check')
    await see(/^That is not the fingerprint/)
    await idle()
    assert.equal(await page.evaluate(() => document.activeElement.name), 'fingerprint')
    await fill('Its new fingerprint, starting with SHA256', '')
    await fill('Proxmox address', 'other-lab')
    await press('Save and check')
    await heading('Is this your Proxmox?')
    await see('other-lab answers with this fingerprint:')
    await press('Cancel')
    await go('Hosts')
    await see(/^Proxmox is not set up yet/)
    await go('Set up Proxmox')
    await press('Save and check')
    await heading('Is this your Proxmox?', {timeout: 60000})
    await press('Yes, it is the same')
    await see(/^Saved\. Proxmox answers/, {timeout: 60000})
    await answer('host-settings', body => ({...body, problem: 'Cannot reach Proxmox. Check its address and your VPN.'}), async () => {
        await go('Proxmox settings')
        await press('Save and check')
        await see(/^Saved, but hosts cannot be built yet\. Cannot reach Proxmox/)
        await check()
    })
    await answer('host-list', () => ({hosts: [], next: '', problem: 'Cannot reach Proxmox. Check its address and your VPN.'}), async () => {
        await see(/^Cannot reach Proxmox/)
        assert.equal(await page.getByText('You have no hosts yet.').count(), 0)
        await check()
        await go('Demos')
        await go('New branch office')
        await see(/^Cannot reach Proxmox/)
        await check()
    })
    await answer('host-list', body => ({...body, hosts: [{vmid: '', name: 'sample-9', on: true, state: 'online', ip: '192.0.2.9', services: [], built: false},
        {vmid: '260', name: 'sample-other', on: true, state: '', ip: '', services: [], built: false}]}), async () => {
        await see('Not on Proxmox')
        await see('The Portal does not see it')
        await see('Built outside Proxblox')
        assert.equal(await page.getByRole('button', {name: /^(Remove|Turn on)/}).count(), 0, 'nothing to press on a machine Proxblox did not build')
        await check()
    })
    // Many services at once: they wrap, the name and the address do not.
    const busy = {vmid: '214', name: 'sample-datacenter-214', on: true, state: 'online', ip: '198.51.100.212', built: true, services: ['dns', 'dhcp', 'ntp', 'anycast', 'cdc', 'msad', 'dfp', 'authn']}
    await answer('host-list', body => ({...body, hosts: [busy, {...busy, vmid: '215', name: 'sample-215', services: ['orpheus']}, {...busy, vmid: '216', name: 'sample-' + 'long'.repeat(14)},
        {...busy, vmid: '217', name: 'sample-217', built: false, on: false, state: '', services: ['dns', 'dhcp']}]}), async () => {
        await see('NIOS Grid Connector')
        await see(/MS AD Sync/)
        const wide = page.viewportSize()
        for (const width of wide.width > 1000 ? [1440, 1280, 1279, 1024, 901] : [wide.width]) {
            await page.setViewportSize({...wide, width})
            await check()
            if (width > 900) assert.deepEqual(await page.locator('.mine table').evaluate(table => [...table.tHead.rows[0].cells, ...[table.tBodies[0].rows[0], table.tBodies[0].rows[1]].flatMap(row => [row.cells[0].firstChild, row.cells[3].firstChild, ...row.querySelectorAll('.quiet')])]
                .filter(node => { const range = document.createRange(); range.selectNodeContents(node); return new Set([...range.getClientRects()].map(box => Math.round(box.top))).size > 1 }).map(node => node.textContent)), [], 'on two lines at ' + width)
        }
        await page.setViewportSize(wide)
    })
    const job = {id: 'a1', kind: 'build', state: 'failed', vmid: '254', name: 'sample-254', services: ['dns'], text: 'Proxmox has no room left on that storage.', asked: 1, ended: 2}
    await answer('hosts', body => ({...body, jobs: [{...job, times: [[1, 13], [13, 0]]}]}), async () => {
        await heading('sample-254 is not finished')
        await see('Proxmox has no room left on that storage.')
        assert.equal(await page.locator('.steps .stopped').innerText(), 'Copy the disk')
        await check()
        await press('Try again: sample-254')
        await see('That job is no longer in the list.')
        await press('Remove: sample-254')
        await heading('Remove sample-254?', {timeout: 60000})
    })
    await answer('hosts', body => ({...body, jobs: [{...job, built: true, text: 'One step is left.', times: [[1, 2], [2, 3], [3, 4], [4, 5], [5, 6]]}]}), async () => {
        await heading('sample-254 is built, with one step left')
        await page.locator('tbody tr', {hasText: 'sample-254'}).waitFor({timeout: 60000})
        assert.equal(await page.locator('.steps .past').count(), 5)
        await page.getByRole('button', {name: 'Try again: sample-254'}).waitFor()
        await check()
    })
    await answer('hosts', body => ({...body, jobs: [{...job, state: 'running', text: '', times: [[body.now - 900, body.now - 880], [body.now - 880, body.now - 800], [body.now - 800, 0]]},
        {...job, id: 'a2', state: 'queued', name: '', vmid: '', text: '', times: []}]}), async () => {
        await see('13 min so far')
        await see(/^This step takes longer than usual/)
        await heading('A new host waits for its turn')
        await check()
    })
    await answer('hosts', body => ({...body, usual: [4, 39, 209, 1, 470], jobs: [{...job, state: 'running', text: '', times: [[body.now - 900, body.now - 890], [body.now - 890, body.now - 800], [body.now - 800, body.now - 560], [body.now - 560, body.now - 559], [body.now - 559, 0]]}]}), async () => {
        await see('A new server updates itself first. You can close this page.')
        await see('9 min so far')
        await check()
    })
}

async function lesson({page, go, fill, agree, see, press, heading, check, idle}) {
    await page.getByRole('link', {name: 'Move DHCP here: sample-254'}).waitFor()
    const path = data + '/practice/machines.json'
    const state = JSON.parse(readFileSync(path))
    for (const n of [255, 256]) state.machines.push({...state.machines[2], id: n, name: 'sample-' + n,
        portal: 'sample-' + n, ip: '192.0.2.' + (n - 220)})
    writeFileSync(path, JSON.stringify(state))
    await go('Demos')
    await heading('Prepare a customer demo')
    await fill('Customer or call name', 'Relay')
    await agree('Build demo')
    await heading('The site')
    const route = '**/api/lesson'
    await page.route(route, async req => {
        const response = await req.fetch()
        const rows = (await response.text()).trim().split('\n')
        await req.fulfill({response, body: [rows[0], rows.at(-1)].join('\n') + '\n'})
    }, {times: 1})
    await press('Move DHCP')
    await see(/Build another host with DHCP/)
    await press('Move DHCP')
    await page.getByLabel('Start on').selectOption('sample-255')
    await page.getByLabel('Move to').selectOption('sample-256')
    await press('See the plan')
    await heading('Check the practice network')
    await page.keyboard.press('Escape')
    await heading('The site')
    await press('Move DHCP')
    assert.equal(await page.getByLabel('Start on').inputValue(), 'sample-255')
    assert.equal(await page.getByLabel('Move to').inputValue(), 'sample-256')
    await agree('Prepare network')
    await see('DHCP is running. No device was tested.')
    await press('Move DHCP: to sample-256')
    await heading('Check before you move')
    await page.locator('header b').click()
    await heading('The site')
    await press('Move DHCP: to sample-256')
    await press('Move DHCP')
    await see('Network on sample-255, range on sample-255')
    await see('Network and range on sample-256 with DHCP running')
    await check()
    await page.reload()
    await heading('The site')
    await idle()
    assert.equal(await page.getByText('Before', {exact: true}).count(), 0)
    for (const fault of ['stale', 'missing']) {
        await page.route(route, async req => {
            const response = await req.fetch()
            const rows = (await response.text()).trim().split('\n').map(row => JSON.parse(row))
            if (fault === 'stale') rows.at(-1).attempt = '0'.repeat(32)
            else rows.splice(1, 1)
            await req.fulfill({response, body: rows.map(row => JSON.stringify(row)).join('\n') + '\n'})
        }, {times: 1})
        await press('Check again')
        await see(/DHCP not confirmed/)
        assert.equal(await page.getByRole('button', {name: /^Move back/}).count(), 0)
        assert.equal(await page.getByText('After', {exact: true}).count(), 0)
    }
    await press('Check again')
    await press('Move back: to sample-255')
    await press('Move back')
    await see('Network and range on sample-255 with DHCP running')
    await press('Undo this demo')
    await see('10 things will be removed.')
    await press('Undo this demo')
    await heading('Nothing of yours is left for relay')
    await check()
}
