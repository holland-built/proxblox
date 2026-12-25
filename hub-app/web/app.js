'use strict'

const find = selector => document.querySelector(selector)
const main = find('main')
const nav = find('nav')
const progress = find('[role=status]')
const problem = find('[role=alert]')
const quickJobs = ['one', 'network', 'lists']
const titles = Object.fromEntries([...nav.children].map(item => [item.dataset.job, item.textContent]))
let state, current, working, focusAfter

function element(tag, text = '', className = '') {
    const node = document.createElement(tag)
    node.textContent = text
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

function screen(title) {
    const heading = element('h1', title)
    heading.tabIndex = -1
    focusAfter = heading
    document.title = title + ' · Proxblox'
    const top = element('div', '', 'top')
    top.append(heading)
    main.replaceChildren(top)
    return top
}

// Only one call at a time. Another request can invalidate a plan.
async function work(action) {
    if (working) return
    working = main.inert = nav.inert = true
    problem.textContent = ''
    progress.textContent = 'Loading…'
    focusAfter = null
    try {
        await action()
    } catch (error) {
        problem.textContent = error.message
        focusAfter = problem
        if (!state || !main.childElementCount) main.replaceChildren(button('Try again', init))
    } finally {
        working = main.inert = false
        nav.inert = !state?.owner
        progress.textContent = ''
        focusAfter?.focus({preventScroll: true})
        if (focusAfter?.matches('h1, [role=alert]')) window.scrollTo(0, 0)
        else focusAfter?.scrollIntoView({block: 'nearest'})
    }
}

async function request(path, body) {
    const response = await fetch('api/' + path, body && {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    })
    if (!response.ok) {
        const result = await response.json().catch(() => ({}))
        throw Error(result.error || 'Could not finish. Try again.')
    }
    return response
}

async function json(path, body) {
    return (await request(path, body)).json()
}

// Lines may arrive in pieces. Never offer a second click after an incomplete plan.
async function lines(path, body) {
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
                // Without a server the plan's last line is only advice for the command line.
                if (row.step === 'prove' && row.state === 'skip') continue
                if (row.done) last = row
                else if (row.state !== 'start') rows.push(row)
                if (row.text) progress.textContent = row.text
            }
            if (done) break
        }
        if (!last) throw Error()
    } catch {
        throw Error('The connection stopped. Check the list before trying again.')
    }
    if (!last.ok && !(path === 'check' && last.demo)) {
        throw Error(last.text || rows.filter(r => r.state === 'fail').map(r => r.text).join(' ') ||
            'Could not finish. Check the list before trying again.')
    }
    return {...last, rows}
}

async function init() {
    state = await json('state')
    find('#practice').hidden = !state.practice
    find('#account').textContent = [state.owner, state.account].filter(Boolean).join(', ')
    find('#notice').textContent = state.key === 'ok' ? '' : state.key_help || 'Add your Infoblox Portal key in the Hub.'
    if (!state.owner) {
        screen('Set up your demos')
        formFor('owner', async form => {
            await json('owner', {owner: form.elements.owner.value.trim()})
            await init()
        })
    } else if (state.busy) {
        screen('A job is running').append(button('Check again', init))
    } else await visit('demo')
}

function formFor(id, submit) {
    main.append(find('#' + id).content.cloneNode(true))
    const form = find('main form')
    form.onsubmit = event => {
        event.preventDefault()
        work(() => submit(form))
    }
    return form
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
    main.append(table)
}

function listRuns(job, rows) {
    if (!rows.length) return
    main.append(element('h2', job === 'demo' ? 'Your demos' : 'Past changes'))
    const labels = job === 'demo' ? ['Name', 'Region', 'State', 'Actions'] : ['Name', 'State', 'Actions']
    table(labels, rows.map(row => {
        const actions = element('div', '', 'actions')
        const name = row.name || row.run
        if (job === 'demo') actions.append(button('Show', () => show(row), '', name))
        actions.append(button('Clear', () => clear(job, row), 'quiet', name))
        return [name, ...(job === 'demo' ? [row.region] : []), row.text || row.state, actions]
    }))
}

