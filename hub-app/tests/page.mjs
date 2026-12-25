// node hub-app/tests/page.mjs
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {createRequire} from 'node:module'
import {mkdir} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {mock} from './page_mock.mjs'

const root = execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim()
const {chromium, webkit} = createRequire(import.meta.url)(root + '/@playwright/test/node_modules/playwright')
const out = fileURLToPath(new URL('out/', import.meta.url))
await mkdir(out, {recursive: true})
const server = mock()
try {
    for (const engine of [chromium, webkit]) {
        const browser = await engine.launch()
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
    async function open(state) {
        const response = await page.goto('http://127.0.0.1:18090/?case=' + state)
        assert.equal(response.status(), 200)
        await page.getByRole('heading', {level: 1}).waitFor()
    }
    await open('')
    await page.getByText('Ready to show.').waitFor()
    assert.deepEqual(errors, [])
}
