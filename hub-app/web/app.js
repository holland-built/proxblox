'use strict'

const find = selector => document.querySelector(selector)
const main = find('main')
const nav = find('nav')
const progress = find('[role=status]')
const problem = find('#problem')
const kept = new Map() // What was typed on each page, so Back never loses it.
// call: the open demo. known: the jobs that were done just before made was read.
let serverPicked, unreadable, state, made = [], known = [], call = sessionStorage.getItem('call'), working, again, focusAfter, said, quietNotes = localStorage.quietNotes === '1'

// ---- small parts ----
function element(tag, text = '', className = '') {
    const node = document.createElement(tag)
    node.append(...[text].flat())
    node.className = className
    return node
}

function button(label, action, style = 'quiet', detail = '') {
    const node = element('button', label, style)
    node.type = 'button'
    if (detail) node.setAttribute('aria-label', label + ': ' + detail)
    node.onclick = () => work(action)
    return node
}

function link(label, path, style = 'quiet', detail = '') {
    const node = element('a', label, style)
    node.href = '#/' + path
    if (detail) node.setAttribute('aria-label', label + ': ' + detail)
    return node
}

const group = (className, ...nodes) => element('div', nodes, className)
const where = () => state.practice ? 'practice data' : 'Portal'
const count = (n, one, many = one + 's') => n + ' ' + (n === 1 ? one : many)
const clock = date => date.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})
const slug = text => text.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').slice(0, 30).replace(/^-+|-+$/g, '')

function when(row) {
    const date = new Date(row.at * 1000)
    const today = date.toDateString() === new Date().toDateString()
    return (today ? 'Today' : date.toLocaleDateString([], {month: 'short', day: 'numeric'})) + ', ' + clock(date)
}

function items(texts, label) {
    const list = element('ul', texts.map(text => element('li', text)), 'items')
    if (texts.length <= 12) return list
    const fold = element('details')
    fold.append(element('summary', 'Show all ' + texts.length + (label ? ' ' + label : '')), list)
    return fold
}

function screen(title, ...beside) {
    const heading = element('h1', title)
    heading.tabIndex = -1
    focusAfter = heading
    document.title = title + ' · Proxblox'
    main.replaceChildren(group('top', heading, ...beside))
    if (said) main.append(said)
    said = null
}

function table(labels, data) {
    const table = element('table')
    const head = table.createTHead().insertRow()
    for (const label of labels) head.append(element('th', label))
    const body = table.createTBody()
    for (const fields of data) {
        const row = body.insertRow()
        for (const value of fields) row.insertCell().append(value || '—')
    }
    return table
}

// ---- one call at a time, because another request can invalidate a plan ----
async function work(action) {
    if (working) return
    working = main.inert = nav.inert = true
    clearProblem()
    progress.textContent = 'Loading…'
    focusAfter = null
    try {
        await action()
    } catch (error) {
        showProblem(error)
        if (!state || !main.childElementCount) main.replaceChildren(button('Try again', start, ''))
    } finally {
        working = main.inert = false
        nav.inert = !state?.owner
        progress.textContent = ''
        focusAfter?.focus({preventScroll: true})
        if (focusAfter?.matches('h1, #problem')) window.scrollTo(0, 0)
        else focusAfter?.scrollIntoView({block: 'nearest'})
        if (again) {
            again = false
            work(visit)
        }
    }
}

// Which field a message is about, for the ones the Portal check finds.
const ABOUT = [[/^Not on the server|is in more than one IP space/, 'subnet'], [/different IP space than/, 'to'], [/^DNS zone|the same zone/, 'where zone to_zone'], [/IP space/, 'where space'], [/already there|in no network/, 'value'],
    [/DHCP range/, 'range'], [/overlaps/, 'address'], [/not a valid|is not an? /, 'value'], [/another name|a name in a zone/, 'name']]

function showProblem(error) {
    const form = find('main form')
    const text = error.message
    const names = error.field || ABOUT.find(([pattern]) => pattern.test(text))?.[1] || ''
    const input = form && names.split(' ').map(name => form.elements[name]).map(node => node instanceof RadioNodeList ? node[0] : node).find(node => node?.closest)
    if (!input) {
        problem.textContent = text
        focusAfter = problem
        return
    }
    const note = element('p', text, 'bad wrong')
    note.id = 'wrong'
    ;(input.closest('fieldset') || input.closest('label')).after(note)
    input.setAttribute('aria-invalid', 'true')
    input.setAttribute('aria-errormessage', 'wrong')
    note.role = 'alert'
    const fold = input.closest('details')
    if (fold) fold.open = true
    focusAfter = input
}

function clearProblem() {
    problem.textContent = ''
    find('#wrong')?.remove()
    for (const node of main.querySelectorAll('[aria-invalid]')) {
        node.removeAttribute('aria-invalid')
        node.removeAttribute('aria-errormessage')
    }
}

async function request(path, body) {
    const response = await fetch('api/' + path, body && {
        method: 'POST', ...(path === 'check' ? {signal: AbortSignal.timeout(45000)} : {}), headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    })
    if (!response.ok) {
        const result = await response.json().catch(() => ({}))
        throw Object.assign(Error(result.error || 'Could not finish. Try again.'), {field: result.field, refused: true, status: response.status})
    }
    return response
}

async function json(path, body) {
    return (await request(path, body)).json()
}

// Lines may arrive in pieces. Never offer a second click after an incomplete plan.
async function lines(path, body = {}) {
    // A repeated check of the same run must not accept a previous response.
    const lesson = path === 'lesson' || body.job === 'lesson'
    if (path === 'check' || lesson && path !== 'start') body.attempt = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
    const response = await request(path, body)
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    const rows = []
    let pending = '', last
    try {
        while (true) {
            const {value, done} = await reader.read()
            const parts = (pending + (value || '')).split('\n')
            pending = done ? '' : parts.pop()
            for (const part of parts) {
                if (!part.trim()) continue
                const row = JSON.parse(part)
                if (last) throw Error()
                if (row.text) row.text = human(row.text)
                if (row.done) last = row
                else if (row.state !== 'start') rows.push(row)
                if (!lesson && row.text && row.step && row.state !== 'fail') progress.textContent = row.text
            }
            if (done) break
        }
        if (!last || (path === 'check' || lesson && last.ok) && (last.done !== true || last.attempt !== body.attempt)) throw Error()
    } catch {
        throw Error('The connection stopped. Look at Undo before you try again: part of it may be done.')
    }
    if (!last.ok && !(path === 'check' && last.demo)) {
        const faults = rows.filter(row => row.state === 'fail').map(row => row.text)
        throw Object.assign(Error(last.text || plain(faults) || 'Could not finish. Look at Undo before you try again.'), {rows, unconfirmed: last.unconfirmed})
    }
    return {...last, rows}
}

// The command line names its own commands. Here there are buttons.
const human = text => text.replace(/ Run clear again later\. Only if.*$/s, ' Try Undo again later.')
    .replace(/ Only if you know it never landed.*$/s, '')
    .replace(/run clear again\.$/, 'undo it again.').replace(/Run clear again in/, 'Undo it again in').replace(/ Run plan again\.$/, ' See the plan again.')
    .replace(/^These --subnet values are not on that source: (.*?)\. .*$/, 'Not on the server you move from: $1.')
    .replace(/ Say which with --space\./, ' Proxblox cannot tell which one you mean.').replace(/Choose fewer with --subnet.*$/, 'Name fewer under “Only these networks”.')
.replace(/ Run clear without --forget\./, ' Undo it again.')
    .replace(/[^.]*\.\/niosx.*$/s, '').trim()

// A single addition is one row to the command line. The person never saw a row.
function plain(faults) {
    if (faults.length === 2 && faults[0].startsWith('Row 1: ')) {
        const text = faults[0].slice(7)
        return text === 'it is already there.' ? 'This is already there. Change the name or the value.' :
            text.replace(/^value (.*) is not a valid (\w+) value/, '$1 is not a valid $2 value').replace(/^./, first => first.toUpperCase())
    }
    return faults.join(' ')
}

// ---- pages ----
const PAGES = {hosts, office: id => id ? office(id) : all(), 'new-office': office, 'office-check': run => show(run, false, true), old, proxmox, demos, all, new: newDemo, demo: run => show(run), change, 'old-zone': oldZone, undo, name: rename}

async function start() {
    state = await json('state')
    find('#practice').hidden = !state.practice
    find('#account').textContent = state.practice ? '' : state.account
    const owner = find('#owner')
    owner.hidden = !state.owner
    owner.textContent = state.owner
    owner.setAttribute('aria-label', 'Your initials: ' + state.owner + '. Change them')
    find('#notice').textContent = state.key === 'ok' ? '' : state.key_help
    for (const item of nav.children) item.toggleAttribute('data-off', !state.owner)
    await visit()
}

async function visit() {
    const [page = '', ...rest] = location.hash.slice(2).split('/')
    const name = state.owner && Object.hasOwn(PAGES, page) ? page : state.owner ? 'hosts' : 'name'
    const jobs = ['hosts', 'office', 'all', 'demos'].includes(name) ? (await json('hosts')).jobs : []
    known = jobs.filter(job => job.state === 'done').map(job => job.id)
    const watching = state.busy && jobs.some(job => (job.office || job.demo) && underway(job))
    // Reopening a script can race a check still draining on the server.
    // Wait for history to be available, then start a new check on this page.
    const reopening = state.busy && ['demo', 'office-check'].includes(name)
    if (watching || reopening) state.busy = false
    if (state.busy) {
        screen('A job is running')
        main.append(element('p', 'Wait for it to finish, then look again.'), button('Look again', start, ''))
        return
    }
    // The old zone is opened from Undo, from a demo or after a copy. It stays on that tab.
    if (name !== 'old-zone' || !nav.querySelector('[aria-current]')) light({office: 'demos', 'new-office': 'demos', 'office-check': 'demos', old: 'hosts', proxmox: 'hosts', demo: 'demos', new: 'demos', all: 'demos', 'old-zone': 'undo'}[name] || name)
    if (!watching || name !== 'hosts') await load(reopening ? 42 : 20)
    await PAGES[name](...rest)
}

function light(tab) {
    for (const item of nav.children) {
        if (item.hash === '#/' + tab) item.setAttribute('aria-current', 'page')
        else item.removeAttribute('aria-current')
    }
}

// Office and demo builds briefly lock the history during the final step.
async function whatWasMade(tries = 20) {
    for (; ; tries--) {
        try {
            return await lines('history')
        } catch (error) {
            if (error.status !== 409 || !tries) throw error
            await new Promise(resolve => setTimeout(resolve, 1000))
        }
    }
}

// Everything made here and not undone yet, newest first. Also feeds the pick lists.
async function load(tries) {
    if (!state.owner) {
        made = []
        return
    }
    const {rows, text} = await whatWasMade(tries)
    made = rows
    unreadable = text
    if (text) problem.textContent = text
    if (!demosMade().some(row => row.run === call)) call = demosMade()[0]?.run
    for (const [id, field] of [['zones', 'zone'], ['spaces', 'space']]) {
        const names = made.map(row => row.job === 'zone' && field === 'zone' ? row.what && row.text.split(',')[0] : row[field])
        find('#' + id).replaceChildren(...[...new Set(names.filter(Boolean))].map(name => new Option('', name)))
    }
}

const demosMade = () => made.filter(row => row.job === 'demo')
// An office that got ready while the page was open is only in the list of jobs.
const officesMade = () => {
    const rows = made.filter(row => row.job === 'office')
    const late = info.jobs.filter(job => job.office && job.state === 'done' && !known.includes(job.id)).map(job => ({what: job.office.name, server: job.name, zone: job.office.zone}))
    return [...late.filter(job => !rows.some(row => row.server === job.server && row.zone.toLowerCase() === job.zone.toLowerCase())), ...rows]
}
const linked = run => made.filter(row => row.job !== 'office' && row.call === run)
const during = run => linked(run).reverse()

function choose(run) {
    call = sessionStorage.call = run
}

function go(path, message) {
    said = message
    const to = '#/' + path
    if (location.hash === to) return visit()
    history.pushState(null, '', to)
    return visit()
}

