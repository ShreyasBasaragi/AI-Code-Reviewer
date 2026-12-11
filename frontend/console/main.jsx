import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

const gates = ['Change size', 'Protected paths', 'Linter', 'Candidate branch', 'CI · syntax, lint, tests', 'PR head & fast-forward']
const actions = { reviewed: 'Read-only', committed: 'Committed', suggested: 'Suggested', skipped: 'Skipped', failed: 'Publication failed' }
const unavailable = 'Unavailable'
const display = value => value || unavailable
const time = value => value ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : unavailable
const number = value => value.toLocaleString()
const tabs = { overview: 'Overview', prs: 'Pull requests', evaluation: 'Evaluation' }

function External({ href, children }) {
  return <a className="external" target="_blank" rel="noopener noreferrer" href={href}>{children} ↗</a>
}

function repoURL(repo) {
  return /^[a-z0-9_.-]+\/[a-z0-9_.-]+$/i.test(repo || '') && !repo.split('/').some(p => p === '..' || p === '.')
    ? 'https://github.com/' + repo : null
}

function Outcome({ item, demo }) {
  const { raw, action } = item
  if (action === 'skipped' && raw.reason === 'verified_compatibility_patch')
    return <span className="chip verified">Fix verified locally</span>
  if (action === 'skipped' && raw.reason === 'no_issue')
    return <span className="chip skipped">No issue found</span>
  const base = repoURL(raw.repo)
  const url = action === 'committed' ? raw.commit_url || (base && /^[a-f0-9]{40}$/i.test(raw.commit_sha) && base + '/commit/' + raw.commit_sha) : raw.comment_url
  const valid = !demo && base && typeof url === 'string' && url.startsWith(base + '/') && !/[\\\s]/.test(url)
  return <span className={'chip ' + action}>{valid ? <External href={url}>{actions[action]}</External> : actions[action]}</span>
}

function Overview({ data }) {
  const counts = Object.entries(actions).filter(([key]) => !['reviewed','failed'].includes(key) || data.counts[key])
  const blocked = Object.entries(data.downgrades).sort(([a],[b]) => a.localeCompare(b))
  const total = blocked.reduce((sum, [,count]) => sum + count, 0)
  return <>
    <section className="panel metrics" aria-label="Review totals">
      {[[null, 'Pull requests', data.prs], [null, data.counts.reviewed ? 'Review records' : 'Hunks', data.hunks], ...counts.map(([key,label]) => [key,label,data.counts[key] || 0])].map(([key,label,count]) =>
        <div key={label}><span>{key && <i className={key}/>}{label}</span><strong>{number(count)}</strong></div>)}
    </section>
    <div className="columns">
      <section className="panel block"><h2>Final actions</h2>
        <div className="bar" aria-hidden="true">{counts.map(([key]) => <b key={key} className={key} style={{flex:data.counts[key] || 0}}/>)}</div>
        {counts.map(([key,label]) => <div className="legend" key={key}><span><i className={key}/>{label}</span><strong>{number(data.counts[key] || 0)}</strong><span>{((data.counts[key] || 0) * 100 / data.hunks).toFixed(1)}%</span></div>)}
      </section>
      <section className="panel block"><h2>Downgrades by gate</h2>
        {!total ? <p>No downgrades recorded.</p> : <table><thead><tr><th>Failed gate</th><th>Hunks</th></tr></thead><tbody>
          {blocked.map(([gate,count]) => <tr key={gate}><td><code>{gate}</code> {gates[Number(gate[1])-1]}</td><td>{count}</td></tr>)}
        </tbody></table>}
      </section>
    </div>
    <div className="between"><h2>Recent pull requests</h2><a href="#prs">View all →</a></div>
    <Pulls rows={data.recent} demo={data.demo}/>
  </>
}

