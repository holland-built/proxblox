// node hub-app/tests/page.mjs
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {createRequire} from 'node:module'
import {existsSync, readdirSync} from 'node:fs'
import {mkdir} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {mock} from './page_mock.mjs'

const root = execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim()
const {chromium, webkit} = createRequire(import.meta.url)(root + '/@playwright/test/node_modules/playwright')
const out = fileURLToPath(new URL('out/', import.meta.url))
await mkdir(out, {recursive: true})
const server = mock()
try {
    for (const engine of [webkit, chromium]) {
        const options = {}
        if (engine === webkit && !existsSync(webkit.executablePath())) {
            const cache = process.env.HOME + '/Library/Caches/ms-playwright/'
            const installed = readdirSync(cache).filter(name => name.startsWith('webkit-')).sort().at(-1)
            options.executablePath = process.env.WEBKIT_PATH || cache + installed + '/pw_run.sh'
        }
        const browser = await engine.launch(options)
        try {
            for (const width of [1440, 390, 320]) for (const keyboard of [false, true]) {
                const viewport = {width, height: width === 1440 ? 900 : 844}
                const page = await browser.newPage({viewport, deviceScaleFactor: 2, reducedMotion: 'reduce'})
                console.log(engine.name(), width, keyboard ? 'keyboard' : 'mouse')
                await walk(page, keyboard)
                await page.close()
                console.log('passed')
            }
        } finally { await browser.close() }
    }
} finally { server.close() }