// ---- hosts ----
const STEPS = ['Make the machine on Proxmox', 'Copy the disk', 'Join the Infoblox Portal', 'Give it its name']
const SIZE = [['cores', 'Processors', 64], ['memory', 'Memory in GB', 256], ['disk', 'Disk in GB', 2048]]
const took = seconds => seconds < 60 ? Math.max(1, Math.round(seconds)) + ' s' : Math.round(seconds / 60) + ' min'
const and = words => words.length > 1 ? words.slice(0, -1).join(', ') + ' and ' + words.at(-1) : words[0] || ''
const underway = job => ['queued', 'running'].includes(job.state)
let info, listed, timer, asked, sent = {}, servers = []

const names = services => services.map(id => info.names[id] || id)

async function hosts() {
    clearTimeout(timer)
    asked = ''
    info = await json('hosts')
    screen('Build a host')
    const {setup} = info
    const left = element('section', main.firstChild, 'left')
    left.append(element('p', 'A NIOS-X server on your Proxmox, joined to the Portal in 10 to 15 minutes.', 'soft'))
    const layout = group('two', left)
    main.append(layout)
    if (!setup.ready) return left.append(...noProxmox(setup))
    const suggest = buildChoices(left)
    const goes = element('p', ['Goes on ', element('b', setup.address), '. ', link('Proxmox settings', 'proxmox')], 'soft goes')
    left.append(goes)
    // The news line stays in place, so that a screen reader hears it change.
    const news = element('p', '', 'news ok')
    news.role = 'status'
    news.tabIndex = -1
    const jobs = element('div')
    const rows = element('div', element('p', 'Reading your hosts…', 'soft'))
    layout.append(group('building', news, jobs), group('mine', group('actions', element('h2', 'Your hosts'), link('Clear old hosts', 'old')), rows))
    // The list changes when a job ends, and when a new machine gets its number.
    const stage = () => info.jobs.map(job => job.vmid + underway(job)).join()
    let shape, seen = stage()

    function restore(container, active, fallback) {
        const same = container && [...container.querySelectorAll('a,button')].find(node =>
            node.textContent === active.textContent && node.getAttribute('aria-label') === active.getAttribute('aria-label'))
        const target = same || fallback
        target.focus({preventScroll: true})
    }
    function draw() {
        const now = JSON.stringify(info.jobs)
        if (now !== shape) {
            const active = document.activeElement
            const at = active.closest('[data-job]'), inNews = news.contains(active)
            jobs.replaceChildren(...info.jobs.filter(job => job.state !== 'done').map(jobBlock))
            const done = info.jobs.filter(job => job.state === 'done' && info.now - job.ended < 120).sort((a, b) => b.ended - a.ended)[0]
            news.textContent = !done ? '' : done.kind === 'build' ? done.name + ' is ready.' + (done.text ? ' ' + done.text : '') : done.name + (done.kind === 'remove' ? ' is removed.' : ' is on.')
            if (done?.office) {
                const office = made.find(row => row.job === 'office' && row.server === done.name && row.zone === done.office.zone)
                news.replaceChildren('Built. Check whether the ' + done.office.name + ' office is ready. ', office ? link('Open it', 'office-check/' + office.run) : link('All my demos', 'all'))
            }
            if (done?.demo && done.run && demosMade().some(row => row.run === done.run))
                news.replaceChildren('Built. Check whether the ' + done.demo.name + ' demo is ready. ', link('Open it', 'demo/' + done.run))
            if (done?.kind === 'remove') {
                news.replaceChildren(...info.jobs.filter(job => job.kind === 'remove' && job.state === 'done' && info.now - job.ended < 120)
                    .map(job => element('span', [element('span', job.name + ' is removed.'), button('Build it again', async () => {
                        kept.set('host', {name: job.name, services: job.services})
                        kept.set('purpose', 'host')
                        await hosts()
                        focusAfter = find('input[name=name]')
                    }, 'quiet', job.name)], 'actions')))
            }
            if (at) {
                const job = [...jobs.children].find(node => node.dataset.job === at.dataset.job)
                restore(job, active, job?.querySelector('h2') || news)
            } else if (inNews) restore(news, active, news)
            shape = now
        }
        for (const node of jobs.querySelectorAll('[data-job]')) clockOf(node, info.jobs.find(job => job.id === node.dataset.job))
    }
    async function list() {
        const result = await json('host-list')
        if (!rows.isConnected) return
        listed = result
        const building = info.jobs.filter(job => job.kind === 'build' && job.state !== 'done' && !job.built && !job.host_ready).map(job => job.vmid)
        const found = listed.hosts.filter(row => !row.vmid || !building.includes(row.vmid))
        const active = document.activeElement
        const host = rows.contains(active) && active.closest('tr')?.querySelector('b')?.textContent
        rows.replaceChildren(...(listed.problem ? [element('p', listed.problem, 'bad')] : []),
            ...(found.length ? [table(['Host', 'State', 'Services', 'Address', 'Used by', ''], found.map(hostRow))] : listed.problem ? [] : [element('p', 'You have no hosts yet.', 'soft')]),
            ...(found.length && !state.practice ? [element('p', 'In the Portal they are under Infrastructure > Hosts.', 'soft')] : []))
        if (host) restore([...rows.querySelectorAll('tr')].find(row => row.querySelector('b')?.textContent === host), active, news)
        suggest()
    }
    async function look() {
        if (!rows.isConnected) return
        try {
            const next = await json('hosts')
            if (!rows.isConnected) return
            const finished = next.jobs.filter(job => (job.demo || job.office) && job.state === 'done' && !known.includes(job.id))
            if (finished.length) {
                await load()
                if (!rows.isConnected) return
                for (const job of finished) {
                    known.push(job.id)
                    kept.delete('draft/' + job.id)
                }
                shape = null
            }
            info = next
            draw()
            if (seen !== (seen = stage()) || finished.length) list().catch(() => {})
        } catch { /* The server restarts, or the line is down. The next look tells. */ }
        timer = setTimeout(look, info.jobs.some(underway) ? 2000 : 10000)
    }
    draw()
    list().catch(error => rows.replaceChildren(element('p', error.message, 'bad')))
    timer = setTimeout(look, 2000)
}

const noProxmox = setup => [group('note', element('p', 'Proxmox is not set up yet, so no host can be built. Demos work without it.'), ...setup.missing.map(text => element('p', text))),
    link('Set up Proxmox', 'proxmox', 'link primary'), link('Build a demo', 'new', 'link')]

function buildChoices(left) {
    const choices = element('fieldset', element('legend', 'What is it for?'), 'purpose')
    const panel = element('div', '', 'build-form')
    left.append(choices, panel)
    const current = kept.get('purpose') || 'host'
    for (const [value, label, detail] of [
        ['host', 'Just a host', 'Nothing else is made.'],
        ['office', 'Branch office', 'Adds a network, DHCP and DNS names.'],
        ['demo', 'Customer demo', 'Adds sample data and a script for the call.']
    ]) {
        const radio = element('input')
        Object.assign(radio, {type: 'radio', name: 'purpose', value, checked: value === current})
        const hint = element('span', detail, 'soft')
        hint.id = 'purpose-' + value
        radio.setAttribute('aria-label', label)
        radio.setAttribute('aria-describedby', hint.id)
        choices.append(element('label', [radio, element('span', [label, hint])]))
    }
    // Only the fields below the radios change, so the arrow keys keep working.
    let suggest
    function pick(value) {
        kept.set('purpose', value)
        if (value === 'host') {
            const form = hostForm(panel)
            suggest = () => {
                const {name} = form.elements
                if (!listed?.next || kept.get('host')?.name !== undefined || document.activeElement === name && name.value) return
                name.value = name.dataset.next = state.owner + '-' + listed.next
            }
        } else suggest = combinedForm(panel, value)
        suggest()
    }
    choices.onchange = event => {
        clearProblem()
        pick(event.target.value)
    }
    pick(current)
    return () => suggest()
}

function combinedForm(panel, purpose) {
    const office = purpose === 'office'
    const key = 'build-' + purpose
    let options, shown, zone
    const form = makeForm(key, office ? [
        {name: 'name', label: 'Office name'},
        {name: 'network', label: 'Network'}
    ] : [
        {name: 'name', label: 'Customer or call name'},
        {name: 'region', label: 'Region', options: REGIONS}
    ], 'Build host and ' + purpose, async values => {
        if (office) return submitBuild('host-office', {...values, server: '', zone}, shown, key)
        const name = slug(values.name)
        if (name.length < 2) throw Object.assign(Error('Use at least 2 letters or digits.'), {field: 'name'})
        await submitBuild('host-build', {services: ['dns', 'dhcp'], demo: {name, region: values.region}}, shown, key)
    })
    const {name, network, region} = form.elements
    const more = office ? link('Change host or zone', 'new-office') : link('Use a host you have', 'new')
    more.onclick = () => {
        if (office) kept.set('office/', {name: name.value, network: network.value || undefined, server: ''})
        else {
            serverPicked = false
            kept.set('new', {name: name.value, region: region.value})
        }
    }
    const summary = element('span')
    const send = form.lastElementChild
    send.before(group('soft preview', summary, more))
    panel.replaceChildren(form)
    function describe() {
        shown = listed?.next ? state.owner + '-' + listed.next : ''
        const short = slug(name.value)
        zone = short && options ? short + '.' + options.parent : ''
        summary.replaceChildren('Builds ', element('b', shown || 'a new host'), ' with DNS and DHCP, and ',
            office ? 'the zone ' + (zone || '—') + '.' : (short ? state.owner + '-' + short : 'a demo') + ' in the Portal.')
        send.disabled = !shown || office && !options
    }
    if (office) {
        let typed = kept.get(key)?.network !== undefined
        network.oninput = () => { typed = true }
        form.addEventListener('input', () => {
            if (!typed) delete kept.get(key).network
        })
        json('office-options', {}).then(result => {
            options = result
            if (!typed) network.value = options.network
            describe()
        }).catch(error => form.append(element('p', error.message, 'bad')))
    }
    form.addEventListener('input', describe)
    return describe
}

async function submitBuild(path, body, shown, key) {
    // Pressed again because the answer got lost: the same build, not a second one.
    const same = JSON.stringify([path, body])
    if (sent.body !== same) sent = {body: same, id: Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, '0')).join('')}
    const job = await json(path, {...body, shown, request: sent.id})
    if (body.demo) kept.set('draft/' + job.id, kept.get(key))
    sent = {}
    listed = null
    kept.delete(key)
    if (key.startsWith('office/')) {
        history.pushState(null, '', '#/hosts')
        light('hosts')
    }
    await hosts()
    focusAfter = find('.building h2') || focusAfter
}