function Pulls({rows, demo}) {
  return <div className="panel scroll"><table className="pulls"><thead><tr>
    {['Pull request','Last review', ...Object.values(actions),'GitHub'].map(s => <th key={s}>{s}</th>)}
  </tr></thead><tbody>{rows.map(row => {
    const base = repoURL(row.repo)
    return <tr key={row.id}><td><a href={'#prs/' + row.id}>{display(row.title)}</a><small>{display(row.repo)} {row.number && '#' + row.number}</small></td>
      <td data-label="Last review">{time(row.timestamp)}</td>{Object.keys(actions).map(k => <td data-label={actions[k]} key={k}>{row.counts[k] || 0}</td>)}
      <td data-label="GitHub">{!demo && base && row.number ? <External href={base + '/pull/' + row.number}>#{row.number}</External> : unavailable}</td></tr>
  })}</tbody></table></div>
}

function Diff({diff}) {
  if (!diff) return <p>{unavailable}</p>
  let oldLine, newLine
  return <pre className="diff" tabIndex={0} aria-label="Hunk diff">{diff.split(/\r?\n/).map((line,i) => {
    const header = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line)
    if (header) { oldLine = Number(header[1]); newLine = Number(header[2]) }
    const added = line.startsWith('+'), removed = line.startsWith('-'), context = line.startsWith(' ')
    return <span key={i} className={added ? 'plus' : removed ? 'minus' : header ? 'header' : ''}>
      <em>{oldLine != null && (removed || context) ? oldLine++ : ''}</em><em>{newLine != null && (added || context) ? newLine++ : ''}</em>{line}{'\n'}
    </span>
  })}</pre>
}

function Reference({repo, name, id, demo, referencePath}) {
  const [excerpt, setExcerpt] = useState('')
  const [error, setError] = useState(false)
  const loading = useRef(false)
  const available = !demo && referencePath && repoURL(repo) &&
    typeof id === 'string' && /^doc-[a-f0-9]{12}-[1-9][0-9]*$/.test(id)
  if (!available) return <p>{name}</p>
  async function load() {
    if (excerpt || loading.current) return
    loading.current = true
    setError(false)
    try {
      const section = await read(referencePath(repo, id))
      setExcerpt(section.text)
    } catch { setError(true) }
    finally { loading.current = false }
  }
  return <details onToggle={(event) => { if (event.currentTarget.open) void load() }}>
    <summary>{name}</summary>
    {error ? <p role="alert">This reference is unavailable. <button onClick={load}>Retry</button></p>
      : excerpt ? <pre tabIndex={0}>{excerpt}</pre> : <p role="status">Loading reference…</p>}
  </details>
}

export function Hunk({item, demo, referencePath}) {
  const r = item.raw
  const classification = r.label || r.groq_label
  const diffOutput = r.reason === 'diff_in_replacement'
  const rejected = diffOutput || r.reason === 'repair_does_not_match_verified_edit'
  const [copy, setCopy] = useState('Copy fix')
  async function copyFix() {
    try { await navigator.clipboard.writeText(r.proposed_code); setCopy('Copied') }
    catch { setCopy('Copy failed · select text') }
  }
  return <article className="panel hunk" tabIndex={0} aria-label={display(r.file_path)}>
    <div className="between"><h2><code>{display(r.file_path)}</code></h2><div className="tags"><span className="chip">{r.label ? 'Rules' : r.groq_label ? 'Groq' : 'Classification'} · {classification || (item.action === 'skipped' ? 'Not reached' : unavailable)}</span><Outcome item={item} demo={demo}/></div></div>
    {Number.isInteger(r.diagnosis_line) && <p>Line {r.diagnosis_line} · {display(r.classification_reason)}</p>}
    {r.repair_source === 'ruff_safe_fix' && <p>Repair supplied by Ruff</p>}
    {r.repair_source === 'python_context_manager' && <p>Repair generated from the verified Python file operations</p>}
    {r.repair_source === 'python_project_rule' && <p>Repair generated from the verified Python code and project rules</p>}
    {r.model_comment && <p className="comment">{r.model_comment}</p>}
    {r.references?.length > 0 && <section><h3>Project references</h3>
      {r.references.map((name,i) => <Reference key={r.reference_ids?.[i] || i} name={name} repo={r.repo}
        demo={demo} id={r.reference_ids?.[i]} referencePath={referencePath}/>)}
    </section>}
    {item.action === 'reviewed' && <section>
      <p>File review · {display(r.review_status)} {r.reason}</p>
      {Array.isArray(r.findings) && r.findings.map((finding,i) => <div key={i}>
        <h3>{String(finding?.title || 'Finding')}</h3>
        <p>{String(finding?.explanation || '')}</p><p>{String(finding?.recommended_fix || '')}</p>
        {finding?.corrected_code && <pre>{String(finding.corrected_code)}</pre>}
      </div>)}
    </section>}
    {item.action !== 'reviewed' && <><Diff diff={r.diff}/>
    <div className="pair"><section><h3>Original code</h3><pre tabIndex={0}>{display(r.original_code)}</pre></section>
      <section><div className="between"><h3>{rejected ? 'Rejected model output' : 'Proposed fix'}</h3><button disabled={rejected || !r.proposed_code} onClick={copyFix} aria-live="polite">{copy}</button></div><pre tabIndex={0}>{r.repair_operation === 'delete_line' ? 'Delete this line' : display(r.proposed_code)}</pre></section></div>
    {classification === 'easy' && <div className="gates">{gates.map((name,i) => {
      const key = 'G' + (i+1), gate = r.gate_results?.[key]
      const label = gate ? gate.passed ? 'Pass' : 'Fail' : r.gate_results ? 'Not reached' : unavailable
      return <details key={key}><summary title={gate?.reason}><b>{key}</b> <span className={gate ? gate.passed ? 'pass' : 'fail' : ''}>{label}</span></summary><strong>{name}</strong><p>{display(gate?.reason || r.gate_note)}</p></details>
    })}</div>}
    {r.reason === 'verified_compatibility_patch' && <p>This repair passed local checks and is available to copy.</p>}
    {!['no_issue', 'verified_compatibility_patch'].includes(r.reason) && (r.downgrade_reason || item.action === 'skipped' || item.action === 'failed') && <p className="reason">{diffOutput ? 'The model returned Git diff markers instead of replacement code. Review stopped before publication.' : display((r.downgrade_reason || r.detection_rejection || r.reason)?.replaceAll('_', ' '))}</p>}
    </>}
    <details className="raw"><summary>Raw JSON</summary><pre tabIndex={0}>{JSON.stringify(r,null,2)}</pre></details>
  </article>
}