async function walk(page, keyboard) {
    const errors = []
    page.setDefaultTimeout(4000)
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()) })
    page.on('pageerror', e => errors.push(e.message))
    const calls = []
    page.on('request', req => {
        if (req.method() === 'POST') calls.push({path: new URL(req.url()).pathname, ...req.postDataJSON()})
    })
    const width = page.viewportSize().width
    const engine = page.context().browser().browserType().name()
    const text = value => page.getByText(value, {exact: typeof value === 'string'}).first()
    const control = name => page.getByRole('button', {name, exact: true})
    const field = name => page.getByLabel(name, {exact: true})
    async function check() {
        await page.locator('main:not([inert])').waitFor()
        assert.deepEqual(errors, [])
        const problems = await page.evaluate(() => {
            const result = []
            if (document.documentElement.scrollWidth > innerWidth) result.push('Sideways scroll')
            if (document.querySelector('header b').getClientRects().length > 1 || document.querySelector('header b').offsetHeight > 40) result.push('Name wraps')
            const rows = new Set([...document.querySelectorAll('nav button')].map(node => node.offsetTop)).size
            if (innerWidth >= 1280 && rows > 1) result.push('Menu wraps')
            for (const node of document.querySelectorAll('a,button,input,select,textarea')) {
                if (node.closest('[hidden]')) continue
                const {height, width} = node.getBoundingClientRect()
                if (width < 44 || height < 44) result.push(node.outerHTML)
                if (node.matches('input,select,textarea') && !node.labels.length) result.push('Unlabelled ' + node.name)
            }
            return result
        })
        assert.deepEqual(problems, [])
    }
    async function see(value) {
        await text(value).waitFor()
        await check()
    }
    async function tabTo(locator) {
        await locator.waitFor()
        for (let n = 0; n < 30; n++) {
            if (await locator.evaluate(node => node === document.activeElement)) {
                assert(await locator.evaluate(node => getComputedStyle(node).outlineStyle !== 'none'))
                return
            }
            await page.keyboard.press(engine === 'webkit' ? 'Alt+Tab' : 'Tab')
        }
        throw Error('Cannot tab to ' + locator)
    }
    async function activate(name) {
        await check()
        const locator = control(name)
        if (keyboard) {
            await tabTo(locator)
            await page.keyboard.press('Enter')
        } else await locator.click()
    }
    async function type(name, value) {
        const locator = field(name)
        if (keyboard) {
            await tabTo(locator)
            await page.keyboard.type(value)
        } else await locator.fill(value)
    }
    async function open(state) {
        const response = await page.goto('http://127.0.0.1:18090/?case=' + state)
        assert.equal(response.status(), 200)
        await page.getByRole('heading', {level: 1}).waitFor()
    }
    await page.clock.setFixedTime(new Date(2026, 0, 1, 9, 42))
    await open('')
    await see('Ready to show.')
    if (!keyboard && engine === 'chromium' && width !== 320) {
        await page.evaluate(() => document.fonts.ready)
        await page.screenshot({path: out + (width === 1440 ? 'desktop' : 'phone') + '.png', fullPage: true})
    }
    assert.equal(await page.locator('.walk li').count(), 5)
    const links = await page.getByRole('link', {name: /Open in Portal/}).evaluateAll(nodes => nodes.map(n => n.href))
    const uuid = '/00000000-0000-4000-8000-00000000000'
    assert.deepEqual(links, ['perspective/ipam/address_space/ipam/ip_space' + uuid + 1,
        'perspective/ipam/address_space/ipam/address_block' + uuid + 2, 'dns/views/object/dns/auth_zone' + uuid + 3,
        'dns/views/object/dns/auth_zone' + uuid + 3].map(path => 'https://csp.infoblox.com/#/' + path))
    await activate('Check again')
    await see('Ready to show.')
    await activate('Ask it now')
    await see(/server answered/)
    await activate('Other demos')
    await see('Your demos')
    await activate('Show: demo-site')
    await see('Ready to show.')
    await activate('Clear this demo')
    await see('Remove demo-site')
    assert.equal(calls.at(-1).dry_run, true)
    await activate('Cancel')
    await see('Ready to show.')
    await activate('Clear this demo')
    await see('Remove demo-site')
    await activate('Clear demo')
    await see('Cleared.')
    await see('New demo')
    assert(calls.some(call => call.dry_run === false && call.confirm))
    await open('no-key')
    await see(/Add your Infoblox Portal key/)
    await activate('Copy a DNS zone')
    await see('Zone to copy')
    await open('rejected')
    await see(/Portal rejected/)
    await open('offline')
    await see(/Portal is unreachable/)
    await open('no-owner')
    await type('Name or initials', 'lab')
    await activate('Save name')
    await see(/lab, SE Americas/)
    await open('busy')
    await see('A job is running')
    await open('practice')
    await see('Made-up data')
    assert.equal(await page.locator('main a').count(), 0)
    assert.equal(await page.locator('main button:disabled').count(), 4)
    await activate('Servers')
    await see('Made-up data')
    await see('error')
    await see('No DNS')
    await open('no-hosts')
    await activate('Servers')
    await see('No lab servers found.')
    await open('five')
    await activate('Other demos')
    await see('Your demos')
    assert.equal(await page.locator('tbody tr').count(), 5)
    await activate('Show: elm')
    await see('elm')
    await activate('Other demos')
    await activate('Clear: blue')
    await see('Remove blue')
    await activate('Clear demo')
    await see('Cleared.')
    await open('partial')
    await see(/Stopped part way/)
    assert.equal(await text('Ready to show.').count(), 0)
    await activate('Clear this demo')
    await see('Remove demo-site')
    await open('unreadable')
    await see('Run record cannot be read.')
    assert.equal(await text('Ready to show.').count(), 0)
    await activate('Other demos')
    await see('Your demos')
    await open('clearing')
    await see(/Clear stopped part way/)
    assert.equal(await text('Ready to show.').count(), 0)
    await open('changed')
    await see(/address block changed/)
    assert.equal(await text('Ready to show.').count(), 0)
    await open('unconfirmed')
    await activate('It was never made: DNS zone')
    await see('Drop the unconfirmed entry.')
    assert.equal(calls.at(-1).forget, 'mark-1')
    assert.equal(calls.at(-1).dry_run, true)
    await activate('It was never made')
    await see(/Entry forgotten/)
    assert(calls.some(call => call.forget && call.dry_run === false && call.confirm))
    await activate('Clear this demo')
    await see('Remove demo-site')
    await activate('Clear demo')
    await see('Cleared.')
    await open('no-server')
    await see('Ready to show.')
    assert.equal(await control('Ask it now').count(), 0)
    assert.equal(await page.locator('.walk li').count(), 4)
    for (const [state, answer] of [['dns-fail', /No answer from/], ['wrong', /Wrong answer/]]) {
        await open(state)
        await activate('Ask it now')
        await see(answer)
        await see('Ready to show.')
    }
    await open('long')
    await see('very-long-demonstration-site')
    await activate('New demo')
    await see('New demo')
    assert.equal(await page.getByRole('combobox', {name: 'Lab server'}).inputValue(), '')
    assert.equal(await page.locator('option:disabled').count(), 2)
    if (keyboard) {
        await tabTo(page.getByRole('combobox', {name: 'Lab server'}))
        await page.keyboard.press('d')
    } else await page.getByRole('combobox', {name: 'Lab server'}).selectOption('demo-250')
    await type('Customer or call name', 'new-call')
    await activate('See the plan')
    await see('IP space for new-call')
    assert.equal(calls.at(-1).server, 'demo-250')
    await activate('Cancel')
    assert.equal(await field('Customer or call name').inputValue(), 'new-call')
    await activate('See the plan')
    await see('IP space for new-call')
    await activate('Build demo')
    await see('new-call')
    await see('A live answer')
    await activate('Demos')
    await see('new-call')
    for (const mode of ['invalid', 'error', 'slow']) {
        await open('empty,' + mode)
        await type('Customer or call name', 'test-demo')
        await activate('See the plan')
        if (mode === 'invalid') {
            await see(/already in use/)
            assert.equal(await control('Build demo').count(), 0)
            continue
        }
        await see('IP space for test-demo')
        assert.equal(calls.at(-1).path, '/api/plan')
        await activate('Build demo')
        if (mode === 'error') {
            await see(/connection stopped/)
            await activate('Check past runs')
            await see('New demo')
        } else {
            await text('Making the first item…').waitFor()
            assert(await page.locator('main[inert]').count())
            await see('Ready to show.')
            assert.equal(await control('Ask it now').count(), 0)
        }
    }
    await activate('Copy a DNS zone')
    await type('Zone to copy', 'example.com')
    await type('New zone name', 'test.example.com')
    await activate('See the plan')
    await see('Copy to test.example.com')
    await activate('Copy zone')
    await see('Zone copied.')
    await activate('Clear: test.example.com')
    await see('Remove test.example.com')
    await activate('Clear changes')
    await see('Cleared.')
    await activate('Add many')
    await see('kind,where,name,type,value')
    await activate('See the plan')
    await see('Choose a CSV file first.')
    const chooser = page.waitForEvent('filechooser')
    const input = page.locator('input[type=file]')
    if (keyboard) {
        await tabTo(input)
        await page.keyboard.press('Enter')
    } else await input.click()
    const csv = 'kind,where,name,type,value\nrecord,example.com,www,A,192.0.2.1\n'
    await (await chooser).setFiles({name: 'names.csv', mimeType: 'text/csv', buffer: Buffer.from(csv)})
    await activate('See the plan')
    await see('Add from names.csv')
    assert(calls.some(call => call.text === csv))
    await activate('Add items')
    await see('Items added.')
    await activate('Clear: names.csv')
    await see('Remove names.csv')
    await activate('Clear changes')
    await see('Cleared.')
    await activate('Add one')
    await type('Zone', 'example.com')
    await type('Name', 'web')
    await type('Value', '192.0.2.12')
    await type('Ticket number (optional)', 'CHG-1')
    await activate('See the plan')
    await see('Add web')
    assert.equal(calls.at(-1).ticket, 'CHG-1')
    await activate('Add')
    await see('Added A record web.example.com → 192.0.2.12')
    await activate('Undo')
    await see('2026-01-01 09:42:00')
    await activate('Undo: web')
    await see('Remove web')
    const preview = calls.at(-1)
    assert.equal(preview.dry_run, true)
    await activate('Confirm undo')
    await see('Cleared.')
    assert(calls.some(c => c.run === preview.run && c.job === 'one' && c.confirm && c.dry_run === false))
    assert.equal(await control('Undo: web').count(), 0)
    await activate('Create a network')
    await type('IP space', 'practice')
    await type('Address with size', '198.51.100.0/24')
    await type('Name', 'branch')
    await activate('See the plan')
    await see('Add branch')
    await activate('Create network')
    await see('Created 198.51.100.0/24 in practice')
    await activate('Block websites')
    await type('List name', 'web')
    await type('Domains, one per line or comma-separated', 'www.example.com')
    await activate('See the plan')
    await see('Add web')
    await activate('Save list')
    await see('Saved demo-web')
    await activate('Compare a site')
    await type('IP space', 'practice')
    await activate('Compare')
    await see('Extra subnet 198.51.100.0/24.')
    assert.equal(calls.at(-1).path, '/api/compare')
    await activate('Demos')
    await see('Ready to show.')
}
