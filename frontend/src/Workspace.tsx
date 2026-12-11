import { useEffect, useState } from 'react'
import { api, request } from './api'
import type { AdminWebhookDelivery } from './types'
import './workspace.css'

export function repositoryPath(repo: string) {
  return '/api/admin/github/repositories/' + repo.split('/').map(encodeURIComponent).join('/')
}

export function validRepo(value: string) {
  return /^[\w.-]{1,100}\/[\w.-]{1,100}$/.test(value) && !value.split('/').some(part => part === '.' || part === '..')
}

export function lastRepo() {
  try { return localStorage.getItem('critique.repository') || '' } catch { return '' }
}

export function remember(repo: string) {
  try { localStorage.setItem('critique.repository', repo) } catch { /* Storage is optional. */ }
}

type DocumentInfo = { name: string; digest: string; count: number }

export function Knowledge({ repositories }: { repositories: { full_name: string }[] }) {
  const [repo, setRepo] = useState(lastRepo)
  const [docs, setDocs] = useState<DocumentInfo[]>([])
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const path = repositoryPath(repo) + '/documents'

  useEffect(() => {
    let live = true
    setDocs([])
    setError('')
    setStatus('')
    if (!validRepo(repo)) return
    setStatus('Loading documents…')
    request<DocumentInfo[]>(path, { credentials: 'include' }).then(items => {
      if (live) { setDocs(items); setStatus('') }
    }).catch(() => {
      if (live) { setStatus(''); setError('Unable to read documents. Check your administrator session.') }
    })
    return () => { live = false }
  }, [path, repo])

  async function change(file?: File, doc?: DocumentInfo) {
    if (!validRepo(repo) || busy) return
    if (file && file.size > 5 * 1024 * 1024) { setError('Choose a document up to 5 MiB.'); return }
    if (doc && !window.confirm('Remove ' + doc.name + ' from ' + repo + '?')) return
    if (file && docs.some(item => item.name === file.name) && !window.confirm('Replace ' + file.name + '?')) return
    setBusy(true)
    setError('')
    setStatus(file ? 'Extracting and indexing ' + file.name + '…' : 'Removing document…')
    try {
      const items = await request<DocumentInfo[]>(file ? path + '?name=' + encodeURIComponent(file.name) : path + '/' + doc?.digest, {
        method: file ? 'PUT' : 'DELETE', credentials: 'include', body: file,
        headers: { 'Content-Type': 'application/octet-stream' },
      })
      setDocs(items)
      remember(repo)
      setStatus(file ? 'Indexed ' + file.name : 'Removed ' + doc?.name)
    } catch (e) {
      setStatus('')
      setError(e instanceof Error ? e.message : 'Document update failed.')
    } finally { setBusy(false) }
  }

  return <section className="panel workspace-panel">
    <h1>Project knowledge</h1>
    <p>Local Qwen can reference these documents during reviews of the selected repository.</p>
    <label>Repository
      <select value={repo} disabled={busy} onChange={e => { setRepo(e.target.value); remember(e.target.value) }}>
        <option value="">Select a repository</option>
        {[...new Set([repo, ...repositories.map(r => r.full_name)])].filter(Boolean).map(r => <option key={r}>{r}</option>)}
      </select>
    </label>
    {!repositories.length && <p>Connect GitHub in GitHub Integration to discover repositories.</p>}
    {validRepo(repo) && <>
      <label>Upload or replace a document
        <input type="file" accept=".txt,.md,.markdown,.docx,.pdf" disabled={busy || status === 'Loading documents…'}
          onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void change(file) }} />
      </label>
      <p>Markdown, UTF-8 text, DOCX or text PDF · 5 MiB maximum. Upload the same filename to update it.</p>
      <p role="status">{status}</p>
      {!docs.length && !error && !busy && !status && <p>No project documents yet. Reviews can run without them.</p>}
      {docs.map(doc => <div className="pull-line" key={doc.digest}>
        <div><strong>{doc.name}</strong><small>{doc.count} indexed sections</small></div>
        <button className="secondary-button" disabled={busy} onClick={() => change(undefined, doc)}>Remove</button>
      </div>)}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>
}