function Evaluation({data}) {
  const scores = data.evaluation
  return <>
    {!Object.keys(scores).length && <div className="panel state">No evaluation results available.</div>}
    {data.invalid_evaluation_lines > 0 && <p>Skipped evaluation lines · {data.invalid_evaluation_lines}</p>}
    {Object.keys(scores).length > 0 && <div className="columns eval">
      {[
        ['Fix recommendation','Exact match','exact_match','Edit similarity','edit_similarity'],
        ['Review comment','ROUGE-L','rouge_l','Generic baseline','generic_baseline'],
        ['Defect detection','Accuracy','accuracy','Majority baseline','majority_baseline']
      ].map(([task,a,k,b,l]) => <section className="panel block" key={task}><h2>{task}</h2>
        <dl><dt>{a}</dt><dd>{scores[k] ?? unavailable}</dd><dt>{b}</dt><dd>{scores[l] ?? unavailable}</dd></dl></section>)}
    </div>}
    <p>ROUGE-L measures word overlap, not correctness. Fix scores show the diff is applied correctly.</p>
  </>
}

function Filters({values, change, search}) {
  const field = key => ({value:values[key] || '', onChange:e => change({...values,[key]:e.target.value})})
  return <div className="filters">
    {search && <label>Search<input type="search" placeholder="Repository or #PR" {...field('q')}/></label>}
    <label>Action<select {...field('action')}><option value="">All actions</option>{Object.entries(actions).map(([key,label]) => <option value={key} key={key}>{label}</option>)}</select></label>
    <label>Classification<select {...field('label')}><option value="">All labels</option><option>easy</option><option>hard</option></select></label>
    <label>Repository<input placeholder="owner/repo" {...field('repo')}/></label>
    <label>From<input type="date" {...field('date_from')}/></label><label>Through<input type="date" {...field('date_to')}/></label>
    <button onClick={() => change({})}>Reset</button>
  </div>
}

async function read(path, signal) {
  const backend = import.meta.env.MODE === 'legacy'
    ? (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '') : ''
  const response = await fetch(backend + '/api/' + path, {signal, credentials:'include', cache:'no-store'})
  if (!response.ok) throw new Error('Request failed')
  return response.json()
}

function historicalReferencePath(repo, id) {
  return import.meta.env.MODE === 'legacy'
    ? 'admin/github/repositories/' + repo + '/documents/' + id
    : 'repos/' + repo + '/sections/' + id
}

