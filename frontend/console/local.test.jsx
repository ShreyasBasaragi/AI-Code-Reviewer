import { expect, test, vi } from 'vitest'

test('connect GitHub, select a PR and follow the queued review', async () => {
  document.head.insertAdjacentHTML('beforeend', '<meta name="local-console" content="true">')
  document.body.innerHTML = '<div id="root"></div>'
  const id = 'a'.repeat(32)
  const referenceId = 'doc-123456789abc-1'
  let failRunRefresh = false
  let failActivity = false
  const session = { csrf: 'session', account: null }
  const data = {
    session,
    activity: { active: [], events: [], unread: 0 },
    repos: [{ id: 42, full_name: 'acme/demo' }],
    'repos/acme/demo': { options: {}, branches: [], documents: [] },
    'repos/acme/demo/pulls?q=&page=1': {
      items: [{ number: 2, title: '<img src=x>', author: 'alice', head: id, base: id }],
    },
    'repos/acme/demo/pulls/2': { id },
    ['repos/acme/demo/sections/' + referenceId]: { text: 'Keep existing public method names callable.' },
    ['runs/' + id]: {
      title: 'Billing',
      status: 'queued',
      repo: 'acme/demo',
      number: 2,
      hunks: [{ action: 'skipped', raw: {
        repo: 'acme/demo',
        file_path: 'service.py',
        reason: 'verified_compatibility_patch',
        proposed_code: 'def old(self): return self.new()',
        references: ['Compatibility.md · section 1'],
        reference_ids: [referenceId],
      } }],
      events: [],
    },
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url, options) => {
      if (options.method === 'PUT') session.account = { login: 'alice', scopes: 'repo', suffix: '3456' }
      if ((failRunRefresh && url === '/api/runs/' + id) || (failActivity && url === '/api/activity')) {
        return { ok: false, json: async () => ({ detail: 'Temporarily unavailable' }) }
      }
      return { ok: true, json: async () => data[url.slice(5)] }
    }),
  )
  vi.stubGlobal('scrollTo', vi.fn())
  await import('./local')
  const click = async (label) =>
    vi.waitFor(() => {
      const el = [...document.querySelectorAll('a,button')].find((node) =>
        node.textContent.includes(label),
      )
      expect(el, label + ' on ' + document.body.textContent).toBeTruthy()
      el.click()
    })
  await click('Connect GitHub')
  await vi.waitFor(() => expect(document.querySelector('input[type=password]')).toBeTruthy())
  document.querySelector('input[type=password]').value = 'test-123456'
  await click('Connect GitHub')
  await click('acme/demo')
  await click('#2')
  expect(document.querySelector('img')).toBeNull()
  await click('Run review')
  await vi.waitFor(() => expect(document.body.textContent).toContain('Cancel run'))
  expect(location.hash).toBe('#runs/' + id)
  expect(document.body.textContent).toContain('Fix verified locally')
  document.querySelector('article summary').click()
  await vi.waitFor(() => expect(document.body.textContent).toContain('Keep existing public method names callable.'))

  failRunRefresh = true
  failActivity = true
  await vi.waitFor(() => expect(document.body.textContent).toContain('Temporarily unavailable'), { timeout: 3500 })
  expect(document.body.textContent).toContain('Fix verified locally')
  expect(document.body.textContent).toContain('Keep existing public method names callable.')
  await click('Settings')
  await vi.waitFor(() => expect(document.querySelector('h1').textContent).toBe('Settings'))
  expect(document.body.textContent).toContain('GitHub connection')
  vi.unstubAllGlobals()
}, 10000)
