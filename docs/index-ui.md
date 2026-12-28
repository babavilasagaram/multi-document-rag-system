# Index UI

Index is a React and TypeScript interface to the existing private PDF research API. The same build supports an interactive sample and signed-in research. The release on main has its own deployment and screenshots.

## Walkthrough

1. Choose **Try a sample**. Filter the gallery, save a document or use Ctrl+K (Command+K on macOS) to search filenames.
2. Open **Attention Is All You Need**, choose the suggested decoder question and send it. Open citation 2 to inspect the sample passage. On narrow screens the reader opens over the conversation.
3. Exit the sample. For live research, use Google sign-in. The frontend verifies the credential with the existing API before loading a library.
4. Open **Upload PDF** for the privacy notice, file picker and **Resume indexing** action. The card clock opens earlier versions when available. Trash and restore still use the existing owner and version checks.
5. Choose a document, or select multiple documents in the question bar. Changing scope starts a new conversation. The account menu contains Overview, Activity, Settings and Sign out.

## Design and data flow

- `src/components/SignIn.tsx` renders the public landing page and Google Identity Services button. Configuration may be fetched while the landing page is open.
- `src/App.tsx` owns the active account, library and session-only bookmarks. The workspace is remounted for a new account. The sample has no access token. Library questions enter the research screen with a one-time submission flag. Changing views can stop an active request. An unfinished question remains editable.
- `src/components/Cover.tsx` combines a local artwork sheet and SVG illustrations with the filename. These are decorative covers, not PDF page renders. The browser estimates categories from filenames. Uncategorized real PDFs appear under Papers. Version and chunk counts come from the API.
- `src/sample.ts` ranks twelve handcrafted examples by keyword overlap and returns prepared passages. This demonstrates the interface without sending sample questions, votes or documents to the API. Sample ratings and uploads are unavailable. Only the authenticated workflow performs live retrieval, model generation and conversational follow-ups.
- `src/api/client.ts` retains the original network contract. Signed-in questions include selected document IDs and the last successful answer ID. The UI reads progress and final answers from the response stream. It never automatically retries a billed generation after failure.
- `src/components/ResearchTools.tsx` opens a specified document ID, version and page. The reader shows indexed passages. The sample uses an illustrative diagram and highlighted text. Live passages have no exact sentence coordinates. Users can select the original PDF for a local digest check and native preview. The reader revokes its temporary object URL on cleanup.
- `src/index.css` contains the Tailwind base and component layers, responsive rules and reduced-motion overrides. The cover images use local files. No private PDFs are sent to an image generator.

## Verification

Run these from the repository root with the frontend dependencies installed and Playwright Chromium available.

```sh
pnpm exec tsc --noEmit
pnpm build
pnpm exec playwright test
```

The test server uses a dedicated mock API URL. The two sample scenarios exercise 1440px and 390px layouts. The authenticated scenario uses synthetic credentials and files for scoping, follow-ups, feedback, verified previews, cancellation, recovery, version history, trash, restore and workspace closure. Set PLAYWRIGHT_CHANNEL to chrome to use an installed Chrome browser. Set INDEX_PREVIEW to 1 for local sample screenshots under the ignored .cache directory.

The backend, database schema and production deployment configuration have no changes in this branch. The [safety guide](production-safety.md) explains the isolation requirements for backend tests.