async function visit(job, selected) {
    current = job
    for (const item of nav.children) {
        if (item.dataset.job === job) item.setAttribute('aria-current', 'page')
        else item.removeAttribute('aria-current')
    }
    if (job === 'one') return addOne()
    if (job === 'network' || job === 'lists') return siteChange(job)
    if (job === 'compare') {
        screen(titles.compare)
        formFor(job, compare)
        return
    }
    if (job === 'undo') {
        screen('Undo').append(button('Check again', () => visit(job)))
        const {rows, text} = await lines('history', {})
        if (text) problem.textContent = text
        if (!rows.length && text) return
        if (!rows.length) main.append(element('p', 'Nothing to undo. Jobs you run here show up in this list.'))
        else {
            table(['What', 'Job', 'When', 'Items', 'Actions'], rows.map(row => [
                row.what, row.job === 'demo' ? 'Demo' : titles[row.job], row.when, String(row.made), undoButton(row)
            ]))
        }
        return
    }
    if (job === 'servers') {
        screen('Servers').append(button('Check again', () => visit(job)))
        if (state.key !== 'ok') return
        const {rows} = await lines('servers', {})
        if (!rows.length) main.append(element('p', 'No lab servers found.'))
        else table(['Server', 'IP address', 'State', 'DNS'], rows.map(r =>
            [r.server, r.ip, r.state, r.dns ? 'DNS available' : 'No DNS']))
        return
    }
    main.replaceChildren()
    const {rows} = await lines('runs', {job})
    rows.reverse() // The CLI lists the oldest run first.
    if (job === 'demo' && rows.length) {
        if (selected === 'list' || state.key !== 'ok') {
            screen('Other demos').append(button('New demo', newDemo, 'primary'))
            listRuns(job, rows)
        } else await show(rows.find(r => r.run === selected) || rows[0])
        return
    }
    if (job === 'demo') return newDemo()
    screen(job === 'zone' ? 'Copy a DNS zone' : 'Add many')
    const form = formFor(job, plan)
    listRuns(job, rows)
    if (job === 'bulk') {
        const {file, upload} = form.elements
        const {files} = await json('files', {})
        for (const name of files) file.add(new Option(name))
        upload.onchange = () => { file.value = '' }
        file.onchange = () => { upload.value = '' }
    }
}

function undoButton(row) {
    return button('Undo', () => review('Confirm undo', {job: row.job, run: row.run, dry_run: true}),
        'quiet', row.what)
}

function siteChange(job) {
    screen(titles[job])
    const form = formFor(job, plan)
    if (job === 'lists') {
        find('#hint').textContent = 'Proxblox adds ' + state.owner + '- before the name.'
    } else {
        const {kind, range} = form.elements
        kind.onchange = () => {
            range.disabled = kind.value !== 'subnet'
            range.closest('label').hidden = range.disabled
        }
        kind.onchange()
    }
}

async function compare(form) {
    find('#comparison')?.remove()
    const {rows, text} = await lines('compare', Object.fromEntries(new FormData(form)))
    const result = element('section')
    result.id = 'comparison'
    const summary = rows.at(-1)?.state === 'ok' ? rows.pop().text : ''
    const title = element('h2', summary || text || 'Comparison')
    title.tabIndex = -1
    const list = element('ul', '', 'items')
    for (const row of rows) if (row.text) list.append(element('li', row.text))
    result.append(title, list)
    main.append(result)
    focusAfter = title
}

function addOne() {
    screen('Add one')
    const form = formFor('one', plan)
    const {kind} = form.elements
    let fields = []
    function showFields() {
        for (const field of fields) field.remove()
        fields = [...find('#' + kind.value).content.cloneNode(true).children]
        kind.closest('label').after(...fields)
    }
    kind.onchange = showFields
    showFields()
}

