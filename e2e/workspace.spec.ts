import { test, expect } from '@playwright/test'

test('sign in, cancel, move, restore, close and reopen a private library', async ({ page }) => {
  let closed = false
  let trashed = false
  let polls = 0
  const doc = { document_id: 7, filename: 'Orchard.pdf', version: 2, chunks: 3 }
  await page.route('https://accounts.google.com/gsi/client', route => route.fulfill({
    contentType: 'application/javascript',
    body: `window.google = { accounts: { id: {
      initialize(opts) { this.opts = opts },
      renderButton(el) {
        const button = document.createElement('button')
        button.textContent = 'Test login'
        button.onclick = () => this.opts.callback({ credential: 'browser-fixture' })
        el.replaceChildren(button)
      }
    } } }`,
  }))
  await page.route('**/mock/**', route => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.slice(5)
    const reply = (json: unknown, status = 200) => route.fulfill({ json, status })
    if (path === '/auth/config') return reply({ client_id: 'test' })
    if (path === '/health') return reply({ status: 'healthy' })
    expect(req.headers().authorization).toBe('Bearer browser-fixture')
    if (path === '/auth/me') return reply({ sub: 'test', email: null, expires: Date.now()/1000+600, workspace_controls: true })
    if (path === '/auth/workspace' && req.method() === 'PUT') {
      closed = req.postDataJSON().closed
      return reply({ closed })
    }
    if (closed) return reply({ detail: 'Closed' }, 423)
    if (path === '/documents/upload') {
      expect(req.headers().prefer).toBe('respond-async')
      return reply({ job_id: 'a'.repeat(32), state: 'queued' }, 202)
    }
    if (path === '/documents/jobs/' + 'a'.repeat(32)) {
      if (++polls === 1) return reply({ state: 'processing' })
      return reply({ state: 'complete', result: { ...doc, status: 'STORED', message: 'Indexing finished.' } })
    }
    if (path === '/documents/7/trash' && req.method() === 'PUT') {
      expect(url.searchParams.get('expected_version')).toBe('2')
      trashed = url.searchParams.get('trashed') === 'true'
      return reply({ trashed })
    }
    if (path === '/documents') {
      const docs = trashed === (url.searchParams.get('trash') === 'true') ? [doc] : []
      return reply({ documents: docs, total: docs.length })
    }
    return reply({}, 404)
  })
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await page.route('https://fonts.googleapis.com/**', route => route.abort())
  await page.goto('/', { waitUntil: 'domcontentloaded' })
  await button('Test login').click()
  await button('Documents').click()
  await page.locator('input[type=file]').first().setInputFiles({
    name: 'Orchard.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-test'),
  })
  await expect(page.getByText('Indexing finished.')).toBeVisible({ timeout: 10000 })
  const move = button('Move Orchard.pdf to Trash')
  page.once('dialog', dialog => dialog.dismiss())
  await move.click()
  await expect(move).toBeVisible()
  page.once('dialog', dialog => dialog.accept())
  await move.click()
  await expect(move).toHaveCount(0)
  await button('Show Trash').click()
  await button('Restore').click()
  await expect(move).toBeVisible()
  await button('Settings').click()
  page.once('dialog', dialog => dialog.accept())
  await button('Close workspace').click()
  await expect(button('Restore workspace')).toBeVisible()
  await button('Sign out').click()
  await button('Test login').click()
  await button('Restore workspace').click()
  await button('Documents').click()
  await expect(move).toBeVisible()
  expect(trashed || closed).toBe(false)
})
