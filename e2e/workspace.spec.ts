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
    if (path === '/documents/7/versions') return reply([doc,{...doc,version:1,filename:'Seed.pdf'}])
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
      const answer = questions === 1
        ? 'The orchard grows apples. The harvest runs from September through October.'
        : 'The apples are picked by hand.'
      const frames = [{type:'status',text:'Searching…'}, {type:'draft',text:'The'},
        {type:'final',answer_id,answer:answer+' [Source: Orchard.pdf, Page: 1]',sources:[{...doc,page:1}]}]
      return route.fulfill({contentType:'application/x-ndjson',body:frames.map(x=>JSON.stringify(x)).join('\n')+'\n'})
    }
    if(path === '/documents/7/versions/2/pages/1') {
      return reply({passages:['Apples grow on trees.', 'We pick them by hand from September through October.'],digest:hash(hash('%PDF-test')+':v2'),signature:':v2'})
    }
    if(path === '/query/first/feedback') {
      votes.push(req.postDataJSON().helpful)
      return reply(req.postDataJSON())
    }
    if (path === '/documents/jobs/resume') return reply({job_id: null})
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
  await page.getByLabel('Research question').fill('What fruit does the orchard grow and when is it harvested?')
  await button('Send question').click()
  if (process.env.RAG_DOC_SCREENSHOTS) {
    await expect(button('Helpful answer')).toBeVisible()
    await page.screenshot({ path: 'docs/research.png', animations: 'disabled' })
  }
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
  await page.getByLabel('Research question').fill('How are they picked?')
  await button('Send question').click()
  await expect(button('Helpful answer')).toHaveCount(2)
  await page.setViewportSize({width:390,height:844})
  await button('Orchard.pdf · #7 · p. 1').last().click()
  await expect(page.getByText('Apples grow on trees.')).toBeVisible()
  await button('Close dialog').click()
  await page.setViewportSize({width:1280,height:800})
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await button('Copy with sources').first().click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('Orchard.pdf · #7 · v2 · p. 1')
  await button('New chat').click()
  await expect(button('Helpful answer')).toHaveCount(0)
  const composer = page.getByLabel('Research question')
  let attempts = 0
  await page.route('**/mock/query/stream', route => {
    attempts++
    if (attempts === 1) return route.fulfill({ body: '{"type":"draft","text":"temporary"}\n' })
    if (attempts === 2) return route.fulfill({ status:409, json:{ detail:'Conversation expired.' } })
    return route.fulfill({ body:'{"type":"error","text":"Generation limit reached."}\n' })
  })
  await composer.fill('Recover me')
  await button('Send question').click()
  await expect(page.getByRole('alert')).toContainText('interrupted')
  await expect(composer).toHaveValue('Recover me')
  await expect(button('Helpful answer')).toHaveCount(0)
  await button('Send question').click()
  await button('Start fresh with question').click()
  await expect(composer).toHaveValue('Recover me')
  await button('Send question').click()
  await expect(page.getByRole('alert')).toContainText('Generation limit reached')
  await page.context().setOffline(true)
  await expect(button('Send question')).toBeDisabled()
  await page.context().setOffline(false)
  await expect(button('Send question')).toBeEnabled()
  expect(attempts).toBe(3)
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  await page.route('**/mock/query/stream', async route => {
    await gate
    await route.abort().catch(() => {})
  })
  await button('Send question').click()
  await button('Stop answer').click()
  release()
  await expect(page.getByText(/Stopped. Your question/)).toBeVisible()
  await expect(composer).toHaveValue('Recover me')
  await button('Account menu').click()
  await button('Overview').click()
  await button('AI Research').click()
  await expect(composer).toHaveValue('Recover me')
  await button('Documents').click()
  await button('Version history for Orchard.pdf').click()
  await expect(page.getByText('Seed.pdf')).toBeVisible()
  await button('Close history').click()
  await button('Account menu').click()
  await button('Activity').click()
  await expect(page.getByText('Current state')).toBeVisible()
  await button('Upload PDF').click()
  const privacy = page.getByRole('complementary', { name: 'Upload privacy' })
  await expect(privacy).toBeVisible()
  await expect(privacy).toContainText('keep extracted text')
  await expect(privacy).toContainText('Groq')
  await expect(privacy).toContainText('does not erase stored data')
  if (process.env.RAG_DOC_SCREENSHOTS) {
    await page.screenshot({ path: 'docs/library.png', animations: 'disabled', fullPage: true })
  }
  await button('Resume indexing').click()
  await expect(page.getByText(/No pending uploads/)).toBeVisible()
  await page.locator('input[type=file]').first().setInputFiles({
    name: 'Orchard.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-test'),
  })
  await expect(page.getByText('Indexing finished.')).toBeVisible({ timeout: 10000 })
  const missing = 'b'.repeat(32)
  await page.route('**/mock/documents/jobs/resume', route => route.fulfill({json:{job_id:missing}}))
  await page.route('**/mock/documents/jobs/' + missing, route =>
    route.fulfill({json:{state:'failed',code:409,reupload:true,detail:'Original PDF required.'}}))
  await page.route('**/mock/documents/jobs/' + missing + '/retry', route =>
    route.fulfill({json:{...doc,status:'SKIPPED',message:'Verified original PDF.'}}))
  await button('Resume indexing').click()
  await expect(button('Retry with original PDF')).toBeVisible()
  await page.getByLabel('Retry original PDF').setInputFiles({
    name: 'Orchard.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-test'),
  })
  await expect(page.getByText('Verified original PDF.')).toBeVisible()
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
  await button('Account menu').click()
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
