// node hub-app/tests/practice.mjs URL [screenshot.png]   One whole call on a container started fresh with HUB_DEMO=1.
import {hands, playwright, wholeCall} from './call.mjs'

const [, , url, picture] = process.argv
const browser = await playwright.chromium.launch()
const page = await browser.newPage({viewport: {width: 1440, height: 900}, reducedMotion: 'reduce'})
try {
    const hand = hands(page)
    await page.goto(url)
    await wholeCall(hand, {picture})
    console.log('The whole call works and leaves nothing')
} catch (error) {
    console.log(await page.locator('body').innerText())
    throw error
} finally {
    await browser.close()
}
