import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Hunk } from './main'
import './local.css'

let csrf = ''
const date = (value) => (value ? new Date(value * 1000).toLocaleString() : '—')
const duration = (run) =>
  run.started && run.finished ? Math.round(run.finished - run.started) + 's' : '—'
const runURL = (id) => '#runs/' + id
const progress = (run) =>
  run.cancelling && !run.finished
    ? 'Cancelling after current hunk'
    : run.status + (run.status === 'reviewing hunks' ? ' ' + run.current + ' of ' + run.total : '')

async function api(path, method = 'GET', data, signal) {
  let res
  try {
    const file = data instanceof File
    res = await fetch('/api/' + path, {
      method,
      signal,
      headers: {
        'X-CSRF-Token': csrf,
        'Content-Type': file ? 'application/octet-stream' : 'application/json',
      },
      body: file ? data : JSON.stringify(data),
    })
  } catch {
    throw Error('Cannot reach CodeMentor. Check the server and retry.')
  }
  const result = await res.json().catch(() => null)
  if (!res.ok) throw Error(result?.detail || 'Request failed. Please retry.')
  if (method === 'GET' && result === null) throw Error('CodeMentor returned an invalid response. Please retry.')
  return result
}

function useData(path, interval = 0) {
  const [state, set] = useState({})
  const [version, reload] = useState(0)
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    let timer
    async function read() {
      try {
        const data = await api(path, 'GET', undefined, controller.signal)
        if (!controller.signal.aborted) set({ path, data })
      } catch (e) {
        if (!controller.signal.aborted) set((current) => ({
          path,
          data: current.path === path ? current.data : undefined,
          error: e.message,
        }))
      }
      if (!controller.signal.aborted && interval) timer = setTimeout(read, interval)
    }
    read()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [path, interval, version])
  const refresh = () => reload((v) => v + 1)
  const { data, error } = state.path === path ? state : {}
  const warning = error ? (
    <div className="panel state" role="alert">
      {error} <button onClick={refresh}>Retry</button>
    </div>
  ) : null
  const fallback = !data && (warning || <p role="status">Loading…</p>)
  const update = (apply) => set((current) =>
    current.path === path && current.data ? { ...current, data: apply(current.data) } : current
  )
  return { data, refresh, update, fallback, warning: data ? warning : null }
}

