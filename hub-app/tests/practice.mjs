// node hub-app/tests/practice.mjs URL [screenshot.png]   The real page on the real server, started fresh with HUB_DEMO=1.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {createRequire} from 'node:module'

const [, , url, picture] = process.argv
const root = execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim()
const {chromium} = createRequire(import.meta.url)(root + '/@playwright/test/node_modules/playwright')
const browser = await chromium.launch()
const page = await browser.newPage({viewport: {width: 1440, height: 900}, reducedMotion: 'reduce'})
page.setDefaultTimeout(20000)
const errors = []
page.on('console', m => { if (m.type() === 'error') errors.push(m.text()) })
page.on('pageerror', e => errors.push(e.message))
const press = name => page.getByRole('button', {name, exact: true}).click()
// Fields are locked while the page loads.
const fill = async (name, value) => {
    const field = page.locator('main:not([inert])').getByLabel(name, {exact: true})
    await field.fill(value)
    assert.equal(await field.inputValue(), value)
}
const see = text => page.getByText(text).first().waitFor()
async function confirm(button) {
    await page.locator('ul.items li').first().waitFor()
    console.log('  ' + (await page.locator('ul.items li').allTextContents()).join('\n  '))
    await press(button)
}
try {
    await page.goto(url)
    await fill('Name or initials', 'sample')
    await press('Save name')
    await see('Made-up data')
    await fill('Customer or call name', 'acme-bank')
    const server = page.getByLabel('Lab server')
    await page.locator('option[value="sample-251"]').waitFor({state: 'attached'})
    assert.equal(await page.locator('option[value="sample-253"]').evaluate(node => node.disabled), true)
    console.log('servers:', (await server.locator('option').allTextContents()).join(' | '))
    await server.selectOption('sample-251')
    await press('See the plan')
    await confirm('Build demo')
    await see('Ready to show.')
    assert.equal(await page.locator('.walk li').count(), 5)
    if (picture) await page.screenshot({path: picture})
    await press('Ask it now')
    await see('sample-251: answered')
    console.log('demo built, ready, live answer')

    await press('New demo')
    await fill('Customer or call name', 'acme-bank')
    await press('See the plan')
    await see(/already in this account/)
    console.log('same name refused before anything was made')
    await page.evaluate(() => {
        window.said = []
        const status = document.querySelector('[role=status]')
        new MutationObserver(() => window.said.push(status.textContent)).observe(status, {childList: true})
    })
    await fill('Customer or call name', 'other-bank')
    await press('See the plan')
    await page.locator('ul.items li').first().waitFor()
    assert.doesNotMatch(await page.locator('main').innerText(), /--/)
    assert.doesNotMatch((await page.evaluate(() => window.said)).join(), /--/)
    await press('Cancel')

    await press('Copy a DNS zone')
    await fill('Zone to copy', 'example.com')
    await fill('New zone name', 'copy.example.com')
    await press('See the plan')
    await confirm('Copy zone')
    await see('Zone copied.')
    await page.getByRole('button', {name: /^Clear: /}).first().click()
    await confirm('Clear changes')
    await see('Cleared.')
    console.log('zone copied and cleared')

    await press('Add many')
    await page.getByLabel('CSV file (up to 512 KB)').setInputFiles({name: 'names.csv', mimeType: 'text/csv', buffer: Buffer.from(
        'kind,where,name,type,value\nrecord,example.com,desk,A,192.0.2.12\nreserve,practice,printer,,192.0.2.18\n')})
    await press('See the plan')
    await confirm('Add items')
    await see('Items added.')
    await page.getByRole('button', {name: /^Clear: /}).first().click()
    await confirm('Clear changes')
    await see('Cleared.')
    console.log('two rows added and cleared')

    await press('Servers')
    await see('No DNS')
    await press('Demos')
    await see('Ready to show.')
    await press('Clear this demo')
    await confirm('Clear demo')
    await see('Cleared.')
    assert.deepEqual(errors, [])
    console.log('demo cleared, no page errors')
} catch (error) {
    console.log(await page.locator('body').innerText(), errors)
    throw error
} finally {
    await browser.close()
}