async function newDemo() {
    screen('New demo')
    const form = formFor('demo', plan)
    if (state.key !== 'ok') return
    const {rows} = await lines('servers', {})
    for (const {server, state, dns} of rows) {
        // Building refuses anything but an online server that runs DNS.
        const reason = state !== 'online' ? ' (not online)' : !dns ? ' (no DNS)' : ''
        const option = new Option(server + reason, server)
        option.disabled = !!reason
        form.elements.server.add(option)
    }
}

async function plan(form) {
    const fields = Object.fromEntries(new FormData(form))
    if (current === 'bulk') {
        const file = fields.upload
        delete fields.upload
        if (file.name) {
            if (!/\.csv$/i.test(file.name) || file.size > 512 * 1024) throw Error('Choose a CSV file up to 512 KB.')
            await json('files', {name: file.name, text: await file.text()})
            fields.file = file.name
        }
        if (!fields.file) throw Error('Choose a CSV file first.')
    }
    const action = {demo: 'Build demo', zone: 'Copy zone', bulk: 'Add items', one: 'Add',
        network: 'Create network', lists: 'Save list'}[current]
    await review(action, {job: current, ...fields})
}

function clear(job, row, forget) {
    const action = forget ? 'It was never made' : job === 'demo' ? 'Clear demo' : 'Clear changes'
    return review(action, {job, run: row.run, forget, dry_run: true})
}

async function review(action, fields) {
    const clearing = fields.dry_run
    const {rows, confirm} = await lines(clearing ? 'clear' : 'plan', fields)
    if (!confirm) throw Error('No changes made. Please check the plan again.')
    const previous = [...main.children]
    const title = document.title
    screen(clearing ? 'Review what will be removed' : 'Review the plan')
    const list = element('ul', '', 'items')
    for (const row of rows) if (row.text) list.append(element('li', row.text))
    const actions = element('div', '', 'actions')
    actions.append(button(action, async () => {
        screen('Working…')
        let result
        try {
            result = await lines(clearing ? 'clear' : 'start',
                clearing ? {...fields, dry_run: false, confirm} : {...fields, confirm})
        } catch (error) {
            screen('Check what happened').append(button('Check past runs', () =>
                visit(quickJobs.includes(current) ? 'undo' : current, 'list')))
            throw error
        }
        if (!clearing && quickJobs.includes(fields.job)) {
            const {kind, type, name, where, value, job} = fields
            let what, verb
            if (job === 'network') {
                what = fields.address + ' in ' + fields.space
                verb = 'Created'
            } else if (job === 'lists') {
                what = state.owner + '-' + name
                verb = 'Saved'
            } else {
                what = kind === 'record' ? type + ' record ' + (name === '@' ? '' : name + '.') + where + ' → ' + value :
                    (kind === 'reserve' ? 'reservation for ' : 'address block ') + value + ' in ' + where
                verb = 'Added'
            }
            const actions = element('div', '', 'actions')
            actions.append(element('p', verb + ' ' + what, 'ok'), undoButton({job, run: result.run, what}))
            await visit(job)
            find('.top').after(actions)
            return
        }
        await visit(current === 'undo' || quickJobs.includes(current) ? 'undo' : fields.job, result.run)
        if (clearing || fields.job !== 'demo') {
            const message = fields.forget ? 'Entry forgotten. You can clear the remaining items now.' :
                clearing ? 'Cleared.' : fields.job === 'zone' ? 'Zone copied.' : 'Items added.'
            find('.top').after(element('p', message, 'ok'))
        }
    }, 'primary'), button('Cancel', () => {
        main.replaceChildren(...previous)
        document.title = title
        focusAfter = find('h1')
    }))
    main.append(list, actions)
}

function portal(demo, kind, title) {
    if (state.practice) {
        const disabled = element('button', 'Open in Portal')
        disabled.disabled = true
        return disabled
    }
    const id = demo.links?.[kind]
    if (!/^(ipam|dns)\/[a-z_]+\/[a-zA-Z0-9-]+$/.test(id)) {
        return element('p', 'In the Portal, find ' + (kind === 'zone' ? demo.zone : demo.space), 'soft lookup')
    }
    const link = element('a', 'Open in Portal', 'link')
    link.setAttribute('aria-label', 'Open in Portal: ' + title)
    link.href = 'https://csp.infoblox.com/#/' + (kind === 'zone' ? 'dns/views/object/' : 'perspective/ipam/address_space/') + id
    link.target = '_blank'
    link.rel = 'noreferrer'
    return link
}