function Console() {
  const [hash, navigate] = useState(location.hash)
  const [filters,setFilters] = useState({})
  const [page,setPage] = useState(1)
  const [data,setData] = useState(null)
  const [error,setError] = useState(false)
  const [demo,setDemo] = useState(false)
  const [retry,setRetry] = useState(0)
  const [updated,setUpdated] = useState('')
  const main = useRef(null)
  const [,section,id] = /^#(overview|prs|evaluation)(?:\/([a-z0-9]+))?$/.exec(hash) || ['', 'overview']
  const detail = section === 'prs' && id
  const size = detail ? 10 : 20
  useEffect(() => {
    function move() { navigate(location.hash); setFilters({}); setPage(1); setData(null); main.current.focus() }
    window.addEventListener('hashchange',move)
    return () => window.removeEventListener('hashchange',move)
  },[])
  useEffect(() => {
    const controller = new AbortController()
    const signal = controller.signal
    let timer
    setData(null)
    setError(false)
    const params = new URLSearchParams({...filters,page,size})
    for (const [key,value] of Object.entries(filters)) if (!value) params.delete(key)
    async function refresh() {
      try {
        const path = detail ? 'prs/' + id + '/hunks' : section === 'prs' ? 'prs' : 'stats'
        const result = await read(path + '?' + params,signal)
        if (section === 'overview') {
          params.set('size','5')
          const recent = await read('prs?' + params,signal)
          if (recent.demo !== result.demo) throw new Error('Source changed')
          result.recent = recent.items
        }
        if (signal.aborted) return
        setDemo(result.demo)
        setData(result)
        setError(false)
        setUpdated(new Date().toLocaleTimeString())
      } catch { if (!signal.aborted) setError(true) }
      if (!signal.aborted && section === 'overview') timer = setTimeout(refresh,10000)
    }
    refresh()
    return () => {controller.abort(); clearTimeout(timer)}
  },[hash,filters,page,retry])
  useEffect(() => {
    function jump(e) {
      if (!detail || e.altKey || e.ctrlKey || e.metaKey || !['j','k'].includes(e.key) || e.target.closest('input,select,textarea')) return
      const list = [...main.current.querySelectorAll('article')]
      const index = list.indexOf(document.activeElement.closest('article'))
      const next = index < 0 ? 0 : index + (e.key === 'j' ? 1 : -1)
      list[next]?.focus()
    }
    window.addEventListener('keydown',jump)
    return () => window.removeEventListener('keydown',jump)
  },[detail])
  const empty = data && (data.total ?? data.hunks) === 0
  return <>
    <a className="skip" href="#content" onClick={e => {e.preventDefault();main.current.focus()}}>Skip to content</a>
    {demo && <div className="banner">Sample data, not real reviews</div>}
    <header><div className="wrap top"><div className="brand"><b aria-hidden="true">/›</b>CodeMentor</div>
      <nav>{Object.entries(tabs).map(([key,name]) => <a key={key} href={'#'+key} aria-current={section === key ? 'page' : undefined}>{name}</a>)}</nav>
      <span className="consoleName">Review Console</span></div></header>
    <main ref={main} id="content" tabIndex={-1} className="wrap">
      {detail && <a href="#prs">← Pull requests</a>}
      <div className="between title"><h1>{detail ? (data?.pr?.title || 'Pull request') : tabs[section]}</h1>
        {updated && <small>{section === 'overview' && 'Auto-refresh · 10s · '}Last updated {updated}</small>}</div>
      {detail && <p>{display(data?.pr?.repo)} {data?.pr?.number && '#'+data.pr.number} · J / K to move between hunks</p>}
      {section !== 'evaluation' && <Filters search={section === 'prs' && !detail} values={filters} change={f => {setFilters(f);setPage(1)}}/>}
      {data && <small className="notice">Skipped log lines · {data.invalid_lines}</small>}
      {error ? <div className="panel state" role="alert">Couldn’t load review data. <button onClick={() => setRetry(retry+1)}>Retry</button></div>
        : !data ? <div role="status" className="panel state">Loading…</div>
        : section === 'evaluation' ? <Evaluation data={data}/>
        : empty ? <div className="panel state" role="status">{data.records ? 'No matching reviews.' : 'No reviews yet'}</div>
        : section === 'overview' ? <Overview data={data}/>
        : detail ? data.items.map((item,i) => <Hunk key={i + item.raw.hunk_id} item={item} demo={demo}
          referencePath={location.pathname.startsWith('/console/') ? historicalReferencePath : undefined}/>)
        : <Pulls rows={data.items} demo={demo}/>}
      {data && (page > 1 || data.total > size) && <div className="pager"><button disabled={page===1} onClick={() => setPage(page-1)}>Previous</button>Page {page}<button disabled={page*size>=data.total} onClick={() => setPage(page+1)}>Next</button></div>}
    </main>
  </>
}
if (document.getElementById('root') && !document.querySelector('meta[name=local-console]')) createRoot(document.getElementById('root')).render(<Console/>)
