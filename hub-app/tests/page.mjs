// node hub-app/tests/page.mjs [webkit|chromium WIDTH mouse|keyboard|faults|mixed]
// The page on its own practice server: one whole call, what goes wrong, or several demos. Without arguments, all of them, 4 at a time.
import assert from 'node:assert/strict'
import {execFile, spawn} from 'node:child_process'
import {existsSync, mkdtempSync, readdirSync, rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {fileURLToPath} from 'node:url'
import {hands, playwright, wholeCall} from './call.mjs'

const [, self, engine, width, how] = process.argv
if (!engine) {
    const jobs = ['webkit', 'chromium'].flatMap(engine => [1440, 1280, 390, 320].flatMap(width =>
        ({1440: ['mouse', 'keyboard', 'faults', 'mixed'], 390: ['mouse', 'keyboard', 'faults']}[width] || ['mouse']).map(how => [engine, width, how])))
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
http.serve_forever()`, app, data], {env: {...process.env, HUB_DEMO: '1'}, stdio: ['ignore', 'pipe', 'inherit']})
const url = 'http://127.0.0.1:' + String(await new Promise(resolve => server.stdout.once('data', resolve))).trim() + '/'

const options = {}
if (engine === 'webkit' && !existsSync(playwright.webkit.executablePath())) {
    const cache = process.env.HOME + '/Library/Caches/ms-playwright/'
    const installed = readdirSync(cache).filter(name => name.startsWith('webkit-')).sort().at(-1)
    options.executablePath = process.env.WEBKIT_PATH || cache + installed + '/pw_run.sh'
}
const browser = await playwright[engine].launch(options)
const page = await browser.newPage({viewport: {width: +width, height: +width > 1000 ? 900 : 844}, reducedMotion: 'reduce'})
try {
    const hand = hands(page, how === 'keyboard')
    await page.goto(url)
    const more = {faults, mixed}[how]
    if (more) {
        await hand.fill('Your initials', 'sample')
        await page.keyboard.press('Tab')
        await page.locator('option[value="sample-251"]').waitFor({state: 'attached'})
        await more({...hand, open: async () => { await page.goto('about:blank'); await page.goto(url); await hand.idle() }})
    } else await wholeCall(hand)
} catch (error) {
    console.log(await page.locator('body').innerText())
    throw error
} finally {
    await browser.close()
    server.kill()
    rmSync(data, {recursive: true, force: true})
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
        await see('Ready to show.')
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
    await see('Nothing to undo. Nothing you made here is left.')

    // Without a demo the same forms work, starting empty.
    await go('Make changes')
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
    await heading('Prepare a customer demo')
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
    await go('Make changes')
    await page.locator('select[name=call]').selectOption({label: 'No demo'})
    await idle()
    assert.equal(await page.locator('select[name=call]').inputValue(), '')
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
    await see('Nothing to undo. Nothing you made here is left.')
}
