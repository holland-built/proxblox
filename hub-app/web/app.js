'use strict'

const find = selector => document.querySelector(selector)
const main = find('main')
const nav = find('nav')
const progress = find('[role=status]')
const problem = find('#problem')
const kept = new Map() // What was typed on each page, so Back never loses it.
// call: the open demo. null until one is chosen, '' when the person chose none.
let serverPicked, unreadable, state, made = [], call = sessionStorage.getItem('call'), working, again, focusAfter, said, quietNotes = localStorage.quietNotes === '1'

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
const ABOUT = [[/^DNS zone|the same zone/, 'where zone to_zone'], [/IP space/, 'where space'], [/already there|in no network/, 'value'],
    [/DHCP range/, 'range'], [/overlaps/, 'address'], [/not a valid|is not an? /, 'value'], [/another name|a name in a zone/, 'name']]

function showProblem(error) {
    const form = find('main form')
    const text = error.message
    const names = error.field || ABOUT.find(([pattern]) => pattern.test(text))?.[1] || ''
    const input = form && names.split(' ').map(name => form.elements[name]).find(node => node?.closest)
    if (!input) {
        problem.textContent = text
        focusAfter = problem
        return
    }
    const note = element('p', text, 'bad wrong')
    note.id = 'wrong'
    input.closest('label').after(note)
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
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    })
    if (!response.ok) {
        const result = await response.json().catch(() => ({}))
        throw Object.assign(Error(result.error || 'Could not finish. Try again.'), {field: result.field, refused: true})
    }
    return response
}

async function json(path, body) {
    return (await request(path, body)).json()
}

// Lines may arrive in pieces. Never offer a second click after an incomplete plan.
async function lines(path, body = {}) {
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
                if (row.text && row.step && row.state !== 'fail') progress.textContent = row.text
            }
            if (done) break
        }
        if (!last) throw Error()
    } catch {
        throw Error('The connection stopped. Look at Undo before you try again: part of it may be done.')
    }
    if (!last.ok && !(path === 'check' && last.demo)) {
        const faults = rows.filter(row => row.state === 'fail').map(row => row.text)
        throw Error(last.text || plain(faults) || 'Could not finish. Look at Undo before you try again.')
    }
    return {...last, rows}
}

// The command line names its own commands. Here there are buttons.
const human = text => text.replace(/ Run clear again later\. Only if.*$/s, ' Try Undo again later.')
    .replace(/run clear again\.$/, 'undo it again.').replace(/ Run clear without --forget\./, ' Undo it again.')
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
const PAGES = {demos, all, new: newDemo, demo: run => show(run), change, 'old-zone': oldZone, undo, name: rename}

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
    if (state.busy) {
        screen('A job is running')
        main.append(element('p', 'Wait for it to finish, then look again.'), button('Look again', start, ''))
        return
    }
    const name = state.owner && Object.hasOwn(PAGES, page) ? page : state.owner ? 'demos' : 'new'
    const tab = ['change', 'old-zone'].includes(name) ? 'change' : name === 'undo' ? 'undo' : name === 'name' ? '' : 'demos'
    for (const item of nav.children) {
        if (item.hash === '#/' + tab) item.setAttribute('aria-current', 'page')
        else item.removeAttribute('aria-current')
    }
    await load()
    await PAGES[name](...rest)
}

// Everything made here and not undone yet, newest first. Also feeds the pick lists.
async function load() {
    made = []
    if (!state.owner) return
    const {rows, text} = await lines('history')
    made = rows
    unreadable = text
    if (text) problem.textContent = text
    if (call !== '' && !demosMade().some(row => row.run === call)) call = demosMade()[0]?.run ?? null
    for (const [id, field] of [['zones', 'zone'], ['spaces', 'space']]) {
        const names = made.map(row => row.job === 'zone' && field === 'zone' ? row.what && row.text.split(',')[0] : row[field])
        find('#' + id).replaceChildren(...[...new Set(names.filter(Boolean))].map(name => new Option('', name)))
    }
}

const demosMade = () => made.filter(row => row.job === 'demo')
const open = () => made.find(row => row.run === call)
const during = run => made.filter(row => row.call === run).reverse()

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

async function demos() {
    if (!demosMade().length) return newDemo()
    if (state.key !== 'ok') return all()
    await show(call || demosMade()[0].run)
}

