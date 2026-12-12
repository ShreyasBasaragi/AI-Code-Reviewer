import { expect, test, vi } from 'vitest'

test('demo navigation, escaped review text, keyboard movement and copy', async () => {
  const pr = { id:'abc', title:'Sample title', repo:'sample/test', number:8, counts:{suggested:2} }
  const raw = { file_path:'test.py', model_comment:'<img src=x>', groq_label:'easy',
    diff:'@@ -8 +8 @@\n-before\n+after', proposed_code:'fix', gate_results:{G1:{passed:false,reason:'too large'}} }
  const items = ['one','two'].map(hunk_id => ({action:'suggested', raw:{...raw,hunk_id}}))
  const fetch = vi.fn(async path => ({ok:true,json:async () => ({
    demo:true, records:2, invalid_lines:1, pr, total:2,
    items:path.includes('/hunks') ? items : [pr], prs:1, hunks:2,
    counts:pr.counts, downgrades:{G1:2}, evaluation:{}
  })}))
  vi.stubGlobal('fetch',fetch)
  const writeText = vi.fn()
  Object.defineProperty(navigator,'clipboard',{value:{writeText},configurable:true})
  const root = document.createElement('div')
  root.id = 'root'
  document.body.append(root)
  try {
    await import('./main.jsx')
    await vi.waitFor(() => expect(root.textContent).toContain('Sample title'))
    expect(root.textContent).toContain('Sample data, not real reviews')
    root.querySelector('a[href="#prs/abc"]').click()
    await vi.waitFor(() => expect(root.querySelectorAll('article')).toHaveLength(2))
    expect(root.querySelector('img')).toBeNull()
    expect(root.textContent).toContain('<img src=x>')
    expect(root.textContent).toContain('Not reached')
    const cards = root.querySelectorAll('article')
    cards[0].focus()
    cards[0].dispatchEvent(new KeyboardEvent('keydown',{key:'j',bubbles:true}))
    expect(document.activeElement).toBe(cards[1])
    cards[1].querySelector('button').click()
    expect(writeText).toHaveBeenCalledWith('fix')
    root.querySelector('a[href="#evaluation"]').click()
    await vi.waitFor(() => expect(root.textContent).toContain('No evaluation results available.'))
    expect(root.textContent).toContain('Sample data, not real reviews')
  } finally {
    vi.unstubAllGlobals()
  }
})
