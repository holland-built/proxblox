// Run node page_mock.mjs and open /?case=partial (or combine cases with commas).
import {createServer} from 'node:http'
import {readFile} from 'node:fs/promises'
import {setTimeout as wait} from 'node:timers/promises'
import {randomUUID} from 'node:crypto'

const types = {'/': 'text/html', '/app.js': 'text/javascript', '/style.css': 'text/css', '/inter.woff2': 'font/woff2'}
const names = ['www', 'mail', 'app', 'vpn', 'files'].map((name, i) => [name, '192.0.2.' + (10 + i)])
const uuid = '/00000000-0000-4000-8000-00000000000'
const links = {site: 'ipam/ip_space' + uuid + 1, block: 'ipam/address_block' + uuid + 2, zone: 'dns/auth_zone' + uuid + 3}
const servers = ['online', 'error', 'online'].map((state, i) => ({
    server: 'demo-' + (250 + i), state, ip: '192.0.2.' + (i + 1), dns: i !== 2
}))

// One local browser at a time. Reset only on a new scenario.
function scenario(cases) {
    const has = name => cases.split(',').includes(name)
    const runs = {demo: [], zone: [], bulk: [], one: [], network: [], lists: []}
    let owner = has('no-owner') ? '' : 'demo'
    let uncertain = has('unconfirmed')
    const files = new Map()
    const key = has('no-key') ? 'missing' : has('rejected') ? 'rejected' : has('offline') ? 'unreachable' : 'ok'
    let serial = 0, pending
    function build({job, name, region, server, file, to_zone}, partial = false) {
        const run = 'run-' + ++serial
        const row = {run, name: name || file || to_zone, region: region || '', server,
            state: partial ? 'partial' : 'built', text: partial ? 'Stopped part way, 3 left to clear' : 'Built'}
        runs[job].push(row)
        return run
    }
    if (!has('empty') && owner) {
        if (has('five')) for (const name of ['blue', 'amber', 'sky', 'elm'])
            build({job: 'demo', name, region: 'Europe'})
        build({job: 'demo', name: has('long') ? 'very-long-demonstration-site' : 'demo-site',
            region: 'Americas', server: has('no-server') ? '' : servers[0].server}, has('partial') || uncertain)
        if (has('clearing')) Object.assign(runs.demo[0], {state: 'clearing', text: 'Clear stopped part way, 2 left'})
        if (has('unreadable')) Object.assign(runs.demo[0], {state: 'partial', name: '', text: 'Run record cannot be read.'})
    }
    return async (path, body, res) => {
        const json = data => res.end(JSON.stringify(data))
        const error = message => { res.statusCode = 400; json({error: message}) }
        if (path === '/api/state') return json({owner, key, version: '1.0.0', busy: has('busy'),
            account: 'SE Americas account', practice: has('practice'),
            key_help: key === 'missing' ? 'Add your Infoblox Portal key in the Hub.' :
                key === 'rejected' ? 'The Portal rejected your key.' : 'The Portal is unreachable.'})
        if (path === '/api/owner') return json({owner: owner = body.owner})
        if (path === '/api/files') {
            if (body.name && body.text) files.set(body.name, body.text)
            return json({files: [...files.keys()]})
        }
        res.setHeader('Content-Type', 'application/x-ndjson')
        const line = data => res.write(JSON.stringify(data) + '\n')
        const done = data => res.end(JSON.stringify({done: true, ok: true, ...data}) + '\n')
        const {job = 'demo', run, forget, dry_run, confirm, ...fields} = body
        const row = runs[job]?.find(r => r.run === run)
        const previous = pending
        pending = null
        if (path === '/api/compare') {
            line({state: 'skip', text: 'Extra subnet 198.51.100.0/24.'})
            line({state: 'ok', text: 'One difference.'})
            return done()
        }
        if (path === '/api/history') {
            for (const [job, records] of Object.entries(runs)) {
                for (const row of records) line({job, run: row.run, what: row.name, made: 1, when: '2026-01-01 09:42:00'})
            }
            return done()
        }
        if (path === '/api/runs') {
            runs[job].forEach(line)
            return done()
        }
        if (path === '/api/servers') {
            if (!has('no-hosts')) servers.forEach(line)
            return done()
        }
        if (path === '/api/check' && row) {
            if (has('unreadable')) {
                line({step: 'check', state: 'fail', text: row.text})
                return done({ok: false, ready: false})
            }
            const ready = row.state === 'built' && !has('changed')
            const {name, region, server} = row
            if (has('changed')) line({step: 'block', state: 'fail', text: 'The address block changed.'})
            if (body.ask) line({step: 'prove', state: has('dns-fail') || has('wrong') ? 'fail' : 'ok',
                text: has('dns-fail') ? 'No answer from this laptop. You may need a VPN.' :
                    has('wrong') ? 'Wrong answer from the server.' : 'The server answered with 192.0.2.10.'})
            return done({ready, run, unconfirmed: uncertain ? [{mark: 'mark-1', text: 'DNS zone'}] : [],
                demo: {name, region, space: owner + '-' + name, block: '192.0.2.0/24', zone: name + '.lab.example.com',
                    names: row.state === 'built' ? names : [], server, ip: servers[0].ip,
                    made: row.state === 'built' ? 8 : 3, links}})
        }
        const signature = JSON.stringify({job, run, forget, fields})
        if (path === '/api/plan' || (path === '/api/clear' && dry_run === true && row)) {
            if (!run && job === 'bulk' && !files.has(fields.file)) return error('Choose a file.')
            if (forget && (!uncertain || forget !== 'mark-1')) return error('Unknown item.')
            line({state: 'ok', text: forget ? 'Drop the unconfirmed entry.' : run ? 'Remove ' + row.name :
                job === 'demo' ? 'IP space for ' + fields.name : job === 'zone' ? 'Copy to ' + fields.to_zone :
                job === 'bulk' ? 'Add from ' + fields.file : 'Add ' + fields.name})
            if (has('invalid')) {
                line({state: 'fail', text: 'This name is already in use.'})
                return done({ok: false})
            }
            pending = {signature, confirm: randomUUID()}
            return done({confirm: pending.confirm})
        }
        if (!previous || signature !== previous.signature || confirm !== previous.confirm) return error('Plan again.')
        if (path === '/api/clear' && dry_run === false && row) {
            if (forget) uncertain = false
            else runs[job].splice(runs[job].indexOf(row), 1)
            return done({run})
        }
        if (path === '/api/start' && !run) {
            line({state: 'start', text: 'Making the first item…'})
            if (has('slow')) await wait(1200)
            if (has('error')) return res.end('{"state":"fail"')
            return done({run: build(body)})
        }
        error('Unknown request.')
    }
}

export function mock() {
    let respond = scenario('')
    return createServer(async (req, res) => {
        const {pathname, searchParams} = new URL(req.url, 'http://localhost')
        res.setHeader('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'")
        res.setHeader('Cache-Control', 'no-store')
        if (pathname === '/' && searchParams.has('case')) respond = scenario(searchParams.get('case'))
        if (Object.hasOwn(types, pathname)) {
            try {
                const data = await readFile(new URL('../web' + (pathname === '/' ? '/index.html' : pathname), import.meta.url))
                res.setHeader('Content-Type', types[pathname])
                return res.end(data)
            } catch { res.statusCode = 404; return res.end('Page missing') }
        }
        if (pathname === '/favicon.ico' || pathname === '/icon.svg') { res.statusCode = 204; return res.end() }
        res.setHeader('Content-Type', 'application/json')
        if (pathname === '/healthz') return res.end('{"ok":true}')
        let body = ''
        for await (const chunk of req) body += chunk
        await respond(pathname, JSON.parse(body || '{}'), res)
    }).listen(18090, '127.0.0.1')
}
if (import.meta.main) mock()