function officeRange(value) {
    const match = value.match(/^(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\/(1[6-9]|2[0-7])$/)
    if (!match) return
    const parts = match[1].split('.').map(Number)
    const base = parts.reduce((n, byte) => n * 256 + byte, 0)
    const size = 2 ** (32 - Number(match[2]))
    if (parts.some(n => n > 255) || base % size || parts.join('.') !== match[1]) return
    const ip = n => [24, 16, 8, 0].map(bits => (base + n) >>> bits & 255).join('.')
    const low = Math.floor(size * 100 / 256), high = Math.floor(size * 199 / 256)
    return [ip(low) + ' to ' + (size <= 256 ? '.' + ip(high).split('.').at(-1) : ip(high)), high - low + 1]
}

async function office(id) {
    clearTimeout(timer)
    info = await json('hosts')
    const {setup, jobs} = info
    const key = 'office/' + (id || '')
    const previous = id && jobs.find(job => job.id === id)
    const close = link('All my demos', 'all')
    close.id = 'close-office'
    screen('New branch office', close)
    const left = element('section', [main.firstChild, element('p', 'A host with its own network, DHCP and DNS, made in one go.', 'soft')], 'left')
    const layout = group('two', left)
    main.append(layout)
    if (!setup.ready) return left.append(...noProxmox(setup))
    if (id && !previous?.office) throw Error('That job is no longer listed. Start again from Demos.')
    const {hosts: available, next, problem} = await json('host-list')
    if (problem || !next) return left.append(element('p', problem || 'Your hosts could not be read. Try again.', 'bad'), link('Proxmox settings', 'proxmox'))
    const options = await json('office-options', {})
    const shown = state.owner + '-' + next
    if (previous && !kept.has(key)) kept.set(key, {...previous.office, server: previous.host_ready ? previous.name : '', typed: true})
    let typed = kept.get(key)?.typed
    const list = element('ul', '', 'office-list')
    list.setAttribute('aria-live', 'polite')
    const form = makeForm(key, [
        {name: 'name', label: 'Office name'},
        {name: 'server', label: 'Host', options: [['', 'Build a new one, ' + shown]], hint: 'Or pick one of yours that is on.'},
        {name: 'network', label: 'Network', value: options.network, hint: options.network ? 'Picked for you. Type another if you like.' : 'Such as 198.51.100.0/24.'},
        {name: 'zone', label: 'DNS zone'}], 'Build branch office', async values => {
        if (values.server === undefined) throw Object.assign(Error('Pick a host that is on and runs DNS and DHCP.'), {field: 'server'})
        await submitBuild('host-office', {...values, ...(id ? {replaces: id} : {})}, shown, key)
    })
    const {name, server, network, zone} = form.elements
    for (const host of available) {
        const missing = ['dns', 'dhcp'].filter(service => !host.services.includes(service))
        const reason = !host.on ? 'off' : host.state !== 'online' ? 'not online' : missing.length ? 'no ' + and(missing).toUpperCase() : ''
        const option = new Option(host.name + (reason ? ' (' + reason + ')' : ''), host.name)
        option.disabled = !!reason
        server.add(option)
    }
    server.value = kept.get(key)?.server || ''
    function describe(event) {
        if (event?.target === zone) typed = true
        const short = slug(name.value)
        if (!typed) zone.value = short ? short + '.' + options.parent : ''
        const host = server.value || shown
        const range = officeRange(network.value)
        const row = (label, value, detail, time = '') => element('li', [element('span', label),
            element('span', [element('b', value || '—', ['Network', 'DHCP'].includes(label) ? 'num' : ''), element('span', detail, 'soft')]),
            element('span', time, 'soft')])
        list.replaceChildren(
            row('Host', host, server.value ? 'Already on, runs DNS and DHCP' : 'New server on ' + setup.address + ', with DNS and DHCP', server.value ? '' : '10 to 15 min'),
            row('Network', network.value, name.value ? 'Named ' + name.value + ' office' : ''),
            row('DHCP', range?.[0], range ? range[1] + ' addresses, handed out by ' + host : 'Use the first address and a size from /16 to /27.'),
            row('DNS', zone.value, 'Answered by ' + host + ', with names for the router, the printer and the file server'))
        if (event) kept.set(key, {...kept.get(key), zone: zone.value, typed})
    }
    form.addEventListener('input', describe)
    describe()
    left.append(form)
    layout.append(group('mine office', element('h2', 'What you get'), list,
        element('p', 'The network, DHCP and DNS take a few seconds once the host is ready. Undo removes those three. The host stays until you remove it.', 'soft')))
}

function hostForm(panel) {
    const form = element('form')
    const old = kept.get('host') || {}
    const picked = old.services || ['dns', 'dhcp']
    const [label, hint] = control({name: 'name', label: 'Name', optional: true, hint: ' '}, old.name)
    const checks = group('checks'), extra = group('checks')
    for (const [id, text] of info.services) {
        const box = element('input')
        Object.assign(box, {type: 'checkbox', name: 'services', value: id, checked: picked.includes(id)})
        const row = ['dns', 'dhcp', 'ntp'].includes(id) ? checks : extra
        row.append(element('label', [box, text]))
    }
    const services = element('fieldset', [element('legend', 'Services'), checks])
    if (extra.childElementCount) {
        const more = element('details', [element('summary', 'More services', 'quiet'), extra])
        more.open = !!extra.querySelector(':checked')
        services.append(more)
    }
    const size = element('p')
    const typed = {...old.size}
    const fold = element('details', [element('summary', 'Change', 'quiet'), ...SIZE.flatMap(([name, text, high]) => {
        const nodes = control({name, label: text}, typed[name])
        Object.assign(nodes[0].lastElementChild, {type: 'number', min: info.sizes.default[name], max: high, inputMode: 'numeric'})
        return nodes
    })])
    fold.firstChild.setAttribute('aria-label', 'Change the size')
    form.append(label, hint, services, group('size', element('b', 'Size'), size, fold), element('button', 'Build host', 'primary'))
    form.noValidate = true
    function describe(event) {
        const input = event?.target
        if (input?.type === 'number') typed[input.name] = input.value
        const data = new FormData(form)
        const name = data.get('name').trim(), chosen = data.getAll('services')
        const alone = ['dgw', 'discovery'].find(id => chosen.includes(id))
        const defaults = info.sizes[alone || 'default']
        for (const [field] of SIZE) {
            const node = form.elements[field]
            if (typed[field] === undefined && input !== node) node.value = defaults[field]
            node.placeholder = defaults[field]
        }
        const {cores, memory, disk} = form.elements
        hint.textContent = !name || /-\d+$/.test(name) ? '' : 'To put a demo on it later, end the name with a number, such as ' + state.owner + '-' + (listed?.next || 250) + '.'
        size.textContent = (cores.value || defaults.cores) + ' processors, ' + (memory.value || defaults.memory) + ' GB memory, ' + (disk.value || defaults.disk) + ' GB disk'
        if (event) {
            kept.set('host', {name: name === (form.elements.name.dataset.next || '') ? undefined : name, services: chosen, size: typed})
            clearProblem()
        }
        if (alone && chosen.length > 1) showProblem(Object.assign(Error(names([alone])[0] + ' needs a host of its own. Untick it, or untick the others.'), {field: 'services'}))
    }
    form.oninput = describe
    form.onsubmit = event => {
        event.preventDefault()
        const data = new FormData(form)
        const next = form.elements.name.dataset.next || ''
        const name = data.get('name').trim() === next ? '' : data.get('name').trim()
        const size = Object.fromEntries(SIZE.map(([field]) => [field, data.get(field)]))
        work(() => submitBuild('host-build', {name, services: data.getAll('services'), ...size}, name ? '' : next, 'host'))
    }
    panel.replaceChildren(form)
    describe()
    return form
}

const jobAct = (label, path, job, style) => button(label, async () => {
    await json(path, {id: job.id})
    if (path === 'host-dismiss') kept.delete('draft/' + job.id)
    await hosts()
}, style, job.name || 'the new host')

async function changeDemo(job) {
    await json('host-dismiss', {id: job.id})
    const draft = kept.get('draft/' + job.id) || job.demo
    kept.delete('draft/' + job.id)
    if (job.host_ready) {
        serverPicked = true
        kept.set('new', {...draft, server: job.name, retry: true})
        return go('new')
    }
    kept.set('purpose', 'demo')
    kept.set('build-demo', draft)
    await hosts()
    focusAfter = find('input[name=name]')
}

function jobBlock(job) {
    const name = job.demo ? job.demo.name + ' demo' : job.office ? job.office.name + ' office' : job.name || 'A new host'
    const failed = job.state === 'failed', waits = job.state === 'queued'
    const title = element('h2', name + (failed ? {office: ' is not finished', build: job.built && !job.host_ready ? ' is built, with one step left' : ' is not finished', start: ' did not start', remove: ' is not removed'}[job.kind] :
        waits ? ' waits for its turn' : {office: ' is being built', build: ' is being built', start: ' is being turned on', remove: ' is being removed'}[job.kind]))
    title.tabIndex = -1
    const block = element('section', title)
    block.dataset.job = job.id
    if (failed) {
        const why = element('p', job.text, 'bad')
        why.role = 'alert'
        block.append(why)
    } else block.append(element('p', '', 'soft left-over'))
    if ((job.kind === 'build' || job.office) && !waits) {
        const at = job.times.findIndex(([, end]) => !end)
        const steps = job.kind === 'build' ? [...STEPS, 'Start ' + and(names(job.services))] : []
        if (job.office) steps.push('Network, DHCP and DNS')
        if (job.demo) steps.push('Demo site, DNS zone and names')
        block.append(element('ol', steps.map((text, n) =>
            element('li', [element('span', text), element('span', '', 'num')], job.times[n]?.[1] && n !== at ? 'past' : n === at ? failed ? 'stopped' : 'now' : '')), 'steps'))
    }
    if (failed) block.append(group('actions',
        job.recorded ? link('Undo', 'undo') : jobAct('Try again', 'host-again', job, ''),
        ...(job.office && !job.recorded && (job.host_ready || !job.vmid) ? [link('Correct office', 'office/' + job.id)] : []),
        ...(job.demo && !job.recorded && (job.host_ready || !job.vmid) ? [button('Change the demo', () => changeDemo(job))] : []),
        ...(job.kind !== 'start' && job.vmid && !job.host_ready ? [button('Remove', () => remove(job), 'quiet', name)] : []),
        ...(job.kind === 'build' && job.vmid && !job.host_ready ? [] : [jobAct('Close', 'host-dismiss', job, 'quiet')])))
    else if (waits && !job.times.length) block.append(jobAct('Cancel', 'host-dismiss', job, 'quiet'))
    return block
}

// Only the times change between two looks, so nothing a person is about to press moves.
function clockOf(block, job) {
    if ((job.kind === 'build' || job.office) && job.state !== 'queued') {
        let left = 0, late = ''
        block.querySelectorAll('.num').forEach((node, n) => {
            const [start, end] = job.times[n] || []
            const usual = job.kind === 'office' || n === 5 ? 10 : info.usual[n]
            if (end) node.textContent = took(end - start)
            else if (!start) left += usual
            else if (job.state === 'running') {
                const rest = usual - (info.now - start)
                late = rest >= 0 ? '' : n === STEPS.length ? 'A new server updates itself first.' : 'This step takes longer than usual.'
                left += Math.max(rest, 0)
                node.textContent = late ? took(info.now - start) + ' so far' : 'about ' + took(Math.max(rest, 5))
            }
        })
        const note = block.querySelector('.left-over')
        if (note) note.textContent = (late || (left < 60 ? 'Less than a minute left.' : 'About ' + count(Math.round(left / 60), 'minute') + ' left.')) + ' You can close this page.'
    } else if (job.state !== 'failed') block.querySelector('.left-over').textContent = job.state === 'queued' ? 'One host is worked on at a time. You can close this page.' : 'You can close this page.'
}

function hostRow(row) {
    const job = info.jobs.find(item => item.vmid && item.vmid === row.vmid && item.state !== 'done')
    const demos = demosMade().filter(item => item.server === row.name)
    const offices = officesMade().filter(item => item.server === row.name)
    const services = and(names(row.services)).replace(' and ', ', ')
    const online = row.on && row.state === 'online'
    const status = job && underway(job) ? {start: 'Turning on', remove: 'Being removed'}[job.kind] || 'Busy' : !row.vmid || row.gone ? 'Not on Proxmox' : row.on ? 'On' : 'Off'
    const offline = row.on && row.vmid && !online && !listed.problem ? [element('span', 'The Portal does not see it', 'soft')] : []
    const acts = [checkHost(row, services)]
    if (online && !state.practice) {
        const portal = element('a', 'Open in Portal', 'quiet')
        Object.assign(portal, {href: 'https://csp.infoblox.com/', target: '_blank', rel: 'noreferrer'})
        portal.setAttribute('aria-label', 'Open in Portal: ' + row.name)
        acts.push(portal)
    }
    // It has a state only when the Portal knows it.
    if (row.on && row.state && row.services.includes('dhcp') && !(job && underway(job))) acts.push(link('Move DHCP here', changePath('move', '', row.name), 'quiet', row.name))
    if (row.vmid && row.built && !(job && underway(job))) {
        if (!row.on && !row.gone) acts.push(button('Turn on', async () => {
            await json('host-start', {vmid: row.vmid})
            await hosts()
        }, 'quiet', row.name))
        acts.push(button('Remove', () => remove(row), 'quiet', row.name))
    }
    if (row.vmid && !row.built) acts.push(element('span', 'Built outside Proxblox', 'soft'))
    const build = online && row.services.includes('dns') && /-\d+$/.test(row.name) ? button('Build a demo', () => {
        serverPicked = true
        kept.set('new', {...kept.get('new'), server: row.name})
        return go('new')
    }, 'quiet', row.name) : ''
    return [element('b', row.name), group('', element('span', status, status === 'On' ? 'ok' : 'soft'), ...offline), services || ' ', element('span', row.on ? row.ip : '', 'num'),
        offices.length || demos.length ? group('uses', ...offices.map(item => link(item.what + ' office', item.run ? 'office-check/' + item.run : 'all')),
            ...demos.map(demo => link(demo.what + ' demo', 'demo/' + demo.run))) : build || ' ', group('actions', ...acts)]
}

async function remove(row) {
    const plan = await json('host-remove', {vmid: row.vmid})
    if (plan.gone) return go('hosts', element('p', plan.name + ' was already gone, so nothing was removed.', 'ok'))
    if (again) return
    await load()
    const offices = made.filter(item => item.job === 'office' && item.server === plan.name)
    const demo = made.find(item => item.job === 'demo' && item.server === plan.name)
    history.pushState(null, '', location.hash)
    screen('Remove ' + plan.name + '?')
    main.append(element('p', 'This cannot be undone. These go:', 'big'), items([
        ...(plan.machine ? ['The machine ' + plan.name + ' on Proxmox, with its disk' + (plan.on ? '. It is on now' : '')] : []),
        ...(plan.portal ? ['The host ' + plan.portal + ' in the Portal'] : []),
        ...(plan.services.length ? ['Its services: ' + and(plan.services)] : []),
        ...(plan.machine || plan.portal ? [] : ['What is left of it on Proxmox: its small start disk'])]))
    if (offices.length) main.append(element('p', 'This host serves ' + and(offices.map(row => row.what + ' office')) +
        '. The network, DHCP and DNS stay until you undo each office.', 'note'))
    if (plan.dhcp) main.append(element('p', 'It runs DHCP. Devices that get their address from it will lose it.', 'bad'))
    if (demo) main.append(element('p', 'Your demo ' + demo.what + ' asks this host for its live answer. The demo stays, without that answer.', 'note'))
    main.append(group('actions', button('Remove host', async () => {
        await json('host-remove', {vmid: row.vmid, confirm: plan.confirm})
        await go('hosts')
    }, 'primary'), button('Cancel', () => history.back())))
}

// ---- clear old hosts ----
async function old() {
    clearTimeout(timer)
    screen('Clear old hosts')
    const loading = element('p', 'Checking which hosts are unused…', 'soft')
    main.append(loading)
    let rows, used
    try {
        info = await json('hosts')
        const found = await json('host-old', {})
        rows = found.hosts
        used = found.used
    } catch (error) {
        loading.replaceWith(button('Try again', old))
        throw error
    }
    loading.remove()
    const chosen = new Map()
    const summary = element('span', '', 'soft')
    summary.role = 'status'
    const remove = button('Remove hosts', async () => {
        const hosts = [...chosen.values()].map(({vmid, confirm}) => ({vmid, confirm}))
        try {
            await json('host-clear', {hosts})
        } catch (error) {
            chosen.clear()
            draw()
            throw error
        }
        await go('hosts')
    }, 'primary')
    const area = group('old')
    main.append(area)

    function update() {
        const picked = [...chosen.values()]
        remove.textContent = picked.length ? 'Remove ' + count(picked.length, 'host') : 'Remove hosts'
        remove.disabled = !picked.length || picked.some(row => !row.confirm)
        summary.textContent = !picked.length ? '' : remove.disabled ? 'Checking what will be removed…' :
            and(picked.map(row => row.name)) + (picked.length === 1 ? ' goes' : ' go') + ' from Proxmox and the Portal.' +
            (picked.every(row => row.disk) ? ' That frees ' + picked.reduce((sum, row) => sum + row.disk, 0) + ' GB of disk.' : '')
    }

    function tick(row) {
        const box = element('input')
        box.type = 'checkbox'
        box.checked = chosen.has(row.vmid)
        box.setAttribute('aria-label', 'Remove ' + row.name)
        box.onchange = () => work(async () => {
            focusAfter = box
            chosen.delete(row.vmid)
            if (!box.checked) return update()
            if (chosen.size === 5) {
                box.checked = false
                throw Error('Choose up to five hosts at a time. Untick one to choose another.')
            }
            const {vmid, name} = row
            chosen.set(vmid, {...row, confirm: ''})
            update()
            try {
                const plan = await json('host-remove', {vmid, name, old: true})
                chosen.get(vmid).confirm = plan.confirm
            } catch (error) {
                box.checked = false
                chosen.delete(vmid)
                throw error
            } finally {
                update()
            }
        })
        return element('label', box, 'check')
    }

    function keep(row) {
        const {vmid, name} = row
        return button(row.kept ? 'Show it here again' : 'Keep it', async () => {
            await json('host-keep', {vmid, name, keep: !row.kept})
            chosen.delete(vmid)
            row.kept = !row.kept
            draw()
            focusAfter = find('.old summary') || find('h1')
        }, 'quiet', name)
    }

    function fields(row) {
        const actions = row.built ? button('Turn on', async () => {
            await json('host-start', {vmid: row.vmid})
            await go('hosts')
        }, 'quiet', row.name) : element('span', 'Built outside Proxblox. Remove it on Proxmox', 'soft')
        const date = new Date(row.last * 1000).toLocaleDateString('en-GB', {day: 'numeric', month: 'long'})
        return [row.built ? tick(row) : ' ', group('', element('b', row.name), element('span', names(row.services).join(', '), 'soft')),
            count(row.days, 'day'), date, group('actions', actions, keep(row))]
    }

    function draw() {
        const show = rows.filter(row => !row.kept)
        const hidden = rows.filter(row => row.kept)
        area.replaceChildren()
        if (show.length) {
            area.append(element('p', ['These are off, and no network, DNS zone or demo uses them. Tick the ones to remove. ',
                element('b', 'Removing cannot be undone.')], 'intro'),
                table(['', 'Host', 'Off for', 'Last on', ''], show.map(fields)), group('actions', remove, summary))
        } else area.append(element('p', 'No unused hosts. A host shows up here when it has been off for 7 days and nothing uses it.'))
        if (hidden.length) area.append(element('details', [element('summary', 'Kept: ' + hidden.length),
            ...hidden.map(row => group('actions', element('b', row.name), keep(row)))]))
        if (used.length) {
            const fold = element('details', [element('summary', 'Off, but still used: ' + used.length),
                ...used.map(row => element('p', [element('b', row.name), ' is in ' + and(row.uses.slice(0, 3)) + (row.uses.length > 3 ? ' and more' : '') +
                    '. Take it out there in the Portal first.']))])
            fold.open = !show.length
            area.append(fold)
        }
        update()
    }
    draw()
}

async function proxmox() {
    const {setup} = await json('hosts')
    screen('Proxmox settings')
    main.append(element('p', 'Where new hosts go. Nothing on Proxmox changes when you save.', 'intro'))
    if (setup.missing.length) main.append(group('note', ...setup.missing.map(text => element('p', text))))
    const form = makeForm('proxmox', [
        {name: 'proxmox', label: 'Proxmox address', value: setup.address, hint: 'A name or an IP address, such as pve.example.com.'},
        {name: 'user', label: 'Login', value: setup.user || 'root', hint: 'It must be root, or be able to use sudo without a password.'},
        {name: 'pool', label: 'Storage for disks', value: setup.pool || 'local-zfs', hint: 'As it is called in Proxmox, such as local-zfs or local-lvm.'},
        {name: 'bridge', label: 'Network bridge', value: setup.bridge || 'vmbr0', hint: 'New hosts get their address there, so its network needs DHCP.'}], 'Save and check', async values => {
        const {problem, confirm} = await json('host-settings', values)
        kept.delete('proxmox')
        listed = null
        if (again) return
        if (confirm) return sameProxmox(values, confirm)
        if (problem) throw Error('Saved, but hosts cannot be built yet. ' + problem)
        await go('hosts', element('p', 'Saved. ' + (setup.missing.length ? '' : 'Proxmox answers and is ready.'), 'ok'))
    })
    if (setup.fingerprint) form.lastChild.before(element('details', [element('summary', 'Proxmox was installed again', 'quiet'),
        ...control({name: 'fingerprint', label: 'Its new fingerprint, starting with SHA256', optional: true}), howToSee()]))
    main.append(form, element('p', ['Hosts are named after you: ', element('b', state.owner + '-'), '. ', link('Change your initials', 'name')], 'soft'))
}

const howToSee = () => element('p', ['To see it on Proxmox, open Proxmox in your browser, choose the server, then Shell, and type ',
    element('code', 'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub')], 'soft')

// The first time, a person says that the machine that answers is really their Proxmox.
function sameProxmox(values, fingerprint) {
    history.pushState(null, '', location.hash)
    screen('Is this your Proxmox?')
    main.append(element('p', values.proxmox + ' answers with this fingerprint:', 'big'), element('p', [element('code', fingerprint)]),
        howToSee(), element('p', 'If Proxmox shows another one, something else answers at that address. Do not go on.', 'note'),
        group('actions', button('Yes, it is the same', async () => {
            const {problem, missing} = await json('host-settings', {...values, fingerprint})
            if (problem) throw Error('Saved, but hosts cannot be built yet. ' + problem)
            await go('hosts', element('p', 'Saved. ' + (missing.length ? '' : 'Proxmox answers and is ready.'), 'ok'))
        }, 'primary'), button('Cancel', () => history.back())))
}

function demos() { return all(true) }

async function all(openCurrent = false) {
    clearTimeout(timer)
    info = await json('hosts')
    if (officesMade().some(row => !row.run)) await load() // An office finished after history was read.
    const rows = demosMade(), offices = made.filter(row => row.job === 'office')
    const coming = info.jobs.filter(job => job.office && (underway(job) || job.state === 'failed' && !job.recorded))
    if (openCurrent && !offices.length && !coming.length && !unreadable) {
        if (!rows.length) return newDemo()
        if (state.key === 'ok') return show(call || rows[0].run)
    }
    screen('All my demos', group('right', link('New branch office', 'new-office', 'link'), link('New demo', 'new', 'link primary')))
    if (!info.setup.ready && offices.length) main.append(...noProxmox(info.setup))
    if (!rows.length && !offices.length && !coming.length && !unreadable) main.append(element('p', 'You have no demos.'))
    const status = row => row.state === 'built' ? 'Built' : row.state === 'clearing' ? 'Undo stopped part way' : 'Build stopped part way'
    if (offices.length || coming.length) {
        main.append(element('h2', 'Your offices (' + (offices.length + coming.length) + ')'))
        for (const job of coming) {
            const stopped = job.state === 'failed'
            main.append(element('p', [job.office.name + (stopped ? ' office stopped part way. ' : ' office is being built. '),
                link(stopped ? 'Continue on Hosts' : 'See how far it is', 'hosts', 'quiet', job.office.name)]))
        }
        if (offices.length) main.append(table(['Office', 'Host', 'Network', 'DNS zone', 'Made', 'State', ''], offices.map(row =>
            [element('b', row.what), row.server, element('span', row.block, 'num'), row.zone, when(row), status(row),
                group('actions', link('Check', 'office-check/' + row.run, 'quiet', row.what), undoOne(row))])))
    }
    if (rows.length) main.append(element('h2', 'Customer demos (' + rows.length + ')'), table(['Name', 'Made', 'State', ''], rows.map(row => [
        row.what, when(row), status(row), group('actions', link('Open', 'demo/' + row.run, 'link', row.what), undoDemo(row, 'quiet'))
    ])))
}

const undoDemo = (row, style = '') => button('Undo this demo', () => review({job: 'end', run: row.run}, {
    title: 'Check what will be removed', action: 'Undo this demo', path: 'clear', done: (fields, rows) => ended(row, rows)
}), style, style && row.what)

async function ended(row, rows) {
    const stays = rows.filter(item => item.step === 'left' || /left alone: /.test(item.text)).map(item => item.text)
    await load()
    screen(stays.length ? row.what + ' is undone, except for this' : 'Nothing of yours is left for ' + row.what)
    const total = rows.find(item => item.step === 'end')
    main.append(element('p', (total ? total.text + ' ' : '') + 'The ' + where() + ' was checked at ' + clock(new Date()) + '.', 'ok'))
    if (stays.length) main.append(items(stays))
    if (made.length) main.append(element('p', ['Still there from other work: ' + count(made.length, 'job') + '. ', link('See Undo', 'undo')]))
    main.append(group('actions', link('New demo', 'new', 'link')))
}

// ---- forms ----
const REGIONS = ['Americas', 'Europe', 'Asia Pacific']
const ZONE = {name: 'where', label: 'Zone', list: 'zones', from: 'zone'}
const SPACE = {name: 'space', label: 'IP space', list: 'spaces', from: 'space'}
const POINTS = {A: 'An address such as 192.0.2.20.', AAAA: 'An address such as 2001:db8::20.', CNAME: 'Another name, such as web.example.com.',
    PTR: 'A name, such as web.example.com.', TXT: 'Any text.', MX: 'A number and a mail server, such as 10 mail.example.com.'}
const MANY = {record: ['DNS names', 'loans 192.0.2.20\npayments 192.0.2.21\nshop CNAME www.example.com', 'One per line: the name, then where it points.'],
    reserve: ['Reserved addresses', '192.0.2.40 printer\n192.0.2.41 camera', 'One per line: the address, then a label if you like. Each must be inside a network.'],
    block: ['Address blocks', '198.51.100.0/25 branch\n198.51.100.128/25 warehouse', 'One per line: the block, then a name.']}
const inBlock = demo => demo?.block ? ' This demo has ' + demo.block + '.' : ''

const JOBS = {
    move: {label: 'Move DHCP', job: 'move', action: 'Move', verb: 'moved', focus: 'from', fields: () => [
        {name: 'from', label: 'From', options: [['', 'Pick a server or pair']], hint: ' '}, {name: 'to', label: 'To', options: [['', 'Pick a server or pair']], hint: ' '},
        {name: 'subnet', label: 'Only these networks (optional)', area: 3, optional: true, hint: 'Such as 192.0.2.0/24, one per line. Leave it empty to move them all.'}],
        note: 'This moves networks that you already have, with their DHCP ranges, to another DHCP server or HA pair. Undo moves them back.',
        ready: moveFields},
    name: {label: 'Add a DNS name', job: 'one', send: {kind: 'record'}, action: 'Add name', focus: 'name', fields: () => [
        ZONE, {name: 'name', label: 'Name', hint: 'Only the first part, such as loans. Use @ for the zone itself.'},
        {name: 'type', label: 'Type', options: Object.keys(POINTS)}, {name: 'value', label: 'Points to', hint: POINTS.A}],
        ready: form => {
            const hint = form.elements.value.closest('label').nextElementSibling
            form.elements.type.onchange = () => { hint.textContent = POINTS[form.elements.type.value] }
            form.elements.type.onchange()
        }},
    reserve: {label: 'Reserve an IP', job: 'one', send: {kind: 'reserve'}, action: 'Reserve address', focus: 'value', fields: () => [
        {...SPACE, name: 'where'}, {name: 'value', label: 'Address', hint: 'It must be inside a network. Add a network first if there is none.'},
        {name: 'name', label: 'Label (optional)', optional: true}]},
    subnet: {label: 'Add a network', job: 'network', send: {kind: 'subnet'}, action: 'Add network', focus: 'address', fields: demo => [
        SPACE, {name: 'address', label: 'Network and size', hint: 'Such as 192.0.2.128/25.' + inBlock(demo)}, {name: 'name', label: 'Name', hint: 'Such as Boston office.'},
        {name: 'range', label: 'DHCP range (optional)', optional: true, hint: 'First and last address, such as 192.0.2.140-192.0.2.200. Leave it empty for no DHCP.'}]},
    block: {label: 'Add an address block', job: 'network', send: {kind: 'block'}, action: 'Add block', focus: 'address', fields: demo => [
        SPACE, {name: 'address', label: 'Block and size', hint: 'Such as 198.51.100.0/24.' + inBlock(demo)}, {name: 'name', label: 'Name'}]},
    many: {label: 'Add many at once', job: 'bulk', action: 'Add all', focus: 'text', fields: () => [
        {name: 'kind', label: 'What', options: Object.entries(MANY).map(([value, [text]]) => [value, text])},
        {...ZONE}, {name: 'text', label: 'Paste them here', area: 8, hint: ' ', optional: true},
        {name: 'upload', label: 'Or pick a CSV file', file: '.csv', optional: true, hint: 'Its first line must be kind,where,name,type,value. Up to 500 lines.'}],
        ready: manyFields, prepare: manyRows},
    list: {label: 'Save a block or allow list', job: 'lists', action: 'Save list', focus: 'name', fields: () => [
        {name: 'action', label: 'Use it to', options: [['block', 'Block'], ['allow', 'Allow']]},
        {name: 'name', label: 'List name', hint: 'Your initials go in front: ' + state.owner + '-gambling.'},
        {name: 'domains', label: 'Domains, one per line', area: 6}],
        note: 'This saves a list. It blocks nothing by itself: to block for real, add it to a security policy in the Portal. Proxblox never changes a policy.'},
    copy: {label: 'Copy a zone', job: 'zone', action: 'Copy zone', verb: 'copied', focus: 'to_zone', fields: () => [
        {...ZONE, name: 'zone', label: 'Zone to copy'}, {name: 'to_zone', label: 'Name of the copy', hint: 'Such as copy.example.com.'},
        {name: 'view', label: 'DNS view', value: 'default', optional: true, more: true}, {name: 'to_view', label: 'DNS view of the copy', hint: 'Empty means the same view.', optional: true, more: true}],
        note: 'The original stays as it is. After the copy you can choose to disable or delete it.'},
    tags: {label: 'Change a tag on many blocks', job: 'retag', action: 'Change tags', verb: 'changed', focus: 'tag', fields: demo => [
        SPACE, {name: 'tag', label: 'Tag to set', hint: 'Such as Site.'}, {name: 'value', label: 'New value'},
        {name: 'under', label: 'Only blocks inside', optional: true, hint: 'Such as 192.0.2.0/24.' + inBlock(demo)},
        {name: 'where_tag', label: 'Only blocks with this tag', optional: true}, {name: 'where_value', label: 'and this value', optional: true}],
        note: 'This also changes blocks Proxblox did not make. Fill in at least one “Only”. Undo puts the old values back.',
        prepare: ({where_tag, where_value, under, ...rest}) => ({...rest, ...(where_tag || where_value ? {where_tag, where_value} : {}), ...(under ? {under} : {})})}
}

const GROUPS = {DHCP: ['move'], DNS: ['name', 'copy'], Addresses: ['subnet', 'reserve', 'block', 'tags'], More: ['many', 'list']}

// run: the demo a change belongs to, only when the person came from it or chose it. host: where to move DHCP to.
const changePath = (id, run = '', host = '') => ['change', id, run, host].join('/').replace(/\/+$/, '')

function control(spec, value) {
    let input
    if (spec.options) {
        input = element('select')
        for (const option of spec.options) {
            const [value, text] = Array.isArray(option) ? option : [option, option]
            input.add(new Option(text, value))
        }
    } else if (spec.area) {
        input = element('textarea')
        input.rows = spec.area
        input.spellcheck = false
    } else {
        input = element('input')
        if (spec.list) input.setAttribute('list', spec.list)
        if (spec.file) Object.assign(input, {type: 'file', accept: spec.file})
        else input.autocomplete = 'off'
    }
    input.name = spec.name
    input.required = !spec.optional && !spec.options
    if (value !== undefined && !spec.file) input.value = value
    const label = element('label', [spec.label, input])
    if (!spec.hint) return [label]
    const hint = element('p', spec.hint, 'soft hint')
    hint.id = 'hint-' + spec.name
    input.setAttribute('aria-describedby', hint.id)
    return [label, hint]
}

// key: where typed text is kept. submit gets the values.
function makeForm(key, specs, label, submit) {
    const form = element('form')
    const old = kept.get(key) || {}
    const more = element('details')
    more.append(element('summary', 'DNS views'))
    for (const spec of specs) (spec.more ? more : form).append(...control(spec, old[spec.name] ?? spec.value))
    if (more.childElementCount > 1) form.append(more)
    if (old.upload?.name) { // The browser clears a file field. Put the same file back.
        const files = new DataTransfer()
        files.items.add(old.upload)
        form.elements.upload.files = files.files
    }
    const send = element('button', label, 'primary')
    form.append(send)
    const values = () => Object.fromEntries([...new FormData(form)].map(([name, value]) => [name, typeof value === 'string' ? value.trim() : value]))
    form.oninput = () => {
        kept.set(key, values())
        clearProblem()
    }
    form.onsubmit = event => {
        event.preventDefault()
        work(() => submit(values(), form))
    }
    return form
}

async function change(id = 'move', run, host) {
    const job = Object.hasOwn(JOBS, id) ? JOBS[id] : JOBS[id = 'move']
    const demo = demosMade().find(row => row.run === run)
    screen('Changes')
    const menu = element('nav', Object.entries(GROUPS).flatMap(([title, ids]) => [element('b', title), ...ids.map(name => {
        const item = link(JOBS[name].label, changePath(name, demo?.run), '')
        if (name === id) item.setAttribute('aria-current', 'page')
        return item
    })]), 'jobs')
    menu.setAttribute('aria-label', 'What to change')
    const here = changePath(id, demo?.run)
    const key = here
    const specs = job.fields(demo).map(spec => spec.from && demo ? {...spec, value: demo[spec.from]} : spec)
    const form = makeForm(key, specs, 'See the plan', async values => {
        const body = {job: job.job, ...job.send, ...(job.prepare ? await job.prepare(values) : values), ...(demo ? {call: demo.run} : {})}
        await review(body, {title: 'Check before you ' + job.action.toLowerCase().replace(/^(\w+).*/, '$1'), action: job.action, verb: job.verb, back: here,
            pasted: job.job === 'bulk' && !values.upload?.name && !/^kind,/i.test(values.text),
            done: async (row, rows, run) => {
                kept.delete(key)
                await load()
                const after = made.find(item => item.run === run)
                const note = after ? group('done', element('p', summary(after), 'ok'), undoOne(after), ...oldZoneLink(after)) :
                    element('p', 'Nothing needed changing.', 'ok')
                await go(demo ? 'demo/' + demo.run : here, note)
            }})
    })
    const box = element('section', element('h2', job.label))
    if (demosMade().length) {
        const pick = control({name: 'call', label: 'For', options: [...demosMade().map(row => [row.run, row.what]), ['', 'No demo']]}, demo?.run || '')
        pick[0].className = 'for'
        pick[0].firstElementChild.onchange = event => {
            const next = changePath(id, event.target.value)
            if (id === 'move') kept.set(next, Object.fromEntries(new FormData(form))) // Nothing in it depends on the demo.
            work(() => go(next))
        }
        box.append(...pick)
    }
    if (job.note) box.append(element('p', job.note, 'note'))
    box.append(form)
    main.append(group('split', menu, box))
    await job.ready?.(form, demo, key, host)
    const first = [...form.elements].find(node => node.required && !node.value) || form.elements[job.focus]
    if (document.activeElement !== document.body) focusAfter = first
}

// The Portal is shared. Yours start with your initials, and then - _ or a space: sam-1 is not samuel-1.
const isMine = name => name.toLowerCase().startsWith(state.owner.toLowerCase()) && '-_ '.includes(name[state.owner.length] || '?')

// host: the one to move to, when a person came from the list of hosts.
async function moveFields(form, demo, key, host) {
    if (state.key !== 'ok') return
    const {from, to} = form.elements
    const {rows} = await lines('names')
    servers = rows
    for (const [select, some] of [[from, rows], [to, rows.filter(row => row.target)]])
        for (const [label, mine] of [['Yours', true], ['Everyone else’s', false]]) {
            const group = element('optgroup', some.filter(row => isMine(row.name) === mine).map(row =>
                new Option(row.name + (row.kind === 'pair' ? ' (HA pair)' : row.pair ? ' (in pair ' + row.pair + ')' : ''), row.id)))
            group.label = label
            if (group.children.length) select.append(group)
        }
    if (!rows.length) from.closest('label').nextElementSibling.textContent = 'This account has no DHCP servers yet.'
    const old = kept.get(key) || {}
    from.value = old.from || ''
    to.value = old.to || ''
    if (host && asked !== key + host) { // Once: after that, what the person picked counts.
        asked = key + host
        const found = rows.find(row => row.kind === 'server' && row.name === host)
        const pair = found?.pair && rows.find(row => row.kind === 'pair' && row.name === found.pair)
        to.value = (pair || found)?.id || ''
        to.closest('label').nextElementSibling.textContent = pair ? host + ' is part of the HA pair ' + pair.name + ', so networks move to the pair.' :
            to.value ? '' : host + ' is not in the Portal’s list of DHCP servers yet. Try again in a few minutes.'
        kept.set(key, {...old, to: to.value})
    }
    for (const node of [from, to]) {
        if (node.selectedIndex < 0) node.value = ''
        const hint = node.closest('label').nextElementSibling
        hint.hidden = !hint.textContent.trim()
    }
    from.onchange = () => {
        for (const option of to.options) option.disabled = !!option.value && option.value === from.value
        if (to.selectedOptions[0]?.disabled) to.value = ''
    }
    from.onchange()
}

function manyFields(form, demo) {
    const {kind, where, text} = form.elements
    const hint = text.closest('label').nextElementSibling
    const typed = where.value
    kind.onchange = event => {
        const zone = kind.value === 'record'
        where.closest('label').firstChild.data = zone ? 'Zone' : 'IP space'
        where.setAttribute('list', zone ? 'zones' : 'spaces')
        where.value = event ? demo?.[zone ? 'zone' : 'space'] || '' : typed
        text.placeholder = MANY[kind.value][1]
        hint.textContent = MANY[kind.value][2]
    }
    kind.onchange()
    // A file, or pasted lines in the same shape, already say where each row goes.
    const need = () => { where.required = !form.elements.upload.files.length && !/^\s*kind,/i.test(text.value) }
    form.addEventListener('input', need)
    need()
}

// The command line takes one CSV shape. Pasted lines are turned into it here.
async function manyRows({kind, where, text, upload}) {
    let name = 'pasted.csv'
    if (upload?.name) {
        if (!/\.csv$/i.test(upload.name) || upload.size > 512 * 1024) throw Object.assign(Error('Choose a CSV file up to 512 KB.'), {field: 'upload'})
        name = upload.name.replace(/[^\w.-]+/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(-60)
        text = await upload.text()
    } else if (!text) throw Object.assign(Error('Paste at least one line, or pick a CSV file.'), {field: 'text'})
    else if (!/^kind,/i.test(text)) {
        const quote = value => '"' + value.replaceAll('"', '""') + '"'
        const rows = text.split('\n').map(line => line.trim()).filter(Boolean).map(line => {
            const [first, ...rest] = line.split(/[\s,]+/)
            if (kind !== 'record') return [kind, where, rest.join(' '), '', first]
            const type = Object.hasOwn(POINTS, rest[0]?.toUpperCase()) ? rest.shift().toUpperCase() : rest[0]?.includes(':') ? 'AAAA' : 'A'
            return [kind, where, first, type, rest.join(' ')]
        })
        text = ['kind,where,name,type,value', ...rows.map(row => row.map(quote).join(','))].join('\n')
    }
    await json('files', {name, text})
    return {file: name}
}

async function newDemo() {
    screen(demosMade().length ? 'New demo' : 'Prepare a customer demo', group('right', link('New branch office', 'new-office'), link('All my demos', 'all')))
    main.append(element('p', 'Proxblox builds a throwaway demo in the Infoblox Portal: a site, a block of addresses, a DNS zone and five names. You get a script for the call. Afterwards one button removes it all.', 'intro'))
    const form = makeForm('new', [
        {name: 'name', label: 'Customer or call name', hint: ' '},
        {name: 'region', label: 'Region', options: REGIONS},
        {name: 'server', label: 'Lab server', options: [['', 'None']], hint: 'It gives a live DNS answer in the demo.'}], 'See the plan', async values => {
        const name = slug(values.name)
        if (name.length < 2) throw Object.assign(Error('Use at least 2 letters or digits.'), {field: 'name'})
        const {region} = values
        await review({job: 'demo', name, region, server: form.elements.server.value}, {title: 'Check before you build', action: 'Build demo', verb: 'made',
            done: async (row, rows, run) => {
                kept.delete('new')
                choose(run)
                await go('demo/' + run)
            }})
    })
    const {name, server} = form.elements
    function describe() {
        const short = slug(name.value)
        name.closest('label').nextElementSibling.textContent = short ? 'It will be called ' + state.owner + '-' + short + '.' : 'Such as Acme Bank.'
    }
    form.addEventListener('input', describe)
    describe()
    main.append(form)
    if (state.key !== 'ok') return
    const {rows} = await lines('servers')
    const old = kept.get('new')?.server
    for (const {server: label, state, dns} of rows) {
        // Building refuses anything but an online server that runs DNS.
        const reason = state !== 'online' ? ' (not online)' : !dns ? ' (no DNS)' : ''
        const option = new Option(label + reason, label)
        option.disabled = !!reason
        server.add(option)
    }
    const usable = [...server.options].filter(option => option.value && !option.disabled)
    if (kept.get('new')?.retry && !usable.some(option => option.value === old)) {
        if (![...server.options].some(option => option.value === old)) server.add(new Option(old + ' (not listed yet)', old))
        server.value = old
    } else server.value = serverPicked && (old === '' || usable.some(option => option.value === old)) ? old : usable[0]?.value ?? ''
    server.onchange = () => { serverPicked = true }
    if (!usable.length) server.closest('label').nextElementSibling.textContent = 'None of your lab servers can answer now, so the demo has no live DNS answer.'
    focusAfter = name
}

function rename() {
    screen('Your initials')
    if (!state.owner) main.append(element('p', 'Proxblox builds hosts on your Proxmox and customer demos in the Infoblox Portal. Your initials go in front of everything it makes, so it is clear whose it is.', 'intro'))
    if (made.length) {
        main.append(element('p', 'Your initials are part of everything you made. Undo it first, then you can change them.'), link('See Undo', 'undo'))
        return
    }
    const form = makeForm('name', [{name: 'owner', label: 'Initials', value: state.owner, hint: 'Use 2 to 20 letters, digits or hyphens.'}], 'Save', async ({owner}) => {
        await json('owner', {owner})
        history.replaceState(null, '', '#/hosts')
        await start()
    })
    main.append(form)
}

// ---- check, then do ----
// fields go to the plan and the same fields to the job, with the one-use answer the plan gave.
async function review(fields, {title, action, verb = 'added', path = 'plan', pasted, word, back = 'undo', done}) {
    const clearing = path === 'clear'
    let plan
    try {
        plan = await lines(path, clearing ? {...fields, dry_run: true} : fields)
    } catch (error) {
        // Pasted lines have no header, so the first one is row 2 to the command line.
        if (pasted) {
            error.message = error.message.replace(/\brows? (\d[\d, to]*)/gi, text => text.replace(/\d+/g, n => n - 1).replace(/row/i, 'Line'))
            error.field ||= 'text'
        }
        const [lost] = error.unconfirmed || []
        // Undoing a demo also undoes what belongs to it, so ask which of them this one is from.
        const from = lost && made.find(row => lost.mark === row.run || lost.mark.startsWith(row.run + '-'))
        if (!from || !clearing) throw error
        // Without this, one lost answer would keep the rest from ever being undone.
        screen(title)
        main.append(element('p', error.message, 'bad'),
            element('p', 'If you checked in the Portal that ' + lost.text + ' was never made, this removes only its entry from the list.'),
            group('actions', button('It was never made', () => review({job: from.job, run: from.run, forget: lost.mark}, {title: 'Check the entry', action: 'It was never made', path,
                done: () => go('undo', element('p', 'The entry is gone. You can undo the rest now.', 'ok'))}), '', lost.text), link('Back to Undo', 'undo')))
        return
    }
    if (again) return // Back was pressed while the plan was made.
    const {rows, confirm} = plan
    const moving = fields.job === 'move' || fields.job === 'lesson' && fields.direction !== 'prepare'
    if (!confirm) throw Error(moving && rows.map(row => row.text).join(' ') || 'Nothing was changed. Please check the plan again.')
    history.pushState(null, '', location.hash)
    screen(title)
    const wanted = rows.filter(row => row.text && row.step !== 'prove' && (clearing ? /^Would /.test(row.text) : row.state === 'ok'))
    const things = wanted.filter(row => clearing || fields.job !== 'zone' || row.step !== 'zone').map(row => tidy(row.text))
    const removed = wanted.filter(row => row.text.startsWith('Would remove ')).length
    const zones = wanted.length - things.length
    const moves = moving && !clearing && rows.find(row => row.step === 'count').text.match(/^Moves ((\d+) (networks?) and (\d+ DHCP ranges?)) (from .*?)\.?$/)
    if (moves && fields.job !== 'lesson') action = 'Move ' + (+moves[2] ? moves[2] + ' ' + moves[3] : moves[4])
    const total = moves ? moves[1] + ' will move ' + moves[5] + '.' : zones ? 'A new zone will be made with ' + count(things.length, 'record') + '.' :
        fields.job === 'retag' && !clearing ? count(things.length, 'address block') + ' in ' + fields.space + ' will be changed.' :
        !clearing ? count(things.length, 'thing') + ' will be ' + verb + '.' :
            [removed && count(removed, 'thing') + ' will be removed', things.length > removed && count(things.length - removed, 'thing') + ' will be put back as before'].filter(Boolean).join(' and ') + '.'
    const notes = rows.filter(row => row.text && (clearing ? !wanted.includes(row) : row.state === 'skip') && !['prove', 'count', 'confirm'].includes(row.step) || row.step === 'prove' && row.state === 'ok')
        .map(row => row.text.replace(/^(\w+): (\d+) to copy$/, '$2 $1 records'))
    if (moves) {
        const some = (...steps) => rows.filter(row => steps.includes(row.step)).map(row => row.text)
        const stays = some('blocked', 'there', 'unserved')
        const others = [fields.from, fields.to].map(id => servers.find(row => row.id === id)?.name).filter(name => name && !isMine(name))
        main.append(element('p', total, 'big'),
            ...(others.length ? [element('p', and(others) + (others[1] ? ' do not start with your initials. Check that they are yours to change.' :
                ' does not start with your initials. Check that it is yours to change.'))] : []),
            element('p', some('leases')[0], 'note'),
            ...(stays.length ? [element('h2', 'What stays, and why'), items(stays)] : []),
            ...(some('note').length ? [element('h2', 'Good to know'), items(some('note'))] : []),
            element('h2', 'Will be moved'), items(things))
    } else if (word) main.append(element('p', things[0], 'big'), ...(notes.length ? [element('h2', 'Good to know'), items(notes)] : []))
    else {
        const waits = moving && rows.some(row => row.state === 'fail')
        main.append(element('p', wanted.length ? total : waits ? 'Nothing can be put back yet.' : 'Nothing needs changing.', 'big'))
        if (notes.length) main.append(element('h2', 'Good to know'), items(notes))
        if (notes.length && things.length) main.append(element('h2', clearing ? 'What will be undone' : 'Will be ' + verb))
        if (things.length) main.append(items(things))
    }
    const act = button(action, async () => {
        const typed = word && find('#word').value
        const at = location.hash
        screen('Working…')
        let result
        try {
            result = await lines(clearing ? 'clear' : 'start', {...fields, confirm, ...(clearing ? {dry_run: false} : {}), ...(word ? {word: typed} : {})})
        } catch (error) {
            if (error.refused) { // Nothing was sent to the Portal. Show the form again, with what was typed.
                await visit()
                throw error
            }
            await load().catch(() => {})
            if (fields.job === 'lesson') {
                await show(fields.call)
                throw error
            }
            if (moving && error.rows?.length) return halfMoved(error.rows, clearing, back)
            screen('This stopped part way')
            main.append(element('p', 'What was done so far is on the Undo page.'), group('actions', link('See Undo', 'undo', 'link')))
            throw error
        }
        if (location.hash !== at) history.pushState(null, '', at) // Back was pressed, but the job was already done.
        again = false
        await done(fields, result.rows, result.run)
    }, 'primary')
    if (word) {
        const label = control({name: 'word', label: 'Type ' + word + ' to go ahead'})[0]
        const input = label.lastElementChild
        input.id = 'word'
        act.disabled = true
        input.oninput = () => { act.disabled = input.value !== word }
        input.onkeydown = event => { if (event.key === 'Enter' && !act.disabled) act.click() }
        main.append(group('typed', label))
    }
    const cancel = button('Cancel', () => history.back())
    main.append(group('actions', act, cancel))
    if (fields.job === 'lesson' || clearing && ['office', 'end'].includes(fields.job)) cancel.id = 'cancel-undo'
}

// A move or its undo that did only part of the work: what is where now, and why.
function halfMoved(rows, clearing, back) {
    const of = state => rows.filter(row => row.state === state && row.text && !(state === 'ok' && row.step === 'verify')).map(row => row.text)
    const good = of('ok'), bad = of('fail')
    screen(clearing ? good.length ? 'Not everything was put back' : 'Nothing was put back' : good.length ? 'Not everything was moved' : 'Nothing was moved')
    if (good.length) main.append(element('h2', clearing ? 'Put back' : 'Moved'), items(good))
    main.append(element('h2', clearing ? 'Not put back' : 'Not moved'), items(bad))
    main.append(group('actions', ...(made.some(row => row.job === 'move') ? [link('See Undo', 'undo', 'link')] : []), ...(clearing ? [] : [link('Back to Move DHCP', back, 'quiet')])))
}

const tidy = text => {
    text = text.replace(/^(Adds|Would remove) /, '').replace(/^Would undo (.*): (.*) -> (.*)$/, (_, block, old, now) => 'Put back on ' + block + ': ' + (old === '(absent)' ? 'no value' : old) + ' instead of ' + now)
        .replace(/^Would /, '').replace(' -> ', ' → ')
    return text[0].toUpperCase() + text.slice(1)
}

// ---- what was made, in words ----
// title, what to look for, and a line to say on the call
function told(row) {
    const text = row.text.replace(' -> ', ' → ')
    const n = row.made
    if (row.job === 'move') return ['Networks on another server', (row.state === 'clearing' ? 'Not put back yet: ' : '') + text +
        ({partial: '. Not everything was moved', building: '. This stopped part way'}[row.state] || ''), row.state === 'built' ? 'These networks now get their addresses from the new server.' : '']
    if (row.state !== 'built') return ['Stopped part way', row.what + '. Undo it, then try again.', '']
    if (row.job === 'office') return ['New branch office', text, 'The network, DHCP and DNS are set up.']
    if (row.job === 'one') {
        const [, name, value] = text.match(/^\S+ (\S+) → (.+)$/) || []
        if (name) return ['A new name', name + ' → ' + value, 'I added ' + name.split('.')[0] + ' a moment ago, and here it is.']
        if (text.startsWith('Reserved')) return ['A reserved address', text.replace('Reserved address ', ''), 'This address is set aside, so nothing else will take it.']
    }
    if (row.job === 'network' && text.startsWith('Subnet')) {
        const [subnet, range] = text.replace('Subnet ', '').split(', DHCP range ')
        return ['A new network', subnet + (range ? ', DHCP ' + range.replace('-', ' to ') : ''), range ? 'This is a new office network, with its DHCP range ready.' : 'This is a new office network.']
    }
    if (row.job === 'network' || row.job === 'one') return ['A new address block', text.replace('Address block ', ''), 'This block is ready for the next site.']
    if (row.job === 'bulk') return ['Many at once', text.replace(/such as (A|AAAA|CNAME|PTR|TXT|MX) /, 'such as '), n > 1 ? 'These ' + n + ' went in together, in one step.' : 'This went in just now.']
    if (row.job === 'lists') return ['A domain list', text, 'This list is saved. It starts working when we add it to a security policy.']
    if (row.job === 'zone') {
        if (text.endsWith(', which was deleted')) return ['A copy of a zone', text, 'This is the new zone. It has everything the old one had, so we deleted the old one.']
        const off = made.some(item => item.job === 'retire' && item.what === 'Disable ' + row.what.replace('copy of ', '') + ' in view default')
        return ['A copy of a zone', text, 'This is a copy of your zone' + (n > 1 ? ', ' + count(n - 1, 'record') : '') + '. ' + (off ? 'The old one is off.' : 'The original is untouched.')]
    }
    if (row.job === 'retire') return ['An old zone, disabled', row.what.replace('Disable ', '').replace(' in view default', '') + ' is off', 'The old zone is off. We can turn it on again at any time.']
    return ['Changed tags', text, 'All of these blocks now carry the same tag.']
}

function summary(row) {
    const [, look] = told(row)
    const verb = {office: 'Built ', lists: 'Saved ', zone: 'Copied. New zone: ', retag: '', one: 'Added ', network: 'Added ', bulk: 'Added ', move: ''}[row.job]
    return row.job === 'bulk' ? 'Added ' + count(row.made, 'item') + '.' : row.job === 'retire' ? look + '.' : verb + look + '.'
}

const undoOne = row => button('Undo', () => review({job: row.job, run: row.run}, {
    title: 'Check what will be undone', action: 'Undo', path: 'clear',
    done: async (fields, rows) => {
        const stays = rows.filter(item => /left alone: /i.test(item.text)).map(item => item.text)
        const note = group('', element('p', (stays.length ? 'Undone, except for this: ' : 'Undone: ' + told(row)[1] + '.'), 'ok'), ...(stays.length ? [items(stays)] : []))
        await load()
        await go(row.job === 'office' && location.hash !== '#/undo' ? 'all' : row.call && made.some(item => item.run === row.call) && !location.hash.includes('undo') ? 'demo/' + row.call : 'undo', note)
    }
}), 'quiet', row.what)

const oldZoneLink = row => row.job === 'zone' && row.state === 'built' && !row.text.endsWith(', which was deleted') && !made.some(item => item.job === 'retire' && item.what.includes(row.what.replace('copy of ', '') + ' in view')) ?
    [link('Old zone…', 'old-zone/' + row.run, 'quiet', row.what)] : []

function undo() {
    screen('Undo')
    const elsewhere = element('p', ['Hosts are not in this list. ', link('See your hosts', 'hosts')], 'soft')
    if (!made.length) return main.append(...(unreadable ? [] : [element('p', 'Nothing to undo.')]), elsewhere)
    const list = rows => table(['What', 'When', ''], rows.map(row => [told(row)[1] || row.what, when(row), group('actions', ...oldZoneLink(row), undoOne(row))]))
    for (const demo of demosMade()) {
        const rows = linked(demo.run)
        main.append(group('top', element('h2', demo.what), undoDemo(demo)),
            element('p', count(demo.made, 'thing') + ' built ' + when(demo).replace('Today', 'today') + (rows.length ? ', and these changes since. The button undoes it all.' : '.'), 'soft'))
        if (rows.length) main.append(list(rows))
    }
    const offices = made.filter(row => row.job === 'office')
    if (offices.length) main.append(element('h2', 'Branch offices'), list(offices))
    const rest = made.filter(row => !['demo', 'office'].includes(row.job) && !demosMade().some(demo => demo.run === row.call))
    if (rest.length) main.append(...(demosMade().length || offices.length ? [element('h2', 'Not part of a demo')] : []), list(rest))
    main.append(elsewhere)
}

function oldZone(run) {
    const copy = made.find(row => row.run === run && row.job === 'zone')
    if (!copy) return undo()
    const name = copy.what.replace('copy of ', '')
    screen('The old zone')
    main.append(element('p', name + ' was copied to ' + copy.text.split(',')[0] + '. What should happen to ' + name + '?'))
    main.append(makeForm('old/' + run, [{name: 'action', label: 'Old zone', options: [['disable', 'Disable it. You can turn it on again.'], ['delete', 'Delete it. The Portal keeps it for up to 30 days.']]}],
        'See the plan', ({action}) => review({job: 'retire', run, action, ...(copy.call ? {call: copy.call} : {})}, {
            title: action === 'delete' ? 'Delete the old zone?' : 'Disable the old zone?', action: action === 'delete' ? 'Delete it' : 'Disable it', word: action,
            done: async () => {
                await load()
                await go(copy.call ? 'demo/' + copy.call : 'undo', element('p', action === 'delete' ? name + ' was deleted. To get it back, open System > Recycle Bin in the Portal within 30 days.' : name + ' is off.', 'ok'))
            }
        })))
}

// ---- the demo and its script ----
function portal(demo, kind, title) {
    if (state.practice) return ''
    const id = demo.links?.[kind]
    if (!/^(ipam|dns)\/[a-z_]+\/[a-zA-Z0-9-]+$/.test(id)) return element('p', 'In the Portal, find ' + (kind === 'zone' ? demo.zone : demo.space), 'soft lookup')
    const node = element('a', 'Open in Portal', 'link')
    node.setAttribute('aria-label', 'Open in Portal: ' + title)
    node.href = 'https://csp.infoblox.com/#/' + (kind === 'zone' ? 'dns/views/object/' : 'perspective/ipam/address_space/') + id
    node.target = '_blank'
    node.rel = 'noreferrer'
    return node
}

function hostMessage(health) {
    return ({
        offline: 'The host is offline. Turn it on in Hosts and check again.',
        starting: 'Services are starting. Wait about 2 minutes and check again.',
        missing: 'A service is missing. Check the host’s services in the Portal.',
        stopped: 'A service is not running. Start it in the Portal and check again.'
    })[health] || 'Could not verify the host. Check the Portal connection and try again.'
}

function checkHost(row, services) {
    const note = element('span')
    note.role = 'status'
    note.tabIndex = -1
    const check = button('Check', async () => {
        note.textContent = 'Checking…'
        let result
        try {
            result = await lines('check', {host: row.name, required: row.services.join(',')})
        } catch { /* No partial result counts. */ }
        const health = result?.ok === true && result.server === row.name && result.health
        note.textContent = health === 'passed' && services ? row.name + ' is online, with ' + services + ' running.' : hostMessage(health)
        focusAfter = note
    }, 'quiet', row.name)
    return group('actions', check, note)
}

function results(row, result, branch, lesson) {
    const {demo, health, proof, span} = result
    const [name, address] = demo?.names?.[branch ? 1 : 0] || []
    const complete = branch ? [6, 7].includes(demo?.made) && demo.names.length === 3 &&
        demo.names[1][0] === 'printer' && demo.block === row.block && span :
        demo?.made === demo?.names.length + 3 && result.rows.filter(item => item.state === 'ok' && item.step !== 'prove').length === demo.made
    const passed = complete && result.ok === true && result.done === true && result.run === row.run && result.ready === true &&
        result.setup === true && health === 'passed' && proof === 'passed' && demo?.server && demo.server === row.server &&
        demo.ip && demo.zone && (!row.zone || demo.zone === row.zone) && name && address && !result.rows.some(item => item.state === 'fail')
    const headline = passed ? (branch || lesson) ? 'DNS is ready to show.' : 'Ready to show.' : 'Not ready to show.'
    const help = !demo ? 'Check the saved records in Undo and try again.' : !demo.server ? 'Choose a host with DNS when you build a demo.' :
        health !== 'passed' ? hostMessage(health) :
        proof === 'starting' ? hostMessage('starting') :
        proof === 'unreachable' ? 'This Mac got no answer. Check the VPN and the route to the host, then try again.' :
        proof === 'wrong' ? 'DNS gave the wrong answer. Check the name and address in the Portal.' :
        'Check the saved records in the Portal and try again.'
    const message = passed ? branch ? 'DHCP is set up. No device was tested.' : '' : help
    const stamp = 'Checked at ' + clock(new Date()) + '.'
    const status = element('p', [element('span', headline, passed ? 'ok' : 'bad'), ' ', message, ' ', stamp, ' '], 'state soft')
    const details = group('call-results')
    const text = [headline, message, stamp]
    function line(label, value, state) {
        details.append(group('check-row', element('b', label), element('span', value), element('span', state, state === 'Passed' ? 'ok' : 'soft')))
        text.push(label + ': ' + value + ' — ' + state)
    }
    if (demo?.server) {
        line('Host', health === 'passed' ? demo.server + ' is online, with ' + (branch ? 'DNS and DHCP' : 'DNS') + ' running' : demo.server,
            health === 'passed' ? 'Passed' : 'Not confirmed')
        line('DNS', name ? name + '.' + demo.zone + (passed ? ' answers ' + address : '') : 'No name to check', passed ? 'Passed' : 'Not confirmed')
        if (branch) line('DHCP', (span || 'Range') + (result.setup ? ' is set up' : ''), result.setup ? 'Not tried with a device' : 'Not confirmed')
    }
    if (lesson?.error) line('DHCP', lesson.error, 'Not confirmed')
    else if (lesson) {
        if (lesson.before) {
            line('Before', lesson.before, 'Checked')
            line('After', lesson.after, 'Checked')
        }
        line('DHCP network', lesson.network, 'Checked')
        line('DHCP range', lesson.range, 'Checked')
        line('Service', 'DHCP is running. No device was tested.', 'Checked')
    }
    const note = element('span')
    note.role = 'status'
    status.append(button('Check again', () => show(row.run, false, branch)), ' ', button('Copy the results', async () => {
        try {
            await navigator.clipboard.writeText(text.filter(Boolean).join('\n'))
            note.textContent = ' Copied.'
        } catch {
            note.textContent = ' Select the results and copy them manually.'
        }
    }), note)
    status.id = 'call-state'
    main.querySelector('h1').setAttribute('aria-describedby', status.id)
    main.append(status, details)
    if (passed || lesson) setTimeout(() => {
        if (!status.isConnected) return
        status.replaceChildren('This check has expired. ', button('Check again', () => show(row.run, false, branch)))
        details.remove()
        lesson?.expire?.()
    }, 120000)
}

async function reviewLesson(run, direction, hosts = {}) {
    const prepare = direction === 'prepare'
    await review({job: 'lesson', call: run, direction, ...hosts}, {
        title: prepare ? 'Check the practice network' : 'Check before you move',
        action: prepare ? 'Prepare network' : direction === 'back' ? 'Move back' : 'Move DHCP',
        done: async (_, rows, job) => {
            kept.delete('lesson/' + run)
            await load()
            await show(run, false, false, {rows, job, direction})
        }
    })
}

async function prepareLesson(run) {
    const {rows} = await lines('lesson', {call: run})
    const options = rows.filter(r => r.step === 'host').map(r => [r.id, r.text])
    if (new Set(options.map(([name]) => name)).size < 2) throw Error('This needs two hosts. Build another host with DHCP in Hosts, then try again.')
    history.pushState(null, '', location.hash)
    screen('Move DHCP')
    const form = makeForm('lesson/' + run, [
        {name: 'first', label: 'Start on', options}, {name: 'second', label: 'Move to', options, value: options[1][0]}
    ], 'See the plan', hosts => reviewLesson(run, 'prepare', hosts))
    const cancel = button('Cancel', () => history.back())
    cancel.id = 'cancel-undo'
    main.append(element('p', 'Choose two spare hosts running DHCP. This adds a practice network and range inside this demo. No device is tested.', 'note'), form, cancel)
}

async function readLesson(item, proof) {
    try {
        const {rows, run} = await lines('lesson', {call: item.call})
        const [network, range, next] = rows
        if (run !== item.run || rows.length !== 3 || network.step !== 'network' || range.step !== 'range' ||
            next.step !== 'direction' || !['forward', 'back'].includes(next.id) || rows.some(r => r.state !== 'ok' || !r.text)) throw Error('Check DHCP again.')
        const reading = {network: network.text, range: range.text, next}
        // Only the just-finished move can supply a before/after comparison.
        const [before, after] = proof?.rows || []
        if (proof?.job === run && proof.direction !== 'prepare' && proof.direction !== next.id &&
            proof.rows.length === 2 && before.step === 'before' && after.step === 'after' &&
            before.state === 'ok' && after.state === 'ok' && before.text && after.text) {
            reading.before = before.text
            reading.after = after.text
        }
        return reading
    } catch (error) {
        return {error: 'DHCP not confirmed. ' + error.message}
    }
}

function lessonStep(step, item, lesson) {
    const {network, next, error} = lesson
    const move = error ? null : button(next.id === 'back' ? 'Move back' : 'Move DHCP', () => reviewLesson(item.call, next.id), '', 'to ' + next.text)
    const see = step('Move DHCP', error || network + '. Next host: ' + next.text + '.',
        'Watch which host is assigned to the network and range. We haven’t tested a device.', ...[move, undoOne(item)].filter(Boolean))
    lesson.expire = () => {
        move?.remove()
        see.textContent = 'This check has expired. Check again before moving DHCP.'
    }
}

async function show(run, ask = false, branch = false, proof) {
    const row = made.find(item => item.run === run && item.job === (branch ? 'office' : 'demo'))
    if (!row) return branch || made.some(item => ['office', 'demo'].includes(item.job)) ? all() : newDemo()
    if (branch) {
        const undo = undoOne(row)
        undo.textContent = 'Undo this office'
        undo.removeAttribute('aria-label')
        undo.className = ''
        screen(row.what + ' office', undo, group('right', link('All my demos', 'all')))
    } else {
        choose(run)
        screen(row.what, undoDemo(row), group('right', link('All my demos', 'all'), link('New demo', 'new')))
    }
    let result
    try {
        result = await lines('check', {run, meeting: true, ask: !!ask && !branch, ...(ask.name ? ask : {})})
    } catch {
        main.append(element('p', 'Not ready to show. Could not finish the check. Check your connection and try again.', 'bad'), button('Check again', () => show(row.run, false, branch)))
        return
    }
    const {demo} = result
    const built = row.state === 'built'
    const practice = built && !branch && linked(run).find(item => item.lesson)
    const lesson = practice && await readLesson(practice, proof)
    if (built) results(row, result, branch, lesson)
    else main.append(element('p', row.state === 'clearing' ? 'Undo stopped part way. Undo this ' + row.job + ' again to finish.' : 'The build stopped part way. Undo it and build it again.', 'bad'))
    for (const fault of result.rows.filter(item => item.state === 'fail' && item.step !== 'prove'))
        main.append(element('p', fault.text, 'bad'))
    for (const item of result.unconfirmed || []) {
        main.append(group('actions', element('p', 'If you checked that ' + item.text + ' was never made, this removes only its entry from the list.'),
            button('It was never made', () => review({job: row.job, run, forget: item.mark}, {title: 'Check the entry', action: 'It was never made', path: 'clear',
                done: () => go((branch ? 'office-check/' : 'demo/') + run, element('p', 'The entry is gone. You can undo the rest now.', 'ok'))}), 'quiet', item.text)))
    }
    if (demo && built && (!branch || result.span && demo.names.length === 3)) {
        let answer = result.rows.find(item => item.step === 'prove')
        if (ask === true && result.ok && result.proof === 'passed') {
            const [name, ip] = demo.names[branch ? 1 : 0]
            answer = {state: 'ok', text: demo.server + ' answered: ' + name + '.' + demo.zone + ' is at ' + ip}
        }
        script(demo, row, ask, answer, result.span, lesson)
    }
}

function script(demo, row, ask, answer, span, lesson) {
    const toggle = element('button', '', 'quiet')
    const list = element('ol', '', 'walk')
    const columns = group('cols soft', ...['', 'Show', 'Look for', 'You could say', ''].map(text => element('span', text)))
    toggle.type = 'button'
    toggle.onclick = event => {
        if (event) quietNotes = !quietNotes
        localStorage.quietNotes = quietNotes ? '1' : ''
        toggle.textContent = (quietNotes ? 'Show' : 'Hide') + ' speaking notes'
        main.classList.toggle('no-notes', quietNotes)
    }
    toggle.onclick()
    let n = 0
    function reply(see) {
        const node = element('p', answer?.text || 'No answer yet. A new name can take 2 minutes to reach the server. After that, check your VPN.', answer?.state === 'ok' ? 'ok' : 'bad')
        node.tabIndex = -1
        see.append(node)
        focusAfter = node
    }
    function step(title, value, say, ...actions) {
        const see = group('see', value)
        list.append(element('li', [element('span', String(++n), 'number'), element('h3', title), see,
            element('p', say && '“' + say + '”', 'soft say'), group('act', ...actions)]))
        return see
    }
    if (row.job === 'office') {
        main.classList.remove('no-notes')
        step('The network', demo.block, 'This is the whole ' + row.what + ' office, made from one form.')
        step('DHCP', span, 'Devices in the office get their addresses here.')
        step('The names', 'router, printer, files', 'The office equipment already has names.')
        const live = step('A live answer', 'Where is printer.' + demo.zone + '?', 'This answer comes from the server in the ' + row.what + ' office.',
            button('Ask it now', () => show(row.run, true, true), ''))
        if (ask) reply(live)
        main.append(group('ask', element('h2', 'If they ask'), ...[['Add a name', 'name'], ['Add a network', 'subnet'], ['Move DHCP', 'move'], ['Add many names', 'many']]
            .map(([label, id]) => link(label, changePath(id), 'link'))), columns, list)
        return
    }
    step('The site', demo.space, 'This is your ' + demo.region + ' site, separate from the others.', portal(demo, 'site', 'The site'))
    step('The addresses', demo.block, 'The whole region sits in this one block.', portal(demo, 'block', 'The addresses'))
    step('The DNS zone', demo.zone, 'This zone was added just for today.', portal(demo, 'zone', 'The DNS zone'))
    step('The names', group('', ...demo.names.map(([name, ip]) => group('pair', element('span', name), element('span', ip)))),
        'Here are your mail, VPN and file servers.', portal(demo, 'zone', 'The names'))
    if (demo.server && demo.names.length) {
        const [name] = demo.names[0]
        const live = step('A live answer', 'Where is ' + name + '.' + demo.zone + '?', 'I ask our lab server, and it knows the name.', button('Ask it now', () => show(row.run, true), ''))
        if (ask === true) reply(live)
    }
    const added = during(row.run)
    if (added.length) list.append(element('li', element('span', 'Added since', 'soft'), 'since'))
    for (const item of added) {
        if (item.lesson) {
            lessonStep(step, item, lesson)
            continue
        }
        const [title, look, say] = told(item)
        const inside = look.includes(demo.zone) && item.job === 'one' ? 'zone' : look.includes(' in ' + demo.space) ? 'block' : ''
        // An address record in the demo's zone can be asked for, as the first name can.
        const [, name, value] = demo.server && look.match(/^(\S+) → (\d+\.\d+\.\d+\.\d+)$/) || []
        const host = name?.endsWith('.' + demo.zone) && name.slice(0, -demo.zone.length - 1)
        const see = step(title, look, say, host ? button('Ask it now', () => show(row.run, {name: host, value}), '', title) : inside && portal(demo, inside, title),
            ...oldZoneLink(item), undoOne(item))
        if (host && ask.name === host) reply(see)
    }
    main.append(group('ask', element('h2', 'If they ask'), ...[['Add a name', 'name'], ['Add a network', 'subnet'], ['Save a block list', 'list'], ['Add many names', 'many'], ['Copy a zone', 'copy']]
            .map(([label, id]) => link(label, changePath(id, row.run), 'link')),
        ...(!added.some(item => item.lesson) ? [button('Move DHCP', () => prepareLesson(row.run), 'link')] : [])),
        group('notes', toggle, ...(state.practice ? [element('span', 'Practice has no Portal. With a real key, each step gets a link to it.', 'soft')] : [])),
        columns, list,
        group('compare', button('Compare with the template', () => compare(demo), ''), element('span', 'See what changed since it was built. This changes nothing.', 'soft')))
}

async function compare(demo) {
    find('#comparison')?.remove()
    const {rows} = await lines('compare', {space: demo.space})
    const groups = new Map()
    for (const {state, text} of rows) {
        if (state === 'ok') continue
        const [, what, kind] = text.match(/^(Added here|Extra|Missing|Changed|Disabled):? (.*?\b(?:record|tag|address block|block name|subnet|zone))\b/) || [, 'Other', 'difference']
        const key = what === 'Added here' ? 'Added here since' : what + ': ' + kind
        if (!groups.has(key)) groups.set(key, [])
        groups.get(key).push(text.replace(/^Added here: /, ''))
    }
    const added = groups.get('Added here since')?.length || 0
    const other = [...groups.values()].flat().length - added
    const title = element('h2', other ? count(other, 'difference') + ' from the template' : 'It still matches the template')
    title.tabIndex = -1
    const section = element('section', title)
    section.id = 'comparison'
    for (const [name, texts] of [...groups].sort(([a], [b]) => a.startsWith('Added') - b.startsWith('Added'))) {
        const fold = element('details')
        fold.open = texts.length <= 5
        fold.append(element('summary', name + ' (' + texts.length + ')'), element('ul', texts.map(text => element('li', text)), 'items'))
        section.append(fold)
    }
    main.append(section)
    focusAfter = title
}

function dismiss(event) {
    if (working || event.type === 'keydown' && event.key !== 'Escape') return
    for (const fold of main.querySelectorAll('.build-form details[open]')) {
        if (event.type === 'click' && fold.contains(event.target)) continue
        if (fold.contains(document.activeElement)) fold.querySelector('summary').focus({preventScroll: true})
        fold.open = false
    }
    const cancel = find('#cancel-undo, #close-office')
    if (!cancel) return
    if (event.key === 'Escape' || event.type === 'click' &&
        (event.target.matches('html, body, main, main > .actions') || event.target.closest('header') && !event.target.closest('a')))
        cancel.click()
}
addEventListener('click', dismiss)
addEventListener('keydown', dismiss)
addEventListener('pageshow', event => { if (event.persisted && find('.call-results')) work(visit) })
addEventListener('popstate', () => {
    if (working) again = true
    else if (state) work(visit)
})
find('.skip').onclick = event => { // Its address would count as a page.
    event.preventDefault()
    main.focus()
}
nav.onclick = event => { if (nav.inert || event.target.hasAttribute('data-off')) event.preventDefault() }
work(async () => {
    await start()
    if (focusAfter?.matches('h1')) focusAfter = null
})
