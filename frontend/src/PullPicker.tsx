import { lastRepo, remember, PreviewPanel, repositoryPath, validRepo } from './Workspace'
import { useState } from 'react'
import { api, ApiError, request, type PullPage } from './api'
import './PullPicker.css'

type Props = {
  repositories: { full_name: string }[]
  busy: boolean
  discovering: boolean
  discover: () => void
  review: (url: string) => void
  notify: (message: string) => void
}

export function PullPicker({ repositories, busy, discovering, discover, review, notify }: Props) {
  const [repository, setRepository] = useState(lastRepo)
  const [preview, setPreview] = useState<number>()
  const [branches, setBranches] = useState<string[]>([])
  const [branchPage, setBranchPage] = useState(1)
  const [fetchingBranches, setFetchingBranches] = useState(false)
  const [branch, setBranch] = useState('')
  const [state, setState] = useState('open')
  const [number, setNumber] = useState('')
  const [result, setResult] = useState<PullPage | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const name = repository.trim()

  function reset() {
    setPreview(undefined)
    setResult(null)
    setError('')
  }

  async function loadBranches() {
    if (!validRepo(name) || fetchingBranches || !branchPage) return
    setFetchingBranches(true)
    setError('')
    try {
      const data = await request<{ branches: string[]; more: boolean }>(
        repositoryPath(name) + '/branches?page=' + branchPage, { credentials: 'include' })
      setBranches(previous => [...new Set([...previous, ...data.branches])])
      setBranchPage(data.more ? branchPage + 1 : 0)
    } catch { setError('Unable to list branches. You can still enter a target branch.') }
    finally { setFetchingBranches(false) }
  }

  function run(pr: number) {
    remember(name)
    reset()
    review('https://github.com/' + name + '/pull/' + pr)
  }

  async function load(page: number) {
    if (busy || loading) return
    setError('')
    if (!validRepo(name)) {
      setError('Enter a repository in owner/repository format.')
      return
    }
    if (number) {
      if (Number.isSafeInteger(Number(number)) && Number(number) > 0) run(Number(number))
      else setError('Enter a positive PR number.')
      return
    }
    setLoading(true)
    try {
      setPreview(undefined)
      remember(name)
      setResult(await api.listPulls(name, branch.trim(), state, page))
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load pull requests.')
    } finally {
      setLoading(false)
    }
  }

  return <form className="pr-form pull-picker" onSubmit={event => { event.preventDefault(); void load(1) }}>
    <fieldset disabled={busy || loading}>
      <div className="pull-toolbar">
        <strong>Browse pull requests</strong>
        <button className="secondary-button" type="button" onClick={discover}>
          {discovering ? 'Discovering…' : 'Discover accessible repositories'}
        </button>
      </div>
      <div className="pull-fields">
        <label>Repository
          <input id="pr-repository" disabled={fetchingBranches} list="known-repositories" placeholder="owner/repository" required
            value={repository} onChange={event => { reset(); setRepository(event.target.value); setBranches([]); setBranchPage(1); setBranch(''); setNumber('') }} />
          <datalist id="known-repositories">
            {repositories.map(repo => <option key={repo.full_name} value={repo.full_name} />)}
          </datalist>
        </label>
        <label>Target branch
          <input id="pr-base" list="target-branches" onFocus={() => { if (!branches.length) void loadBranches() }} placeholder="All branches" maxLength={255} disabled={!!number}
            value={branch} onChange={event => { reset(); setBranch(event.target.value) }} />
        </label>
        <datalist id="target-branches">{branches.map(ref => <option key={ref} value={ref} />)}</datalist>
        <label>Status
          <select value={state} disabled={!!number} onChange={event => { reset(); setState(event.target.value) }}>
            <option value="open">Open</option>
            <option value="closed">Closed &amp; merged</option>
            <option value="all">All</option>
          </select>
        </label>
        <label>PR number
          <input id="pr-number" type="number" min="1" placeholder="Optional" value={number}
            onChange={event => { reset(); setNumber(event.target.value) }} />
        </label>
        <button className="primary-button" type="submit">
          {loading ? 'Loading…' : number ? 'Review PR' : 'List PRs'}
        </button>
      </div>
      {fetchingBranches && <p role="status">Loading branches…</p>}
      {branches.length > 0 && branchPage > 0 && <button type="button" className="secondary-button" onClick={loadBranches}>Load more branches</button>}
      {error && <p role="alert" className="processing-errors">{error}</p>}
      {loading && <p role="status">Loading pull requests…</p>}
      {result && <div className="pull-list">
        {!result.items.length && <p role="status">No matching pull requests. Try another branch or status.</p>}
        {result.items.map(pr => <div key={pr.number}><div className="pull-line">
          <div>
            <strong>#{pr.number} {pr.title}</strong>
            <small>{pr.draft ? 'Draft · ' : ''}{pr.state} · {pr.author || 'Unknown author'} · <code>{pr.source} → {pr.target}</code></small>
          </div>
          <button type="button" className="secondary-button" aria-expanded={preview === pr.number}
            onClick={() => setPreview(preview === pr.number ? undefined : pr.number)}>
            {preview === pr.number ? 'Close preview' : 'Preview files'}
          </button>
          <button type="button" className="secondary-button" aria-label={'Review PR #' + pr.number}
            onClick={() => run(pr.number)}>Review</button>
        </div>
          {preview === pr.number && <PreviewPanel repo={name} number={pr.number} notify={notify} />}
        </div>)}
        {(result.has_next || result.page > 1) && <div className="pull-toolbar">
          <button className="secondary-button" type="button" disabled={result.page === 1}
            onClick={() => load(result.page - 1)}>Previous</button>
          <span aria-live="polite">Page {result.page}</span>
          <button className="secondary-button" type="button" disabled={!result.has_next}
            onClick={() => load(result.page + 1)}>Next</button>
        </div>}
      </div>}
    </fieldset>
  </form>
}