async function show(row, ask = false) {
    const top = screen(row.name || row.run)
    const right = element('div', '', 'right')
    right.append(button('Check again', () => show(row)), button('New demo', newDemo, 'primary'))
    top.append(button('Other demos', () => visit('demo', 'list')), right)
    const result = await lines('check', {run: row.run, ask})
    const demo = result.demo
    const status = element('p', '', 'state')
    const ready = result.ready && row.state === 'built'
    if (ready) {
        const now = new Date()
        const time = (now.getHours() % 12 || 12) + ':' + String(now.getMinutes()).padStart(2, '0')
        status.append(element('span', 'Ready to show.', 'ok'), ' ',
            element('span', 'Everything was found in the Portal at ' + time + '.', 'soft'))
    } else {
        status.append(element('span', row.state === 'built' ? 'Not ready to show.' : row.text, 'bad'))
        for (const item of result.rows) {
            if (item.state === 'fail' && item.step !== 'prove') status.append(' ' + item.text)
        }
    }
    main.append(status)
    if (state.practice) main.append(element('p', 'Practice. The Portal buttons work with a real demo.', 'soft'))
    for (const item of result.unconfirmed || []) {
        const note = element('div', '', 'actions')
        note.append(element('p', 'If you checked that ' + item.text + ' was never made, this removes only its entry from the list.'),
            button('It was never made', () => clear('demo', row, item.mark), 'quiet', item.text))
        main.append(note)
    }
    if (demo && row.state === 'built') walkthrough(demo, row, ask, result.rows.find(r => r.step === 'prove'))
    const end = element('div', '', 'end')
    end.append(button('Clear this demo', () => clear('demo', row)),
        element('span', ready ? 'Removes only the ' + demo.made + ' things it made. You see the list first.' :
            'You see the list first.', 'soft'))
    main.append(end)
}

function walkthrough(demo, row, ask, answer) {
    const columns = element('div', '', 'cols soft')
    for (const text of ['', 'Show', 'Look for', 'You could say', '']) columns.append(element('span', text))
    const list = element('ol', '', 'walk')
    function step(title, value, say, kind) {
        const item = element('li')
        const see = element('div', '', 'see')
        see.append(value)
        item.append(element('span', list.childElementCount + 1, 'number'), element('h2', title), see,
            element('p', say, 'soft'), kind === 'ask' ? button('Ask it now', () => show(row, true), '') :
                portal(demo, kind, title))
        list.append(item)
        return see
    }
    step('The site', demo.space, 'This is your ' + demo.region + ' site, separate from the others.', 'site')
    step('The addresses', demo.block, 'The whole region sits in this one block.', 'block')
    step('The DNS zone', demo.zone, 'This zone was added just for today.', 'zone')
    const names = step('The names', '', 'Here are your mail, VPN and file servers.', 'zone')
    for (const [name, ip] of demo.names) {
        const pair = element('div')
        pair.append(element('span', name), element('span', ip))
        names.append(pair)
    }
    if (demo.server && demo.names.length) {
        const [name, ip] = demo.names[0]
        const live = step('A live answer', name + ' gives ' + ip, 'I ask our lab server, and it knows the name.', 'ask')
        if (ask) {
            const reply = element('p', answer?.text || 'No answer yet. A new demo can take 2 minutes to reach the server. After that, check your VPN.',
                answer?.state === 'ok' ? 'ok' : 'bad')
            live.append(reply)
            reply.tabIndex = -1
            focusAfter = reply
        }
    }
    main.append(columns, list)
}

for (const item of nav.children) item.onclick = () => work(() => visit(item.dataset.job))
work(async () => {
    await init()
    focusAfter = null
})