function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef(false)
  async function perform(fn) {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    setError('')
    try {
      await fn()
    } catch (e) {
      setError(e.message)
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  return {
    busy,
    perform,
    message: error ? <p role="alert">{error}</p> : busy ? <p role="status">Working…</p> : null,
  }
}

function Pager({ page, setPage, more }) {
  return page > 1 || more ? (
    <div className="pager">
      <button disabled={page === 1} onClick={() => setPage(page - 1)}>
        Previous
      </button>
      Page {page}
      <button disabled={!more} onClick={() => setPage(page + 1)}>
        Next
      </button>
    </div>
  ) : null
}

function Settings({ session, refresh }) {
  const { account } = session
  const [editing, edit] = useState(!account)
  const action = useAction()
  function save(e) {
    e.preventDefault()
    const input = e.currentTarget.elements.namedItem('value')
    const value = input.value
    input.value = ''
    action.perform(async () => {
      await api('connection', 'PUT', { value })
      refresh()
      location.hash = 'repos'
    })
  }
  return (
    <>
      <h1>Settings</h1>
      <section className="panel box">
        <h2>GitHub connection</h2>
        {account && (
          <>
            <p>
              Connected as <strong>@{account.login}</strong> · ••••{account.suffix}
            </p>
            <p>
              Scopes reported by GitHub · {account.scopes || 'Not reported'}
              <br />
              Accepted permissions · {account.permissions || 'Not reported'}
            </p>
            {(account.scopes || '')
              .split(',')
              .map((s) => s.trim())
              .includes('repo') && <p className="banner">Full repo access is broader than needed.</p>}
            <div className="tags">
              <button disabled={action.busy} onClick={() => edit(!editing)}>
                {editing ? 'Cancel' : 'Replace'}
              </button>
              <button
                disabled={action.busy}
                onClick={() =>
                  action.perform(async () => {
                    await api('connection', 'DELETE')
                    refresh()
                    edit(true)
                  })
                }
              >
                Remove
              </button>
            </div>
          </>
        )}
        {editing && (
          <form onSubmit={save}>
            <p>
              Use a fine-grained token for selected repositories. Grant Contents read and Pull requests
              write. Automatic fixes also require Contents and Actions write.
            </p>
            <label>
              GitHub token <input type="password" name="value" autoComplete="off" required />
            </label>
            <button className="primary" disabled={action.busy}>
              Connect GitHub
            </button>
          </form>
        )}
        {action.message}
      </section>
      <section className="panel box">
        <h2>Server settings</h2>
        <p>
          Base Qwen detects the line, local rules classify the finding, and the repair adapter proposes a fix.
          <br />
          Automatic commit service · {session.commits ? 'Enabled' : 'Off'}
        </p>
      </section>
    </>
  )
}

function Repos() {
  const { data, refresh, fallback, warning } = useData('repos')
  const [q, search] = useState('')
  const [page, setPage] = useState(1)
  const rows = data?.filter((r) => r.full_name.toLowerCase().includes(q.toLowerCase())) || []
  const displayedPage = Math.min(page, Math.max(1, Math.ceil(rows.length / 12)))
  return (
    <>
      <div className="between">
        <h1>Repositories</h1>
        <button onClick={refresh}>Refresh</button>
      </div>
      <input
        type="search"
        className="search"
        aria-label="Search repositories"
        placeholder="Search repositories"
        value={q}
        onChange={(e) => {
          search(e.target.value)
          setPage(1)
        }}
      />
      {warning}
      {fallback || (
        <section className="panel list">
          {!rows.length && (
            <p className="state">No matching repositories. Check your GitHub permissions.</p>
          )}
          {rows.slice((displayedPage - 1) * 12, displayedPage * 12).map((r) => (
            <a className="row" key={r.id} href={'#repos/' + r.full_name}>
              <strong>{r.full_name}</strong>
              <small>{r.private ? 'Private' : 'Public'}　→</small>
            </a>
          ))}
        </section>
      )}
      <Pager page={displayedPage} setPage={setPage} more={rows.length > displayedPage * 12} />
    </>
  )
}

function Options({ path, session }) {
  const { data, refresh, update, fallback, warning } = useData(path)
  const action = useAction()
  if (fallback) return fallback
  const opts = data.options
  function toggle(key, label) {
    return (
      <label className="toggle">
        <input
          type="checkbox"
          disabled={action.busy}
          checked={!!opts[key]}
          onChange={(event) => {
            const checked = event.target.checked
            action.perform(async () => {
              const saved = await api(path + '/options', 'PUT', {
                rag: !!opts.rag, auto: !!opts.auto, sharing: !!opts.sharing, [key]: checked,
              })
              update((current) => ({ ...current, options: saved }))
            })
          }}
        />
        {label}
      </label>
    )
  }
  return (
    <section className="panel box">
      {warning}
      {toggle('rag', 'Use reference docs in reviews')}
      <small>Applies to new reviews. Manage uploaded files under Reference docs.</small>
      {action.message}
      {toggle('auto', 'Allow autocommit for easy fixes')}
      {!!opts.auto && (
        <p>
          Server commits {session.commits ? 'enabled' : 'disabled'} · Allowed branches:{' '}
          {data.branches.join(', ') || 'None configured'}
        </p>
      )}
      <details>
        <summary>Reference docs · {data.documents.length} / 50</summary>
        <p>Markdown, TXT, PDF or RST · up to 10 MB each</p>
        <input
          type="file"
          disabled={action.busy}
          aria-label="Upload reference document"
          accept=".md,.txt,.pdf,.rst"
          onChange={(e) => {
            const file = e.target.files[0]
            e.target.value = ''
            if (file)
              action.perform(async () => {
                await api(path + '/docs?filename=' + encodeURIComponent(file.name), 'PUT', file)
                refresh()
              })
          }}
        />
        {!data.documents.length && <p>No documents uploaded.</p>}
        {data.documents.map((d) => (
          <div key={d.digest} className="row">
            <a download href={'/api/' + path + '/docs/' + d.digest}>
              {d.name} ↓
            </a>
            <button
              disabled={action.busy}
              onClick={() => {
                if (confirm('Delete ' + d.name + ' and its indexed text?'))
                  action.perform(async () => {
                    await api(path + '/docs/' + d.digest, 'DELETE')
                    refresh()
                  })
              }}
            >
              Delete
            </button>
          </div>
        ))}
      </details>
    </section>
  )
}

function Repository({ repo, session, active }) {
  const path = 'repos/' + repo
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [selected, select] = useState(null)
  const { data, refresh, fallback, warning } = useData(path + '/pulls?' + new URLSearchParams({ q, page }))
  const action = useAction()
  const pr = data?.items.find((p) => p.number === selected)
  const duplicate =
    pr &&
    active.find((r) => r.repo === repo.toLowerCase() && r.number === pr.number && r.head === pr.head)
  return (
    <>
      <a href="#repos">← Repositories</a>
      <h1>{repo}</h1>
      <Options path={path} session={session} />
      <div className="between">
        <h2>Open pull requests</h2>
        <button onClick={refresh}>Refresh</button>
      </div>
      <form
        className="tags"
        onSubmit={(e) => {
          e.preventDefault()
          const query = e.currentTarget.elements.query.value.trim()
          if (q === query && page === 1) refresh()
          setQ(query)
          setPage(1)
          select(null)
        }}
      >
        <input
          name="query"
          type="search"
          aria-label="Pull request number or title"
          placeholder="Number or title"
        />
        <button>Search</button>
      </form>
      {warning}
      {fallback || (
        <section className="panel list">
          {!data.items.length && <p className="state">No open pull requests found.</p>}
          {data.items.map((p) => (
            <React.Fragment key={p.number}>
              <button
                className="row"
                aria-expanded={p === pr}
                onClick={() => select(p === pr ? null : p.number)}
              >
                <span>
                  #{p.number}　{p.title}
                  <small>
                    @{p.author} · {p.files ?? 'Unknown'} changed files
                  </small>
                </span>
                <small>{p.updated ? new Date(p.updated).toLocaleString() : 'Update time unavailable'}</small>
              </button>
              {p === pr && (
                <div className="selection">
                  <code>
                    {p.branch} · {p.head.slice(0, 8)}
                  </code>
                  <p>
                    {p.draft || p.fork
                      ? 'Choose a non-draft PR from this repository.'
                      : 'This review can post GitHub suggestions and commit eligible fixes if enabled.'}
                  </p>
                  <button
                    className="primary"
                    disabled={!!duplicate || p.draft || p.fork || action.busy}
                    onClick={() =>
                      action.perform(async () => {
                        const job = await api(path + '/pulls/' + p.number, 'POST', {
                          head: p.head,
                          base: p.base,
                        })
                        location.hash = runURL(job.id)
                      })
                    }
                  >
                    Run review
                  </button>{' '}
                  {duplicate && <a href={runURL(duplicate.id)}>Open active run</a>}
                  {action.message}
                </div>
              )}
            </React.Fragment>
          ))}
        </section>
      )}
      <Pager page={page} setPage={setPage} more={data?.more} />
    </>
  )
}

function Runs() {
  const [filters, setFilters] = useState({})
  const [page, setPage] = useState(1)
  const { data, fallback, warning } = useData('runs?' + new URLSearchParams({ ...filters, page }), 2000)
  function field(key, label, options) {
    const props = {
      value: filters[key] || '',
      onChange: (e) => {
        setFilters({ ...filters, [key]: e.target.value })
        setPage(1)
      },
    }
    return (
      <label>
        {label}
        {options ? (
          <select {...props}>
            <option value="">All</option>
            {options.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        ) : (
          <input {...props} type={key === 'date' ? 'date' : 'search'} />
        )}
      </label>
    )
  }
  return (
    <>
      <h1>Runs</h1>
      <div className="filters">
        {field('q', 'PR number or title')}
        {field('repo', 'Repository')}
        {field('status', 'Status', [
          'queued',
          'fetching diff',
          'reviewing hunks',
          'labelling',
          'generating fix',
          'applying',
          'done',
          'failed',
          'cancelled',
        ])}
        {field('action', 'Action', ['committed', 'suggested', 'skipped', 'failed'])}
        {field('date', 'Date')}
      </div>
      {warning}
      {fallback || (
        <div className="panel list">
          {!data.items.length && <p className="state">No reviews match this view.</p>}
          {data.items.map((r) => (
            <a key={r.id} className="row" href={runURL(r.id)}>
              <span>
                {r.repo} #{r.number} · {r.title}
                <small>
                  Started {date(r.started)} · Finished {date(r.finished)} · {duration(r)}
                </small>
                <small>
                  {r.committed} committed · {r.suggested} suggested · {r.skipped} skipped
                </small>
              </span>
              <span className="chip">{progress(r)}</span>
            </a>
          ))}
        </div>
      )}
      <Pager page={page} setPage={setPage} more={data?.more} />
    </>
  )
}

function Run({ id }) {
  const { data: r, fallback, refresh, warning } = useData('runs/' + id, 2000)
  const action = useAction()
  if (fallback) return fallback
  const refs = [...new Set(r.hunks.flatMap((h) => h.raw.references || []))]
  return (
    <>
      <a href="#runs">← Runs</a>
      <h1>{r.title}</h1>
      {warning}
      <a href={'https://github.com/' + r.repo + '/pull/' + r.number} target="_blank" rel="noreferrer">
        {r.repo} #{r.number} ↗
      </a>
      <section className="panel box">
        <div className="between">
          <h2 role="status">{progress(r)}</h2>
          {!r.finished && (
            <button
              disabled={action.busy || !!r.cancelling}
              onClick={() =>
                action.perform(async () => {
                  await api('runs/' + id + '/cancel', 'POST')
                  refresh()
                })
              }
            >
              Cancel run
            </button>
          )}
        </div>
        {action.message}
        {r.reason && <p>{r.reason}</p>}
        <p>
          RAG ·{' '}
          {r.rag
            ? refs.length
              ? 'Retrieved ' + refs.join(', ')
              : 'Enabled · no references retrieved'
            : 'Off'}
        </p>
        <details>
          <summary>Timeline</summary>
          {r.events.map((e, i) => (
            <p key={i}>
              {date(e.at)} · {e.status}
            </p>
          ))}
        </details>
      </section>
      {!r.hunks.length && (
        <p>{r.finished ? 'No hunks recorded.' : 'Findings will appear here as the review runs.'}</p>
      )}
      {r.hunks.map((h, i) => (
        <Hunk key={i} item={h} referencePath={localReferencePath} />
      ))}
    </>
  )
}

function localReferencePath(repo, id) {
  return 'repos/' + repo + '/sections/' + id
}

function Notice({ event }) {
  return (
    <a className="row" href={runURL(event.run)}>
      <span>
        {event.repo} #{event.number} · {event.status === 'fetching diff' ? 'started' : event.status}
      </span>
      <small>
        {!event.seen ? 'Unread · ' : ''}
        {date(event.at)}
      </small>
    </a>
  )
}

function Console({ session, refresh, sessionWarning }) {
  const [route, navigate] = useState(location.hash)
  const [page, ...parts] = route.slice(1).split('/')
  const tab = page || 'repos'
  const target = parts.join('/')
  const validRoute = parts.length === 0
    ? ['repos', 'runs', 'notifications', 'settings'].includes(tab)
    : (tab === 'runs' && /^[a-f0-9]{32}$/.test(target)) ||
      (tab === 'repos' && /^[a-z0-9_.-]+\/[a-z0-9_.-]+$/i.test(target) &&
        parts.every((p) => p !== '.' && p !== '..'))
  const { data, fallback, warning, refresh: update } = useData('activity', 2000)
  const action = useAction()
  const [alerts, show] = useState([])
  const last = useRef(null)
  useEffect(() => {
    function change() {
      navigate(location.hash)
      window.scrollTo(0, 0)
    }
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  useEffect(() => {
    if (!data) return
    const items = data.events.filter((e) => e.id > last.current)
    if (last.current !== null && items.length) show((old) => [...items, ...old].slice(0, 6))
    last.current = data.events[0]?.id || 0
  }, [data])
  useEffect(() => {
    if (!alerts.length) return
    const timer = setTimeout(() => show([]), 6500)
    return () => clearTimeout(timer)
  }, [alerts])
  const current = data?.active[0]
  return (
    <div className="shell">
      <a
        href="#content"
        className="skip"
        onClick={(e) => {
          e.preventDefault()
          document.querySelector('main').focus()
        }}
      >
        Skip to content
      </a>
      <aside>
        <div className="brand">
          <b>±</b> CodeMentor
        </div>
        <nav aria-label="Review console">
          {['Repos', 'Runs', 'Notifications', 'Settings'].map((label) => (
            <a
              key={label}
              href={'#' + label.toLowerCase()}
              aria-current={tab === label.toLowerCase() ? 'page' : undefined}
            >
              {label === 'Notifications' && (
                <svg
                  width="17"
                  height="17"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  aria-hidden="true"
                >
                  <path d="M5 10a7 7 0 0 1 14 0v5l2 3H3l2-3zM10 21h4" />
                </svg>
              )}
              {label}
              {label === 'Notifications' && <span aria-label="unread">{data?.unread || 0}</span>}
            </a>
          ))}
        </nav>
        <small>{session.account ? '@' + session.account.login : 'GitHub disconnected'}</small>
      </aside>
      <main key={route} tabIndex={-1} id="content">
        {sessionWarning}
        {!validRoute ? (
            <p>Page unavailable. <a href="#repos">Back to repositories</a></p>
          ) : tab === 'settings' ? (
            <Settings session={session} refresh={refresh} />
          ) : tab === 'runs' ? (
            target ? (
              <Run id={target} />
            ) : (
              <Runs />
            )
          ) : tab === 'notifications' ? (
            fallback || <>
              <div className="between">
                <h1>Notifications</h1>
                <button
                  disabled={!data.unread || action.busy}
                  onClick={() =>
                    action.perform(async () => {
                      await api('read/' + data.events[0].id, 'POST')
                      update()
                    })
                  }
                >
                  Mark all read
                </button>
              </div>
              {action.message}
              {warning}
              <section className="panel list">
                {data.events.length ? (
                  data.events.map((e) => <Notice key={e.id} event={e} />)
                ) : (
                  <p className="state">No notifications yet.</p>
                )}
              </section>
            </>
          ) : !session.account ? (
            <>
              <h1>Repositories</h1>
              <section className="panel box">
                <h2>Connect your GitHub account</h2>
                <p>Choose a repository and review its open pull requests.</p>
                <a href="#settings">Connect GitHub →</a>
              </section>
            </>
          ) : target ? (
            <Repository repo={target} active={data?.active || []} session={session} />
          ) : (
            <Repos />
          )}
      </main>
      <div className="statusbar">
        {current ? (
          <a href={runURL(current.id)}>
            {current.repo} #{current.number} · {progress(current)} · {data.active.length - 1} queued
          </a>
        ) : (
          data ? 'No active review' : 'Review status unavailable'
        )}
      </div>
      <div aria-live="polite" className="toasts">
        {alerts.map((e) => (
          <Notice key={e.id} event={e} />
        ))}
      </div>
    </div>
  )
}

function App() {
  const { data, refresh, fallback, warning } = useData('session')
  if (fallback) return fallback
  csrf = data.csrf
  return <Console key={data.account?.login || 'disconnected'} session={data} refresh={refresh} sessionWarning={warning} />
}
createRoot(document.getElementById('root')).render(<App />)
