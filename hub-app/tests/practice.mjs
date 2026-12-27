// node hub-app/tests/practice.mjs URL [screenshot.png]   One whole call on a container started fresh with HUB_DEMO=1.
import {begin, hands, playwright, wholeCall, wholeHost} from './call.mjs'

const [, , url, picture] = process.argv
const browser = await playwright.chromium.launch()
const page = await browser.newPage({viewport: {width: 1440, height: 900}, reducedMotion: 'reduce'})
try {
    const hand = hands(page)
    await page.goto(url)
    await begin(hand)
    await wholeCall(hand)
    await hand.go('Hosts')
    await wholeHost(hand, {picture})
    console.log('A whole call and a whole host work')
} catch (error) {
    console.log(await page.locator('body').innerText())
    throw error
} finally {
    await browser.close()
}
