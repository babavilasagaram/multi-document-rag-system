import { test, expect } from '@playwright/test'
import { createHash } from 'node:crypto'

test('sign in, cancel, move, restore, close and reopen a private library', async ({ page }) => {
  let closed = false
  let trashed = false
  let polls = 0
  let questions = 0
  const votes: boolean[] = []
  const hash = (text: string) => createHash('sha256').update(text).digest('hex')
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
    if (path === '/query/stream') {
      const body = req.postDataJSON()
      expect(body.document_ids).toEqual([7])
      expect(body.previous).toBe(questions ? 'first' : undefined)
      const answer_id = ++questions === 1 ? 'first' : 'second'
      const frames = [{type:'status',text:'Searching…'}, {type:'draft',text:'Fruit'},
        {type:'final',answer_id,answer:'Fruit [Source: Orchard.pdf, Page: 1]',sources:[{...doc,page:1}]}]
      return route.fulfill({contentType:'application/x-ndjson',body:frames.map(x=>JSON.stringify(x)).join('\n')+'\n'})
    }
    if(path === '/documents/7/versions/2/pages/1') {
      return reply({passages:['Apples grow on trees.'],digest:hash(hash('%PDF-test')+':v2'),signature:':v2'})
    }
    if(path === '/query/first/feedback') {
      votes.push(req.postDataJSON().helpful)
      return reply(req.postDataJSON())
    }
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
  await button('AI Research').click()
  await button('All documents (1) ▾').click()
  await page.getByRole('checkbox').check()
  await button('Use selected (1)').click()
  await page.getByLabel('Research question').fill('What grows?')
  await button('Send question').click()
  await button('Helpful answer').click()
  await expect(button('Helpful answer')).toHaveAttribute('aria-pressed','true')
  await button('Unhelpful answer').click()
  await expect(button('Unhelpful answer')).toHaveAttribute('aria-pressed','true')
  expect(votes).toEqual([true,false])
  await expect(button('Orchard.pdf · #7 · p. 1')).toBeVisible()
  await button('Orchard.pdf, p. 1').click()
  await expect(page.getByText('Apples grow on trees.')).toBeVisible()
  const picker = page.getByLabel('Choose original PDF')
  await picker.setInputFiles({name:'wrong.pdf',mimeType:'application/pdf',buffer:Buffer.from('wrong')})
  await expect(page.getByText(/could not be matched/)).toBeVisible()
  await picker.setInputFiles({name:'correct.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-test')})
  await expect(page.getByTitle('Verified PDF preview')).toHaveAttribute('src',/blob:.*#page=1/)
  await button('Close dialog').click()
  await page.getByLabel('Research question').fill('What about them?')
  await button('Send question').click()
  await expect(button('Helpful answer')).toHaveCount(2)
  await page.setViewportSize({width:390,height:844})
  await button('Orchard.pdf · #7 · p. 1').last().click()
  await expect(page.getByText('Apples grow on trees.')).toBeVisible()
  await button('Close dialog').click()
  await page.setViewportSize({width:1280,height:800})
  await button('New chat').click()
  await expect(button('Helpful answer')).toHaveCount(0)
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