function all() {
    const rows = demosMade()
    screen('All my demos', group('right', link('New demo', 'new', 'link primary')))
    if (!rows.length) return main.append(element('p', 'You have no demos.'))
    main.append(table(['Name', 'Made', 'State', ''], rows.map(row => [
        row.what, when(row), row.state === 'built' ? 'Ready' : 'Stopped part way',
        group('actions', link('Open', 'demo/' + row.run, 'link', row.what), undoDemo(row, 'quiet'))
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
    reserve: ['Reserved addresses', '192.0.2.40 printer\n192.0.2.41 camera', 'One per line: the address, then a label if you like. Each must be inside a subnet.'],
    block: ['Address blocks', '198.51.100.0/25 branch\n198.51.100.128/25 warehouse', 'One per line: the block, then a name.']}
const inBlock = demo => demo?.block ? ' This demo has ' + demo.block + '.' : ''

const JOBS = {
    name: {label: 'Add a DNS name', job: 'one', send: {kind: 'record'}, action: 'Add name', focus: 'name', fields: () => [
        ZONE, {name: 'name', label: 'Name', hint: 'Only the first part, such as loans. Use @ for the zone itself.'},
        {name: 'type', label: 'Type', options: Object.keys(POINTS)}, {name: 'value', label: 'Points to', hint: POINTS.A}],
        ready: form => {
            const hint = form.elements.value.closest('label').nextElementSibling
            form.elements.type.onchange = () => { hint.textContent = POINTS[form.elements.type.value] }
            form.elements.type.onchange()
        }},
    reserve: {label: 'Reserve an IP', job: 'one', send: {kind: 'reserve'}, action: 'Reserve address', focus: 'value', fields: () => [
        {...SPACE, name: 'where'}, {name: 'value', label: 'Address', hint: 'It must be inside a subnet. Add a subnet first if there is none.'},
        {name: 'name', label: 'Label (optional)', optional: true}]},
    subnet: {label: 'Add a subnet with DHCP', job: 'network', send: {kind: 'subnet'}, action: 'Add subnet', focus: 'address', fields: demo => [
        SPACE, {name: 'address', label: 'Subnet and size', hint: 'Such as 192.0.2.128/25.' + inBlock(demo)}, {name: 'name', label: 'Name', hint: 'Such as Boston office.'},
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

function change(id = 'name') {
    const job = JOBS[id] || JOBS[id = 'name']
    const demo = open()
    screen('Make changes')
    const menu = element('nav', Object.entries(JOBS).map(([name, {label}]) => {
        const item = link(label, 'change/' + name, '')
        if (name === id) item.setAttribute('aria-current', 'page')
        return item
    }), 'jobs')
    menu.setAttribute('aria-label', 'Changes')
    const key = 'change/' + id + '/' + call
    const specs = job.fields(demo).map(spec => spec.from && demo ? {...spec, value: demo[spec.from]} : spec)
    const form = makeForm(key, specs, 'See the plan', async values => {
        const body = {job: job.job, ...job.send, ...(job.prepare ? await job.prepare(values) : values), ...(call ? {call} : {})}
        await review(body, {title: 'Check before you ' + job.action.toLowerCase().replace(/^(\w+).*/, '$1'), action: job.action, verb: job.verb,
            pasted: job.job === 'bulk' && !values.upload?.name && !/^kind,/i.test(values.text),
            done: async (row, rows, run) => {
                kept.delete(key)
                await load()
                const after = made.find(item => item.run === run)
                const note = after ? group('done', element('p', summary(after), 'ok'), undoOne(after), ...oldZoneLink(after)) :
                    element('p', 'Nothing needed changing.', 'ok')
                await go(call ? 'demo/' + call : 'change/' + id, note)
            }})
    })
    const box = element('section', element('h2', job.label))
    if (demosMade().length) {
        const pick = control({name: 'call', label: 'For', options: [...demosMade().map(row => [row.run, row.what]), ['', 'No demo']]}, call)
        pick[0].className = 'for'
        pick[0].firstElementChild.onchange = event => {
            choose(event.target.value)
            work(visit)
        }
        box.append(...pick)
    }
    if (job.note) box.append(element('p', job.note, 'note'))
    box.append(form)
    main.append(group('split', menu, box))
    job.ready?.(form, demo)
    const first = [...form.elements].find(node => node.required && !node.value) || form.elements[job.focus]
    if (document.activeElement !== document.body) focusAfter = first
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
    screen(demosMade().length ? 'New demo' : 'Prepare a customer demo', ...(demosMade().length ? [group('right', link('All my demos', 'all'))] : []))
    main.append(element('p', 'Proxblox builds a throwaway demo in the Infoblox Portal: a site, a block of addresses, a DNS zone and five names. You get a script for the call. Afterwards one button removes it all.', 'intro'))
    let ready
    const specs = [
        ...(state.owner ? [] : [{name: 'owner', label: 'Your initials', hint: 'They go in front of everything you make, so it is clear whose it is.'}]),
        {name: 'name', label: 'Customer or call name', hint: ' '},
        {name: 'region', label: 'Region', options: REGIONS},
        {name: 'server', label: 'Lab server', options: [['', 'None']], hint: 'It gives a live DNS answer in the demo.'}]
    const form = makeForm('new', specs, 'See the plan', async values => {
        await (ready || begin())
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
    const {owner, name, server} = form.elements
    // A server is named after its owner, so the list can only be read once the initials are saved.
    async function begin() {
        if (!state.owner) {
            await json('owner', {owner: owner.value.trim()}).catch(error => { throw Object.assign(error, {field: 'owner'}) })
            state.owner = owner.value.trim()
            find('#owner').textContent = state.owner
            find('#owner').hidden = false
            for (const item of nav.children) item.removeAttribute('data-off')
            owner.closest('label').nextElementSibling.remove()
            owner.closest('label').remove()
            describe()
        }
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
        server.value = serverPicked && old !== undefined ? old : usable[0]?.value ?? ''
        server.onchange = () => { serverPicked = true }
        if (!usable.length) server.closest('label').nextElementSibling.textContent = 'None of your lab servers can answer now, so the demo has no live DNS answer.'
    }
    function describe() {
        const short = slug(name.value)
        name.closest('label').nextElementSibling.textContent = short ? 'It will be called ' + (state.owner ? state.owner + '-' : '') + short + '.' : 'Such as Acme Bank.'
    }
    form.addEventListener('input', describe)
    describe()
    main.append(form)
    if (state.owner) await begin()
    else owner.onchange = () => {
        ready = begin().finally(() => { progress.textContent = '' })
        ready.catch(error => {
            ready = null
            clearProblem()
            showProblem(error)
        })
    }
    if (state.key === 'ok') focusAfter = owner?.isConnected ? owner : name
}

function rename() {
    screen('Your initials')
    if (made.length) {
        main.append(element('p', 'Your initials are part of everything you made. Undo it first, then you can change them.'), link('See Undo', 'undo'))
        return
    }
    const form = makeForm('name', [{name: 'owner', label: 'Initials', value: state.owner, hint: 'Use 2 to 20 letters, digits or hyphens.'}], 'Save', async ({owner}) => {
        await json('owner', {owner})
        history.replaceState(null, '', '#/demos')
        await start()
    })
    main.append(form)
}

// ---- check, then do ----
// fields go to the plan and the same fields to the job, with the one-use answer the plan gave.
async function review(fields, {title, action, verb = 'added', path = 'plan', pasted, word, done}) {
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
        throw error
    }
    if (again) return // Back was pressed while the plan was made.
    const {rows, confirm} = plan
    if (!confirm) throw Error('Nothing was changed. Please check the plan again.')
    history.pushState(null, '', location.hash)
    screen(title)
    const wanted = rows.filter(row => row.text && row.step !== 'prove' && (clearing ? /^Would /.test(row.text) : row.state === 'ok'))
    const things = wanted.filter(row => clearing || fields.job !== 'zone' || row.step !== 'zone').map(row => tidy(row.text))
    const removed = wanted.filter(row => row.text.startsWith('Would remove ')).length
    const zones = wanted.length - things.length
    const total = zones ? 'A new zone will be made with ' + count(things.length, 'record') + '.' :
        fields.job === 'retag' && !clearing ? count(things.length, 'address block') + ' in ' + fields.space + ' will be changed.' :
        !clearing ? count(things.length, 'thing') + ' will be ' + verb + '.' :
            [removed && count(removed, 'thing') + ' will be removed', things.length > removed && count(things.length - removed, 'thing') + ' will be put back as before'].filter(Boolean).join(' and ') + '.'
    const notes = rows.filter(row => row.text && (clearing ? !wanted.includes(row) : row.state === 'skip') && !['prove', 'count', 'confirm'].includes(row.step) || row.step === 'prove' && row.state === 'ok')
        .map(row => row.text.replace(/^(\w+): (\d+) to copy$/, '$2 $1 records'))
    if (word) main.append(element('p', things[0], 'big'), ...(notes.length ? [element('h2', 'Good to know'), items(notes)] : []))
    else {
        main.append(element('p', wanted.length ? total : 'Nothing needs changing.', 'big'))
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
    main.append(group('actions', act, button('Cancel', () => history.back())))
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
    if (row.state !== 'built') return ['Stopped part way', row.what + '. Undo it, then try again.', '']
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
    const verb = {lists: 'Saved ', zone: 'Copied. New zone: ', retag: '', one: 'Added ', network: 'Added ', bulk: 'Added '}[row.job]
    return row.job === 'bulk' ? 'Added ' + count(row.made, 'item') + '.' : row.job === 'retire' ? look + '.' : verb + look + '.'
}

const undoOne = row => button('Undo', () => review({job: row.job, run: row.run}, {
    title: 'Check what will be undone', action: 'Undo', path: 'clear',
    done: async (fields, rows) => {
        const stays = rows.filter(item => /left alone: /.test(item.text)).map(item => item.text)
        const note = group('', element('p', (stays.length ? 'Undone, except for this: ' : 'Undone: ' + told(row)[1] + '.'), 'ok'), ...(stays.length ? [items(stays)] : []))
        await load()
        await go(row.call && made.some(item => item.run === row.call) && !location.hash.includes('undo') ? 'demo/' + row.call : 'undo', note)
    }
}), 'quiet', row.what)

const oldZoneLink = row => row.job === 'zone' && row.state === 'built' && !row.text.endsWith(', which was deleted') && !made.some(item => item.job === 'retire' && item.what.includes(row.what.replace('copy of ', '') + ' in view')) ?
    [link('Old zone…', 'old-zone/' + row.run, 'quiet', row.what)] : []

function undo() {
    screen('Undo')
    if (!made.length) {
        if (!unreadable) main.append(element('p', 'Nothing to undo. Nothing you made here is left.'))
        return
    }
    const list = rows => table(['What', 'When', ''], rows.map(row => [told(row)[1] || row.what, when(row), group('actions', ...oldZoneLink(row), undoOne(row))]))
    for (const demo of demosMade()) {
        const rows = made.filter(row => row.call === demo.run)
        main.append(group('top', element('h2', demo.what), undoDemo(demo)),
            element('p', count(demo.made, 'thing') + ' built ' + when(demo).replace('Today', 'today') + (rows.length ? ', and these changes since. The button undoes it all.' : '.'), 'soft'))
        if (rows.length) main.append(list(rows))
    }
    const rest = made.filter(row => row.job !== 'demo' && !demosMade().some(demo => demo.run === row.call))
    if (rest.length) main.append(...(demosMade().length ? [element('h2', 'Not part of a demo')] : []), list(rest))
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

// ask: true for the first name, or the name and address of one added since.
async function show(run, ask = false) {
    const row = demosMade().find(item => item.run === run)
    if (!row) return demosMade().length ? all() : newDemo()
    choose(run)
    screen(row.what, undoDemo(row), group('right', link('All my demos', 'all'), link('New demo', 'new')))
    const result = await lines('check', {run, ask: !!ask, ...(ask.name ? ask : {})})
    const {demo} = result
    const built = row.state === 'built'
    const status = element('p', '', 'state')
    if (result.ready && built) status.append(element('span', 'Ready to show.', 'ok'), ' ', element('span', 'Everything was found in the ' + where() + ' at ' + clock(new Date()) + '.', 'soft'))
    else {
        status.append(element('span', built ? 'Not ready to show.' : row.state === 'clearing' ? 'Undo stopped part way. Undo this demo again to finish.' : 'The build stopped part way. Undo this demo and build it again.', 'bad'))
        const faults = result.rows.filter(item => item.state === 'fail' && item.step !== 'prove').map(item => item.text.replace(/\.?$/, '.'))
        status.append(' ' + faults.slice(0, 2).join(' ') + (faults.length > 2 ? ' And ' + (faults.length - 2) + ' more.' : ''))
    }
    status.append(' ', button('Check again', visit))
    main.append(status)
    for (const item of result.unconfirmed || []) {
        main.append(group('actions', element('p', 'If you checked that ' + item.text + ' was never made, this removes only its entry from the list.'),
            button('It was never made', () => review({job: 'demo', run, forget: item.mark}, {title: 'Check the entry', action: 'It was never made', path: 'clear',
                done: () => go('demo/' + run, element('p', 'The entry is gone. You can undo the rest now.', 'ok'))}), 'quiet', item.text)))
    }
    if (demo && built) script(demo, row, ask, result.rows.find(item => item.step === 'prove'))
}

function script(demo, row, ask, answer) {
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
        const [title, look, say] = told(item)
        const inside = look.includes(demo.zone) && item.job === 'one' ? 'zone' : look.includes(' in ' + demo.space) ? 'block' : ''
        // An address record in the demo's zone can be asked for, as the first name can.
        const [, name, value] = demo.server && look.match(/^(\S+) → (\d+\.\d+\.\d+\.\d+)$/) || []
        const host = name?.endsWith('.' + demo.zone) && name.slice(0, -demo.zone.length - 1)
        const see = step(title, look, say, host ? button('Ask it now', () => show(row.run, {name: host, value}), '', title) : inside && portal(demo, inside, title),
            ...oldZoneLink(item), undoOne(item))
        if (host && ask.name === host) reply(see)
    }
    main.append(group('ask', element('h2', 'If they ask'), link('Add a name', 'change/name', 'link'), link('Add a network', 'change/subnet', 'link'),
            link('Save a block list', 'change/list', 'link'), link('Add many names', 'change/many', 'link'), link('Copy a zone', 'change/copy', 'link')),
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