type Preview = {
  head: string; base: string; title: string; state: string; draft: boolean; truncated: boolean
  files: { filename: string; status: string; additions: number; deletions: number }[]
}

export function PreviewPanel({ repo, number, notify }: { repo: string; number: number; notify: (message: string) => void }) {
  const [data, setData] = useState<Preview>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState(false)
  const path = repositoryPath(repo) + '/pulls/' + number
  useEffect(() => {
    let live = true
    request<Preview>(path + '/preview', { credentials: 'include' })
      .then(value => { if (live) setData(value) })
      .catch(e => { if (live) setError(e.message) })
    return () => { live = false }
  }, [path])

  async function submit() {
    if (!data || busy || sent) return
    if (!window.confirm('Review ' + repo + ' #' + number + ' at ' + data.head.slice(0, 8) +
      '? This can publish GitHub suggestions and push fixes to the PR branch when policy and all six gates allow.')) return
    setBusy(true)
    setError('')
    try {
      const result = await request<{ duplicate: boolean; status: string }>(path + '/run', {
        method: 'POST', credentials: 'include', body: JSON.stringify({ head: data.head, base: data.base }),
      })
      setSent(true)
      notify(repo + ' #' + number + (result.duplicate ? ' · Already submitted' : ' · Review submitted'))
    } catch (e) { setError(e instanceof Error ? e.message : 'Review could not start.') }
    finally { setBusy(false) }
  }

  return <section className="pr-preview">
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading changed files…</p>}
    {data && <>
      <strong>{data.title} · {data.head.slice(0, 8)}</strong>
      {data.files.map(f => <p key={f.filename}><code>{f.filename}</code> · {f.status} · +{f.additions} / −{f.deletions}</p>)}
      {!data.files.length && <p>No changed files.</p>}
      {data.truncated && <p>Partial file list. Review limits apply.</p>}
      {data.state === 'open' && !data.draft && !!data.files.length && <>
        <p>Publishes suggestions and can commit eligible fixes under your repository policy.</p>
        <button type="button" className="primary-button" disabled={busy || sent} onClick={submit}>
          {sent ? 'Submitted' : busy ? 'Submitting…' : 'Review and fix'}
        </button>
      </>}
    </>}
  </section>
}

export function Notifications({ banner, history }: { banner: string; history: () => void }) {
  const [jobs, setJobs] = useState<AdminWebhookDelivery[]>()
  const [error, setError] = useState(false)
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const result = await api.adminWebhookDeliveries()
        if (live) { setJobs(result.deliveries); setError(false) }
      } catch { if (live) setError(true) }
      if (live) timer = setTimeout(refresh, 3000)
    }
    refresh()
    return () => { live = false; clearTimeout(timer) }
  }, [])
  return <section className="panel workspace-panel">
    <div className="pull-toolbar"><h1>Notifications</h1><button className="secondary-button" onClick={history}>Review history</button></div>
    {banner && <p>{banner}</p>}
    {error ? <p role="alert">Unable to refresh. Check your administrator session.</p> :
      <div aria-live="polite">
        {!jobs && <p>Loading reviews…</p>}
        {jobs?.length === 0 && <p>No automated reviews yet.</p>}
        {jobs?.map(job => <article className="pull-line" key={job.delivery_id}>
          <div><strong>{job.repository} #{job.pr_number} · {job.status}</strong>
            {job.failure_code && <p>{job.failure_code}</p>}
            {job.actions.map(action => <p key={action.action_id}>
              {action.action_type === 'autonomous_fix' ? 'Automatic fix' : action.action_type === 'review_comment' ? 'Suggestion' : 'Hunk review'}
              {' · '}{action.publication_status} {action.commit_sha?.slice(0, 8)} {action.failure_code}
            </p>)}
          </div>
        </article>)}
      </div>}
  </section>
}
