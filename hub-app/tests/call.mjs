// One whole customer call on the real page and the real server in practice mode. Used by page.mjs and practice.mjs.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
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
    const see = value => page.getByText(value, {exact: typeof value === 'string'}).first().waitFor()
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
                const {height, width, right} = node.getBoundingClientRect()
                if (width < 44 || height < 44) wrong.push('Too small: ' + node.outerHTML)
                if (right > innerWidth + 1) wrong.push('Cut off: ' + node.outerHTML)
                if (node.matches('input, select, textarea') && !node.labels.length) wrong.push('No label: ' + node.name)
            }
            return wrong
        }), [])
    }
    async function use(locator) {
        await locator.waitFor()
        if (!keyboard) return locator.click()
        for (let n = 0; n < 90; n++) {
            if (await locator.evaluate(node => node === document.activeElement)) {
                assert(await locator.evaluate(node => getComputedStyle(node).outlineStyle !== 'none'), 'No focus ring')
                return page.keyboard.press('Enter')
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
    const heading = name => page.getByRole('heading', {name, exact: true}).waitFor()
    // See the plan, read it, do it.
    async function agree(action, expected) {
        await press('See the plan')
        await page.locator('.big').waitFor()
        if (expected) await see(expected)
        await press(action)
    }
    return {page, errors, calls, idle, see, check, press, go, fill, heading, agree}
}

export async function wholeCall(hand, {picture} = {}) {
    const {page, calls, see, check, press, go, fill, heading, agree, idle} = hand
    const steps = async n => { await idle(); assert.equal(await page.locator('.walk .number').count(), n) }
    await heading('Prepare a customer demo')
    assert.equal(await page.locator('header nav a[data-off]').count(), 3)
    await fill('Your initials', 'sample')
    await page.keyboard.press('Tab')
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
