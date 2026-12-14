# Online Question Bank System — User Manual

> End-user manual for teachers. Developers and AI agents should start at [OVERVIEW.md](../../OVERVIEW.md).

---

## Table of Contents

1. [Getting Started](#1-getting-started)
2. [Dashboard — Browsing & Filtering](#2-dashboard--browsing--filtering)
3. [Sorting Questions](#3-sorting-questions)
4. [Selecting Questions](#4-selecting-questions)
5. [Viewer / Presentation Mode](#5-viewer--presentation-mode)
6. [Toolbox / Markup](#6-toolbox--markup)
7. [Generating Word Documents](#7-generating-word-documents)
8. [My Generated Files](#8-my-generated-files)
9. [Saved Search Profiles](#9-saved-search-profiles)
10. [Saved Generation Presets](#10-saved-generation-presets)
11. [Question Sets](#11-question-sets)
12. [Requests — Reporting a Problem](#12-requests--reporting-a-problem)
13. [Troubleshooting](#13-troubleshooting)
14. [Quick Reference](#14-quick-reference)

---

## 1. Getting Started

### Logging In

1. Go to the system URL (default: `http://localhost:5000`)
2. Enter your username and password
3. Click **Login**

You stay signed in until you close the browser, for at most 12 hours, and you are signed out after 2 hours without using the Question Bank (an administrator can change these limits). On your **own** computer you can tick **Remember me for 30 days** before pressing **Login**: you then stay signed in on that browser for up to 30 days, even after closing it. Do not tick it on a shared computer. The box is not offered once your account is linked to the school SMS. After too many wrong passwords the page asks you to wait (about 15 minutes) before trying again.

If a page says **"Your session has expired. Reload the page and try again."**, reload the page (or sign in again) and repeat what you were doing; this happens when a page stays open across a sign-out.

**Logging out:** open the **Account** menu (person icon at the top right) and press **Log out**. This signs you out of the Question Bank only (not the SMS) and removes "Remember me" on that browser. A bookmarked logout link only asks you to confirm.

### Signing in from the school SMS

When the school has switched SMS sign-in on, open the Question Bank from the SMS. If the school also shows **Sign in with SMS** on the login page, you can press that instead. Your subject access then follows your SMS role and subjects. An SMS sign-in lasts until you close the browser, for at most 12 hours, and ends after 2 hours without activity; there is no "remember me". Open the Question Bank from the SMS again to continue.

The first time, OQB may not know which account is yours. It then asks you to **sign in with your OQB username and password once** and press **Link** to connect the two. If you do not have an OQB account, ask a Question Bank administrator. You can also press **Cancel** and nothing is linked. Super admin accounts cannot be linked and always sign in with their password.

If the SMS sign-in fails ("Sign-in from SMS failed"), open the Question Bank from the SMS again; the link is used once and expires after about a minute.

### User Roles

Your role determines what you can do:

| Role | Browse | Generate Docs | Admin Panel |
|---|---|---|---|
| **View Only** | ✅ | ❌ | ❌ |
| **User** | ✅ | ✅ | ❌ |
| **Admin** | ✅ | ✅ | ✅ (their subjects) |
| **Super Admin** | ✅ | ✅ | ✅ (all subjects + user management) |

Roles are set **per subject** by your administrator. You may be a User for MATC but View Only for ICT, for example.

### Navigation

The top navigation bar has:
- **Dashboard** — browse and filter questions
- **Generate** — only available after selecting questions
- **Viewer** — presentation/review mode for selected questions
- **My Files** — download or manage your generated documents
- **Profiles** — saved search presets
- **File Browser** — your personal **My Files** home plus the **Shared** folder for each subject you can access (subject admins can edit their Shared folder; other members have read-only access; pure read-only viewers don't see it). It reopens in the folder you last used, on any computer you sign in from.
- **Toolbox** — utilities such as Markup
- **Requests** — report a problem and follow your reports ([section 12](#12-requests--reporting-a-problem)); a red number shows new replies
- **Admin** — visible to admins only
- **Easy | Advanced** — switches the interface between **Easy mode** (the default on first visit, showing the everyday controls on the Dashboard and Generate pages) and **Advanced mode** (showing every filter and document-formatting option). Switching is instant and remembered in this browser. If you load a preset or switch back to Easy mode while an advanced filter or option is active, it stays active and a small banner lets you see or clear it in one click.
- **Language** (globe icon, also on the login page) — three separate choices, remembered on this computer / browser only:
  - **Interface language**: English or 繁體中文 for every page's menus, buttons, labels and messages. Progress logs of long jobs (import, sync, AI batch runs), AI replies and the text of your questions stay as they are.
  - **Topic and chapter names**: English, 中文 or Both (`Basic Algebra 基礎代數`). A topic without a Chinese name always shows its English name. Searching a topic or chapter box finds it by either name.
  - **Paper language**: English, 中文 or Bilingual. Sets the starting **Version Priority** on this computer, i.e. which version of a question you see first in dashboard previews, Present mode, and a new paper on the Generate page:
    - English: EN, then BI, then the official English scan (ENO), then Chinese.
    - 中文: CH, then BI, then the official Chinese scan (CHO), then English.
    - Bilingual: BI first.

    Picking one resets the dashboard's Version Priority to that order. You can still drag the order on the dashboard or the Generate page, and a loaded preset keeps its own order. With 中文 and Heading language left on Auto, new papers get Chinese headings.

  Interface language and topic names never change which version is printed; only Paper language and Version Priority do.

### Using the Question Bank on a phone

On a phone the menu folds into the ☰ button at the top right; a long menu scrolls inside itself. Buttons and tick boxes are larger on touch screens, and you can pinch to zoom into a preview (such as a solution image) without the window shrinking.

You can put the Question Bank on your home screen so it opens like an app, without the browser bar:
- **Android (Chrome):** open the Question Bank, then menu ⋮ → **Install app** (or **Add to Home screen**).
- **iPhone / iPad (Safari):** **Share** → **Add to Home Screen**.

Use the address **https://oqb.mathedu.info** for this. The install option does not appear on a plain `http://…:5000` address. On iPhone the home-screen app keeps its own sign-in, so sign in once inside it. On a computer, Chrome and Edge show an install icon at the right end of the address bar (or menu → **Cast, save and share** → **Install page as app**).

---

## 2. Dashboard — Browsing & Filtering

The dashboard is your main workspace. The left sidebar holds all filters; the main area shows question cards.

### Step-by-Step: Finding Questions

**Step 1 — Select a Subject**  
Choose from the Subject dropdown. This loads the available topics, years, and sections for that subject.

**Step 2 — Choose Source Type**  
Use the radio buttons: **DSE**, **CE**, **AL**, or **QB**. DSE/CE/AL are past papers; QB is the custom question bank.

**Step 3 — Apply Filters**

| Filter | How It Works |
|---|---|
| **Question Type** | **All**, **MC** (Multiple Choice), or **CQ** (Conventional). |
| **Years** | Multi-select dropdown (past papers only). Default is **Any** (no restriction, includes questions with no year). Click **Select all** to tick every listed option, or tick **(No year)** when available to include/find questions with no year. |
| **Section** | Multi-select dropdown of the sections available for the chosen subject and source (e.g. A, A1, B). Default is **Any** (every section, including questions with no section); **(No section)** appears when untagged questions exist. |
| **Topics** | Multi-select dropdown (default **Any**; **(Untagged)** appears when untagged questions exist). In **Advanced** mode you can switch between **OR** (any selected topic) and **AND** (all selected topics), show hidden topics, or tick **Include tagged in minor**. A subject can prefix each topic with its number, written as ordinary text (`01 Basic Algebra`), here and in the question tags, the tag editor and Batch Edit. That is on for every subject unless an admin turns it off. |
| **Subtopics** | Appears after selecting topics (default **Any**). In **Advanced** mode it also has OR/AND mode, show-hidden, and **Include tagged in minor**. Each subtopic shows its question count (follows the Question Type filter) and an **MC** and/or **CQ** chip for the question types it contains (always for the whole library, whatever the Question Type filter). A subject can also prefix the number as ordinary text (`1.1 Law of Indices`); that is off unless an admin turns it on. The number is not a chip. |
| **Show hidden** *(Advanced)* | The eye switch beside Topics, Subtopics, Chapters and Subchapters shows the items an admin has hidden (e.g. textbook chapters or retired topics). Off by default; your choice is remembered with your other filter settings. |
| **Chapters** *(Advanced)* | Filter by textbook chapter (separate from the topic system). Default **Any**. |
| **Subchapters** *(Advanced)* | Appears after selecting chapters. Default **Any**. |
| **Level** *(Advanced)* | Toggle pills: **Any** (default), **1**, **2**, **3**, or **Untagged**. |
| **QID Search** | Search directly by question ID (the **Strict** toggle appears in Advanced mode). See below. |
| **Version Priority** | A drag-to-reorder list (EN / CH / BI / ENO / CHO; ENO/CHO are official public-exam scans). The card preview shows the highest-priority version available for each question. Drag (or use the up/down arrows) to reorder; the top wins. Your order is remembered in the browser. |
| **Preview format** | In the **View** menu, a drag-to-reorder list like Version Priority (Image / Markdown / Word; the top wins). When a question has more than one kind of file, this picks which one the card shows, e.g. *Markdown → Image → Word*. It only chooses among the files of the top version above. Under the list, **Subject default** means you follow the order your subject admin set; once you reorder it says **Your order**, with **Use subject default** to go back. Your order is remembered per subject in this browser, and Present mode and the Answer / Solution preview use it too. A Word file shows as a picture of all its pages (up to 10); the first time, it may say it is still rendering. Generated papers are not affected (they use the Generate page's Format Priority). |

When a multi-select filter is set to **Any** (0 items ticked), it includes every question — including untagged questions. Ticking items highlights the button; if untagged questions exist and you tick every tagged item without ticking `(Untagged)`, the button reads **All tagged** so you can tell untagged questions are excluded.

If an advanced filter (such as Chapters, Level, or AND mode) is active while you are in **Easy** mode, a small notice appears above **Search** with **Show** (switches to Advanced mode) and **Clear** (resets only the hidden advanced filters).

**Step 4 — Click Search**  
The results panel updates (without a full page reload, powered by HTMX).

The counterclockwise arrow beside Search resets every filter to its default and keeps the subject you already have selected. A first visit, with nothing saved in this browser, still opens on Mathematics Compulsory Part (MATC) when you have access to it.

### QID Search

The QID search box at the top of the filter panel lets you find questions directly by their ID.

**Loose mode** (default — "Strict" toggle is OFF):  
Enter any words or numbers; they are matched in order anywhere in the QID.  
Example: `2025 Q1` finds `MATC_DSE_2025_P1_Q1`, `MATC_DSE_2025_P2_Q1`, etc.

**Strict mode** (toggle "Strict" ON):  
You control the exact pattern. Use `*` as a wildcard.  
Example: `MATC_DSE_2024*` finds all 2024 MATC DSE questions.  
Example: `*P2_Q5*` finds all Paper 2 Question 5 entries.

Typing `*` also works in loose mode (it switches to the strict pattern), so `*-*` lists every range question such as `Q16-17`.

Searching for a question that is split into parts finds its parts. This includes range questions: `Q16-17` finds the shared stem's questions `Q16` and `Q17`.

When QID search is active, other filters are ignored.

### Question Cards

Each card shows:
- QID, year, level, section, type badge
- Topic and subtopic
- Each card is laid out like a sheet: the QID, source and buttons across the top, the question itself on the left, and its tags in a column on the right. The tag columns line up down the whole list. Clicking anywhere on the card (except a button) ticks or unticks it.
- Preview — image, inline Markdown (rendered with KaTeX math), or a Word-document thumbnail of every page, up to 10 (auto-generated) with a download link for the original `.docx`. The small **Enlarge** button at the top-right corner of a preview opens it full-screen on a dark background. Use the zoom buttons or **+** / **-** to zoom, **0** to fit, and **Esc** or a click outside the page to close. When the original gathered DSE paper PDF is available for that year and subject, a small PDF icon button sits in the question header (between **Enlarge** and **Whole** on split questions, or at the left of the header buttons on standalone questions) and opens the original paper on the question's starting page in a new tab; the first open for a question can take a moment while the server locates the page. Format priority is **image > markdown > Word** by default; you can override it on the Generate page. Word thumbnails appear shortly after the first card load (a small "preview rendering…" placeholder is replaced live with the rendered PNG once the server has it).
- A question that has been split into parts shows as one **group** that reads like the original printed question. The shared background and every part are stacked on the left at the same size, so the text lines up as on the exam paper; a faint dashed line marks where it was cut. The background image is shown once, on the header row, and is not copied onto each part. A part that has no picture of its own (common when the whole question image sits on the shared background) shows a short note, “No question image for this part.”, in that row instead of a warning. A shared intro with no text of its own says “No shared text…”. Next to each part, on the right, are its tick box, the part label `(a)` (hover it for the part's full QID), icon buttons (Answer, Solution, Explain, Edit; hover for the name) and its tags. The QID, part count and whole-question buttons are in the header. Questions that only share a data block (no `(a)`/`(b)`) have no part letter on those rows. A part that has its own sub-parts, e.g. `(c)` with `(i)` and `(ii)`, appears as a **shared intro** row, and the `(i)`/`(ii)` labels are indented under it on the right. When the paper prints a new passage or table **between** two parts (for example a database table before `(c)` that `(c)` and `(d)` both use), it appears in its place as a **Shared · before (c)** row; its tick box selects the parts that use it, and selecting `(d)` alone still prints that table above it. When a part is short and its tags are long, there is some white space under that part; widen the window, or use the header's **Enlarge** button (four arrows), which shows the background and every part as one continuous page. Ticking the header ticks every part of that question (including parts on other pages of the result); ticking a shared-intro row ticks all its sub-parts; ticking a part row selects that part only. When only some parts are ticked the header shows a dash (partially selected); clicking it then selects the rest. The background is always added automatically when you generate or view, so the selection count is simply the number of parts. **Select All** ticks every part and therefore every header too. The chevron on the header collapses the parts. If the question was imported in parts mode, the header also shows a **Whole** button: click it to see the original unsplit scan of the whole question in place of the background and parts (**Enlarge** works on it too; click **Whole** again to go back to the parts). This archive image is for reference only — papers and Present always use the background + parts.
- **Counts and pages are whole questions.** A split question (parts `(a)` `(b)`) counts once. Questions that only share a data block (e.g. DSE Econ “Questions 16 and 17”) count separately and stay together on the same page under a header that says they share this data. All matched parts of a split question always appear together. The result line reads e.g. `12 questions · 47 parts` when the two differ; **Select All (N questions, M parts)** still selects the parts. **Explain** on a header or shared-intro row sends the background together with every part below it, so the tutor walks through the whole question; Explain on a part sends that part with its background (and any earlier parts it depends on).
- Answer/Solution buttons (if assets exist)
- **Explain** opens an AI tutor chat. You can type an optional first question before sending, or leave the box empty for a full explanation. The modal includes small QUE / ANS / SOL preview buttons for any assets that exist, so you can inspect the source material without leaving the chat.
- Comment text (if set)
- Correct percentage (if recorded, e.g. "75% correct")
- Marks (if recorded): a small `3m` badge on a part or single question, and `12 marks` (the total of all parts) in a split question's header
- An edit button (admins only)

### Page Size

Use the page size selector in the header bar to show 10, 20, 50, or 100 questions per page. The page numbers stay at the bottom of the screen as you scroll. Choosing another page fades the list and shows “Loading page…” on that bar until the new page arrives.

---

## 3. Sorting Questions

Click the **Sort** button (or the sort icon) in the question header bar to open the sort panel.

- **Add criteria** with the "+ Add" button
- **Drag rows** to change priority — top row has highest priority
- **Toggle direction** (↑ / ↓) per criterion
- Click **Apply Sort**

Available sort fields: QID, Question Number, Year, Level, Topic, Subtopic, Source, Section, Question Type, Correct %, Marks (part), Marks (whole question), Chapter, Subchapter, Created Time. **Marks (part)** uses each part's own marks; **Marks (whole question)** uses the total of all parts, so every part of a 12-mark question sorts as 12. Questions with no marks recorded go last when sorting smallest first.

**Question Number** is the numeric start of the paper token stored in the QID (`Q2`, `Q10`, `Q3a` → 3), not the optional sequential number generated for a document. It sorts numerically, so Q2 comes before Q10, and lettered parts follow their stem.

**Topic, Subtopic, Chapter and Subchapter** sort in the order set by the subject admin on the Topics / Chapters admin pages, not alphabetically. Subtopics follow their topic's position first. Untagged questions come last. The **Reorder blocks** dialog starts from this order too.

Sort configuration is preserved in your session as you navigate pages.

---

## 4. Selecting Questions

### Selection Controls (in the question header bar)

| Button | Action |
|---|---|
| **Select Page** | Select all questions on the current page |
| **Select All (N)** | Select all questions matching current filters (across all pages) |
| **Deselect All** | Clear all selections |

Individual questions can also be selected/deselected with their checkbox.

### Selection survives filter changes

Your selection is **independent** of the sidebar filter. Searching, paging, sorting, applying a saved search profile — none of these touch your selection. Only these actions change the selection:

- Ticking / unticking individual checkboxes, or Select Page / Select All / Deselect All
- The **×** on the selection count in the header
- Set Operations modal Apply (Replace / Append)
- Applying a Question Set
- **Changing the subject** (selections are subject-tied, so this auto-clears)

### Show Selected Only — viewing your full selection

Open the **View** dropdown in the question-list header and toggle **Show Selected Only**. While on:

- The page paginates through your **complete** selection (every selected question, regardless of the sidebar filter).
- Sidebar filters are temporarily ignored — a banner reminds you of this and offers a one-click **Show All** to turn the toggle off.
- Unticking a card while in this mode hides it immediately (it's no longer in the selection).

### What To Do With Selected Questions

Once you have a selection, the action buttons become active. On a narrower window the names hide and the icons stay; hover a button to see its name. On a phone the icons sit on their own row under the selection count.

- **Set** — open the Set Operations modal to save the selection as a named **Question Set**, or combine it with other saved sets via Union (∪), Intersection (∩), or Difference (\\). See [Question Sets](#10-question-sets).
- **Generate** — go to the document generation page
- **Viewer** — open presentation/review mode
- The **×** on the selection count — deselect all. It only appears once something is selected.

The selection count is shown in the header. When some ticked items are parts of split questions, it shows both numbers, e.g. **5 questions · 20 parts selected** (a question split into (a), (b), (c) counts once; each number of a shared-data range like Q16-17 counts as its own question).

---

## 5. Viewer / Presentation Mode

The viewer lets you review questions one by one in a large, clean layout — useful for classroom display or review sessions.

**Getting there**: Select questions on the dashboard, then click **Viewer**.

### Viewer Controls

- **← / →** arrow buttons (or keyboard arrow keys) to navigate between questions
- **QUE / ANS / SOL** toggle buttons to switch what is shown
- **Version Priority** drag-to-reorder list (EN / CH / BI / ENO / CHO) in the settings panel — the viewer shows the highest-priority version available
- The kind of file shown (image, Markdown, Word) follows the dashboard's **View → Preview format** for that subject. In Present, the preferred kind of file wins even over the version order, the same rule as a generated paper.
- Keyboard shortcut: `Q` = question, `A` = answer, `S` = solution

The viewer automatically falls back to ANS if SOL is not available and vice versa.

For a part of a split question, the Question panel first shows a collapsible **Shared background** block: the whole-question text, any intermediate intro (for example the text of `(c)` when you are viewing `(c)(ii)`), any shared text printed between parts (labelled **before (c)**), and — when the part is marked "uses earlier parts" — the earlier parts it refers to. This matches what the generated Word document prints before that part. If the question keeps an archived whole-question scan (imported in parts mode), a **Whole** button appears in the Question panel header: it swaps background + part for that single original image (zoom applies); click again to return. It stays on while you step through parts of the same question.

In each Question or Solution panel, a pencil button appears when the displayed asset is an image or a Word thumbnail. Click it to open that image in **Markup** in a new tab.

---

## 6. Toolbox / Markup

Open **My Stuff → Toolbox → Markup** to handwrite solutions or annotate an image on an infinite white canvas.

### Markup Basics

- **Draw**: use Pen or Highlighter. One finger or stylus draws.
- **Move around**: use two fingers to pan and pinch-zoom. The Hand tool pans with one finger.
- **Erase**: the eraser removes whole strokes/shapes.
- **Select**: use Lasso to draw around strokes or tap an imported image, then drag to move, use resize handles on images, or delete with the trash button / Delete key.
- **Text and shapes**: add text, straight lines, rectangles, or ellipses from the toolbar.
- **Lock size**: when enabled, new strokes keep a constant size in the final exported image. When disabled, the stroke feels constant on screen while zoomed.
- **Snap**: with Snap enabled, hold briefly at the end of a pen stroke to snap simple shapes such as straight lines.
- **Undo/Redo**: toolbar buttons or `Ctrl+Z` / `Ctrl+Y`.

### Adding Images

You can start with a blank canvas or import an image by:
- tapping **Import image** inside Markup → **Choose photo / file**, **Paste from clipboard**, or tap the paste box and paste (long-press → Paste on iOS),
- pasting an image anywhere on the canvas (when the import sheet is not focused),
- opening a QUE/SOL asset from Viewer / Presentation Mode,
- sharing an image to the installed Markup PWA on Android.

Markup autosaves locally on the same device after each edit and offers to restore the previous drawing when you refresh or reopen the page. If you arrive with a shared/import URL (`?img=…`), you still get the restore prompt first — choose **Restore** to continue the saved drawing, or **Start new** to discard it and load the incoming image. It does not save drawings to the server.

### Exporting

Tap **Share** to create a PNG. The export is automatically cropped to the imported image and drawn regions, with a white background. If the device supports file sharing, the system Share sheet opens; otherwise the PNG downloads.

### Installing on Mobile

When Markup is opened in a normal browser tab (not yet installed), a floating **ℹ️ info** button appears at the bottom-right. Tap it for step-by-step install and share instructions for your device.

On **Android Chrome**, open Markup once and choose **Add to Home screen** / **Install app**. After installation, Android can show Markup as a target when sharing image files from Gallery/Photos.

On **iPhone/iPad**:

1. Open Markup in **Safari** → **Share** → **Add to Home Screen** (optional but recommended).
2. **Recommended:** copy a photo (Photos → Copy), open Markup, tap **Import** → **Paste from clipboard** (or tap the paste box and paste).
3. **Optional Share shortcut:** tap **ℹ️** and follow the manual Shortcuts recipe (Convert Image → Base64 → Copy → Open URL). iOS 15+ often rejects unsigned shortcut downloads — use the **Try “Add to Shortcuts” link** or build the shortcut by hand in the Shortcuts app. If a signed copy is deployed on the server, the download link serves that instead.

When a Share shortcut opens Markup with `?ios-share=paste`, the same Import sheet appears with paste-focused instructions.

---

## 7. Generating Word Documents

### Getting There

1. Select questions on the dashboard
2. Click **Generate**
3. Configure options on the generation page
4. Click **Generate Document**
5. The document is created in the background — a progress indicator appears
6. When complete, a download link appears. You can also find the file in **My Files**

The **Selected Questions** panel on the right is what this paper will include. Drag a row to change the order (that switches the sort to manual order). The eye button opens a quick preview. The × button asks you to confirm, then takes that question off this paper. The question stays in the question bank, and it stays ticked on the dashboard, so choosing **Generate** again from the dashboard includes it. Refreshing the Generate page keeps the removal. If you remove every question, **Generate** is disabled until you go back and select some.

### Generation Options

In **Easy mode** (the default in the top navigation bar), the page stays compact with the everyday choices: presets, file name, answers placement and MC/CQ answer types, basic numbering/display switches, and question order. If a loaded preset, regenerated file, or previous edit has non-default advanced options active, they stay in effect and a small notice above **Generate** lists them with a **Show in Advanced mode** button.

Switching to **Advanced mode** reveals fine-grained controls (answer fallback, answer source, compact MC key layout, starting number, long-question stem handling, answer QIDs, custom block order) plus the three **Advanced options** sections:
- **Asset selection** — version and format priority, image width
- **Document structure** — info lines, section headings, split-to-ZIP, and cross-topic notation
- **Spacing and pagination** — MC/CQ spacing, keep-together, and answer/solution spacing

Advanced sections are collapsed initially. A **customized** badge appears when a section differs from its defaults, and loading a preset, regenerating a file, or clicking **Show in Advanced mode** automatically opens customized sections so active settings are not hidden.

#### Sort Order
- **Custom Sort** — drag-to-reorder multi-level sort (same as dashboard sort)
- **Selection Order** — output questions in the exact order you selected them

#### Answers

**Answers** sets where answers go:

| Choice | What Gets Generated |
|---|---|
| Questions only | Just the questions |
| After each question | Each question immediately followed by its answer or solution |
| After all questions (new page) | Full question section, then a separate answers section |

When answers are included, pick what to print separately for **MC questions** and **CQ questions**: **Answer**, **Solution**, or **No answer** (MC also offers **Compact answer key** when answers go after all questions). For example, MC = Compact answer key and CQ = Solution gives a short MC key plus full CQ solutions. Questions with no type set count as CQ. The answers section is titled "ANSWERS", "SOLUTIONS", or "ANSWERS AND SOLUTIONS" depending on what it contains.

**If the chosen type is missing, use the other** (on by default): when a question has no solution, its answer (image or Answer Text) is used instead, and vice versa. A solution or answer on the parent question still takes priority over this swap. Turn it off to get a "[SOL not available ...]" placeholder instead. Files and presets saved before this option existed keep it off when regenerated or loaded.

#### Answer Source (when answers are used)
- **Image First** — uses the ANS image; falls back to the Answer Text field if no image
- **Text First** — uses the Answer Text field; falls back to the ANS image

#### Compact MC Answer Keys
Choose **Compact answer key** for MC questions (answers after all questions only) to place each contiguous run of MC answers in a space-saving block. The key settings appear directly under **Content and answers**. Compact keys always use the question's **Answer Text** field rather than the long ANS image.

- Choose a visible **Word table** or **Whitespace / tabs and new lines**.
- Set **Answers per row** (default 5).
- Optionally set **Maximum rows**; leave it blank to calculate rows automatically. A full block is followed by another block.
- When generated sequential numbering is enabled, independently choose per-answer numbers and/or a `Q21–Q40` title above each block.
- If generated numbering is off, those two labeling choices are hidden and compact answers remain available without generated labels.
- CQ answers keep their normal rendering (Answer or Solution, as chosen for CQ) in their original position. An MC question with missing, multiline, or unusually long Answer Text is printed in full as an Answer (using the fallback above) and separates adjacent compact blocks.
- For MC answers in compact mode, **Answer Preference** and **Show Question ID as Heading** are ignored. CQ answer headings are unchanged.

#### Output Format
Generation always produces **Word (.docx)** — there is no longer a DOCX/PDF radio on this page.

If you also want a PDF version you have two equivalent options:
- **On the Generate page**: once the green "Document <name> is ready!" banner appears, click the red **Get PDF** button right next to **Download**. The button shows a spinner while Word builds the PDF on the server. A large paper can take several minutes; the page keeps checking in the background, then the browser downloads the file. The button flips into a solid red **Download PDF** link so any later click is instant.
- **On the My Files page**: click the red PDF button beside the green Download button on the row. Same flow, same caching. If a PDF was already built, that button is the solid one and downloads straight away.

Either way, the first click builds the PDF using Microsoft Word on the server (equations, MathType objects, and embedded objects are preserved with full fidelity) and the result is cached on disk. Deleting the row also removes its cached PDF. For split jobs the PDF button produces a `.zip` of `.pdf` files (one per group) with the same structure as the source ZIP. Open that zip to get the individual PDFs.

#### Format Priority
When a question has both an image (IMG), a Markdown (MD), and a Word document (DOC) for the same slot, this widget controls which format wins. Drag the chips to reorder. Default is `IMG → MD → DOC`.

- For Word-document-heavy questions where MathType / embedded objects matter, move **DOC** to the top.

#### Image width
Under Asset selection, **Image width (IMG assets)** sets how wide question images are printed. The printable width of the page is 18.46 cm (A4 minus the margins).
- **Original size** (default): the image keeps its own size, and only an image wider than 6 in (15.24 cm) is shrunk. This is how papers were always generated.
- **Full page width**: every question image is stretched or shrunk to the full printable width. Useful when crops are narrower than the page (for example many ICT crops).
- **Custom width**: a percentage of the printable width (10–100 %, default 85 %); the page shows the resulting width in cm.

With Full or Custom, answer and solution images keep their original size unless you tick **Also scale Answer / Solution images** (left off so small answer images such as MC letter images are not blown up). A very tall image is shrunk so it still fits on one page. Presets and regenerated files keep the choice. Markdown and Word-document questions are not affected.

#### Version Priority
A drag-to-reorder list of all versions: **EN** (English), **CH** (Chinese), **BI** (Bilingual), **ENO** (English Official), **CHO** (Chinese Official). For each question, generation uses the highest-priority version available (then the best format within it). Drag — or use the up/down arrows — to reorder; the top wins. ENO/CHO (low-quality official public-exam scans) sit last by default.

#### Spacing
Set separately for MC and CQ questions:
- **Before question**: skip N lines, start from a new page, or **By marks (subject rules)**
- **After question**: skip N lines, add a page break, or **By marks (subject rules)**

Both start at skip 0 lines before and skip 1 line after. Choose **New page** for CQ if you want each long question on its own page.

**By marks** lets the question's marks decide the space, using rules your subject admin set up. For example, "up to 7 marks: no extra space before; more: start a new page", and after each part "2 marks: 4 lines; up to 9 marks: a page break; more: 2 page breaks", so a long part gets blank answer pages. *Before* looks at the whole question's total marks and applies once, before its first part. *After* depends on the subject: either after each part, using that part's marks, or (as in Maths) once after the whole question, using its total, with the parts printed straight after each other. A question with no marks recorded, or one that no rule covers, gets the number of lines typed next to **Skip … lines**.

Under each **After** group, **Skipped lines are** chooses **Blank space** (default) or **Answer lines**. Answer lines are full-width ruled lines for students to write on, spaced like an exam answer book, so 10 answer lines take more room than 10 blank lines. They apply to the space after each question or part, whether it is a fixed number or comes from **By marks**. Page breaks still give blank pages, and the answers section (and answers printed straight after each question) always uses blank space.

Below the two cards you can see which subjects in your selection have rules (a green badge) and which do not. Click **Edit marks rules** to see them. You can change them for the paper you are making: edit the bands or the per-mark numbers and click **Use for this paper**. The subject's badge turns amber, `(edited)`, and Generate uses your version. Nothing is saved for anyone else; **Use saved rules** goes back to the subject's rules. Regenerating a file from My Files brings your edits back. Subject admins also see **Save as subject default**, which changes the rules for everyone.

In "All Questions Then..." modes, you can also choose whether to apply the same spacing to the answer section.

#### Display Options

| Option | Description |
|---|---|
| Show QID on questions | Prints the QID (e.g. `MATC_DSE_2024_P1_Q5`) above each question — **once per question**. For a split question the line sits above the shared background (or above part (a) if there is no background); parts `(a)`, `(b)`, … are not re-labelled, since the image already shows the letter. |
| Show QID on answers | Same, but for the answer section (again once per question, above the first part's answer) |
| Show correct % | Appends the correct percentage: `MATC_DSE_2024_P1_Q5 [75%]` |
| Generate sequential question number | Adds runtime `1.`, `2.`, `3.` numbers to this generated paper; this is separate from the real-paper Question Number in the QID. Enabled by default for a new generation; regeneration and presets preserve their saved choice. Parts of the same long question share one number, printed once at the top of the question; a shared MC preamble does not consume a number. |
| Long questions / shared stems | **Only the parts I selected (plus their shared background)** (default) prints the stem plus the parts you ticked. **Every part of each selected question** prints the whole tree even if you only selected some parts. Ticking the grey header on the dashboard always includes every part. A part marked **uses earlier parts** (badge on its card) also brings the earlier parts of that question along as background when you select it alone, because its wording depends on them. |
| Starting number | The first sequential number (default 1) |
| Page numbers | Adds a page number in the footer of every page |
| Keep together | Prevents the QID/info line from being split from its image by a page break |

#### Info Line (per question)
Adds a small italic line below the QID with selected metadata:
- Topic, Subtopic, Chapter, Subchapter (tick any combination)

#### Section Headings
Inserts a centred bold heading whenever the selected field changes as you go through the questions. Useful for grouping:
- "Number and Algebra | Chapter 3" as a heading before the first question in that group

#### Split to ZIP
Tick one or more fields under "Split documents by". Instead of one `.docx`, the output is a `.zip` containing one file per group.
- Example: tick "Topic" → one file per topic
- To get the PDF version of a split job, use the **PDF** button beside Download in My Files — it builds a `.zip` of `.pdf` files mirroring the source structure.

#### Numbering and question-type suffix (section headings and split file names)
Two options under Document structure change how section headings and split file names are labelled:
- **Number topics / subtopics** — prefixes the number from the subject's saved topic list: topics `01`, `02` …, subtopics `1.1`, `1.2` … (hidden topics and subtopics are not numbered). The numbers come from the full list, so a paper containing only topic 3 still says `03`. Two sub-options set the zero padding: **Zero-pad topic** (on by default: `01`; off: `1`) and **Zero-pad subtopic** (off by default: `1.1`; on: `01.01`). Admins can see the numbers each topic will get on Admin → Topics.
- **Append question types** — adds `MC`, `CQ` or `MC CQ` after the subtopic (or after the topic when the subtopic is not part of the heading), based on the questions actually in that section or file.
- Example: splitting by Topic + Subtopic with both ticked gives files like `01 Basic Algebra - 1.1 Law of Indices MC CQ.docx`.

#### Denote Cross-Topic
Appends `[Cross Topic: X, Y]` to the info line when a question has minor topics in addition to its primary topic.

#### Heading language
Under Document structure, **Heading language** sets the language of the topic / chapter names and fixed words the document prints: section headings, the info line, split file names, the `ANSWERS` / `SOLUTIONS` title and the Cross Topic note.
- **Auto** (default) follows the first version in your Version Priority: EN → English, CH → 中文 (`答案`, `跨課題`), BI → both (`Basic Algebra 基礎代數`).
- **English**, **中文** or **Both** forces that choice.

A topic with no Chinese name is printed in English. The question images and files themselves are chosen by Version Priority, not by this option. Presets and regenerated files keep the choice.

### File Name
Enter a name (without extension). A timestamp is appended automatically. Leave blank to use `questions_TIMESTAMP`.

---

## 8. My Generated Files

Navigate to **My Files** (top navigation).

Generated files are organised into **sections** (folders). Every account starts with a built-in **Latest** section where new files automatically land — you can drag files out into your own sections to keep things tidy.

Each section row shows its file count, sort, page size, and a status:
- **Pending / Generating** — being created in the background (only those sections auto-refresh, every 5 seconds)
- **Completed** — ready to download
- **Failed** — hover the status for an error message

### Sections (folders)
- **New section** button (top-right) — create a section with any name.
- **Drag the grip** at the left of a section header to reorder sections vertically (Latest is always first).
- **Three-dot menu** on the section header → **Rename**, **Share section…** (super admin), **Delete**. Deleting a section moves its files back to **Latest** — nothing is destroyed.
- **Collapse** with the chevron next to the name; the open/closed state is remembered server-side.
- **Sort dropdown** in the header switches the sort order: Created, Name, Completed, Question count, or **Manual order** (drag files into the order you want).
- **Per-page dropdown** chooses 5 / 10 / 25 / 50 / 100. Each section paginates independently.

### Drag-and-drop files
Every file row has a grip handle. Drag a file onto another section's body to move it; drag within the same section to set a manual order (the section's sort is then set to "Manual"). Shared-with-me rows are read-only and cannot be dragged.

### Inline rename
Double-click any section name (except Latest) or file name to rename in place. Press Enter to save or Esc to cancel.

### Actions Per File

| Button | Action |
|---|---|
| Download (green) | Download the source `.docx` (or `.zip`) file |
| PDF (red) | Download a PDF version of the file. First click for a row builds it on the server (Word converts your DOCX → PDF; for split ZIPs, every inner DOCX is converted and re-zipped); subsequent clicks on the same row are instant — the PDF is cached on disk and the button turns solid red. Hidden for legacy rows where the source is already a PDF |
| Re-generate | Go back to the generation page with all the same settings pre-filled |
| Re-filter | Restore the original dashboard filter that was used for this file |
| Share (super admin) | Pick users who should see this file in their **Shared with me** section |
| Delete | Remove the file, its cached PDF (if any), and the database record |

### Bulk operations
Select files (checkbox per row, **Ctrl/Cmd+A** to select all, **Delete** key to bulk-delete). A sticky bar appears at the top of the page:
- **Download ZIP** — packages every selected file into a single `.zip` and downloads it.
- **Move to** — drop the selection into any of your sections.
- **Share to users…** (super admin only) — share every selected file with the chosen users.
- **Delete** — remove the selection.

### Shared with me
If a super admin shares any file or section to you, an extra **Shared with me** section appears at the bottom of your page. The rows are read-only — you can download them, but cannot drag, rename, or delete. The sharer's username is shown next to each row.

### Search
The top-bar **Filter files by name** box filters across **every page of every section** (server-side) and highlights matches inline. Section file-count badges automatically reflect the post-filter total.

> Super admins can toggle **Show all users** to see and manage everyone's files.

---

## 9. Saved Search Profiles

Navigate to **Profiles** (top navigation).

### Saving a Profile

1. Set up your filters on the Dashboard
2. Click the **floppy disk** (💾) icon in the Filters panel header
3. Enter a profile name and click Save

### Loading a Profile (two ways)

**From the Dashboard (fastest):**
1. Click the small **folder** icon in the Filters panel header (next to the floppy save icon)
2. Pick a profile from the menu — starred profiles appear first, then your other profiles, then any profile **Shared by admins**
3. Your filters and question list update immediately

**From the Profiles page:**
1. Go to **My Stuff → Search Profiles**
2. Click **Apply** next to any profile — you are taken to the Dashboard with that filter applied

### Starring Profiles

Click the **star** icon next to any profile to mark it as a favourite. Starred profiles always appear at the top of the list and in the Dashboard dropdown. Click again to unstar.

### Shared Profiles (admin-curated)

Super admins can mark any profile as **Shared** so it appears in every user's dropdown and Profiles page (under the "Shared by admins" optgroup or with a green "Shared" badge). You can apply shared profiles freely, but only the owner or a super admin can edit, delete, star, or unshare them.

### Managing Profiles

- **Delete** individual profiles with the trash icon (own profiles or, for super admins, any profile)
- **Bulk Delete** using the checkboxes and "Delete Selected"
- **(Super admin)** click the green share icon to share / unshare a profile with all users

---

## 10. Saved Generation Presets

Generation presets are reusable templates of the **generation options** (answer mode, spacing, info/section/split fields, version priority, sort, etc.). They are independent of any specific question selection — load a preset to instantly restore all the options without changing which questions are selected.

Navigate to **My Stuff → Generation Presets** to view and manage your presets.

### Saving a Preset

1. Go to the **Generate** page (after selecting questions on the Dashboard)
2. Configure all the options the way you want them
3. Click **Save as preset** in the Presets bar at the top
4. Enter a name and click **Save**

> Saving with an existing name **overwrites** that preset, so you can iterate quickly.

### Loading a Preset

1. On the **Generate** page, open the **Load preset…** dropdown
2. Three sections appear: **★ Starred** (your own favourites), **My presets** (your other presets), and **Shared by admins** (presets shared by super admins, with the owner's name shown)
3. Select one — all your generation options are instantly restored
4. Your current question selection is **not** touched

### Starring Presets

On the **Generation Presets** page, click the star icon next to any preset to favourite it. Starred presets are pinned to the top of both the management page and the Generate-page dropdown.

### Shared Presets (admin-curated)

Super admins can mark any preset as **Shared** so it appears in every user's preset dropdown and Generation Presets page. Shared presets show a green "Shared" badge plus the owner's name. You can use shared presets freely, but only the owner or a super admin can edit, delete, star, or unshare them.

### Managing Presets

- **Delete** individual presets with the trash icon (own presets or, for super admins, any preset)
- **Bulk Delete** using the checkboxes and "Delete Selected"
- **(Super admin)** click the green share icon to share / unshare a preset with all users

---

## 11. Question Sets

A **Question Set** is a saved, named list of questions for a single subject. Sets let you build up a custom collection of questions across multiple searches and combine them with **set algebra** — Union (∪), Intersection (∩), Difference (\\) — to produce arbitrary groupings.

Typical workflow: search Topic A and select some questions, switch to Topic B and select more, save each round as its own set, then on a later session combine them with `SetA ∪ SetB ∩ ¬SomeOther` (well — minus `SomeOther`) to get exactly the mix you want.

### Opening the Set Operations modal

On the Dashboard, click the **Set** button (between **Manage** and **Generate**, with an intersect icon). The modal opens with three areas:

- **Available Sets (left)** — five kinds of source chips:
  - **Selection** (live, mirrors the dashboard's tick boxes)
  - **Filter Result** (every question matching your current sidebar filter, across all pages — useful for trimming the selection to whatever the filter currently shows)
  - **Result** (the previous Evaluate output; appears after the first Evaluate)
  - **Scratch Sets** (named snapshots saved in your browser only, see below)
  - Your saved Question Sets for the current subject, grouped Starred / My sets / Shared by admins
- **Expression bar (top right)** — a chip-by-chip view of your formula. Tap a set on the left to add it; tap operator buttons (∪, ∩, \\) and parentheses to build up the expression. Backspace removes the last chip; Clear empties the bar.
- **Result (bottom right)** — appears after you click **Evaluate**, with three actions: **Replace Selection**, **Append to Selection**, and **Save Result as set…**.

> Tip: `Selection ∩ Filter Result` followed by **Replace Selection** is the way to "trim my selection to the current filter" — useful after you change a filter and want to drop the questions that no longer match.

### Scratch sets (browser-only snapshots)

Click the small copy icon next to **Selection**, **Filter Result**, or **Result** to save a frozen snapshot under a name you choose. These **scratch sets**:

- Are saved in your browser (localStorage) and survive across reloads.
- Are tied to the current subject — they only show up when that subject is active.
- Can be **renamed** or **deleted** with the inline icons next to each row.
- Can be cleared in bulk for the current subject via **Clear all** at the top of the section.
- Are NOT synced to the server. To make a scratch shareable / persistent across browsers, append it as the only chip, click Evaluate, then **Save Result as set…** to promote it to a regular saved Question Set.

Workflow example:

1. Filter Topic A, select 5 questions, click **Set** → Duplicate Selection as `Topic A picks`.
2. Filter Topic B, select 8 questions, Duplicate Selection as `Topic B picks`.
3. Open Set Operations again, build `Topic A picks ∪ Topic B picks`, **Evaluate**, **Replace Selection**.
4. You now have a 13-question selection combining both topics, without ever committing them to a server-side set.

### Saving a set

You can save a set in three ways:

1. From the modal: **"Save current Selection as set…"** (no formula needed) — names and saves whatever is currently selected on the dashboard.
2. From the modal: **Evaluate** an expression first, then **"Save Result as set…"**.
3. From the manage page (`My Stuff → Question Sets`): rename existing sets.

> Saving with an existing name (for the same subject) **overwrites** that set's contents, so you can iterate quickly without producing duplicates.

### Applying a saved set

- From the manage page: click **Apply** next to a set. The dashboard opens with the matching subject preselected, the saved questions loaded as your selection, and "Show Selected Only" enabled so you immediately see them.
- From the Set Operations modal: tap a saved set chip → tap a `∪` / `∩` / `\\` operator → tap another set → **Evaluate** → **Replace Selection** or **Append to Selection**.

### Sharing sets

Super admins can mark any set as **Shared** so it appears for every user with access to that subject (under "Shared by admins" inside the modal, with a green badge on the manage page). You can use shared sets freely, but only the owner or a super admin can edit, delete, star, share, or rename them.

### Subject scoping

Sets are tied to a single subject. The modal only shows sets for the subject currently selected in the dashboard. Saving a set always uses the active dashboard subject. If you switch subjects, the available-sets list changes accordingly. (Cross-subject expressions are not supported.)

---

## 12. Requests — Reporting a Problem

Use **Requests** when something is wrong: a wrong tag or answer, a typo in a question, a missing image, a page that does not work, or an idea. A request is a conversation, like a chat. The subject's admins and the AI agent read it, answer, and may ask you for more information.

### Reporting

- **About questions:** select them on the dashboard and click **Report** in the header bar. You can also click the flag in the Enlarge view of one question. Admins have a flag in the Edit window and **Report issue** in Question Management.
- **About anything else:** click **Report** with nothing selected, or **Requests → Report a problem** in the top bar.

The form opens in a new tab with the questions already linked. Give it a short title, pick the kind (**Problem with questions**, **General**, **App bug** or **Feature request**) and describe the problem. To add a screenshot, paste it into the text box (Ctrl+V). You can also drag files onto the box or click **Attach files**. By default you can attach up to 10 files of 20 MB each per message; your administrator may change these limits.

Your administrator decides which role may report; by default every **User** can. If you do not see the Report buttons, ask them.

### Following up

**Requests** in the top bar lists your requests. A red number shows how many have new messages. Open a request to read the replies and answer. While a request is open on your screen, new replies and status changes appear by themselves within a few seconds; you do not need to refresh the page, and what you are typing is kept. If you have scrolled up, a **New messages** button takes you to them. Click a picture in the conversation to see it larger; use **Previous** / **Next** (or the arrow keys) to move between the pictures and **Download** to save one. The agent can send pictures and files too. Its status tells you where it stands:

| Status | Meaning |
|---|---|
| **Open** / **In progress** | Waiting for the agent or an admin / being worked on |
| **Needs more info** | Someone asked you a question. Your reply sends it back to them |
| **Awaiting approval** | The agent proposed a change that a subject admin must approve first |
| **Approved** | An admin approved; the agent will make the change on its next run |
| **Resolved** | Fixed. If the problem is still there, reply; that reopens it |
| **Closed** | Finished. Nothing more can be added |

You can close your own request at any time: in the **Status** card pick **Closed** and click **Change status**.

**Who sees a request:** you, the admins of the subjects of the linked questions, super admins and the AI agent. A request with no question and no subject is seen only by you, super admins and the agent. When your administrator has set up the agent's wake-up link, the agent usually answers within a minute or two; otherwise it may take a few hours, because it checks OQB on a schedule.

---

## 13. Troubleshooting

| Problem | Likely Cause | Fix |
|---|---|---|
| "No Access" on Dashboard | No subject permissions assigned | Ask your administrator to grant you access |
| Images not loading | SOURCE_PATH misconfigured, or file missing | Check with your administrator |
| Generation "Failed" | File permission issue, missing asset file | Check the error message; contact administrator |
| QID search returns wrong results | Using wrong mode | Try toggling Strict mode on/off |
| Viewer shows wrong version | Version priority order | Reorder the Version Priority list in the viewer settings panel so your preferred version is on top |
| Profile doesn't restore correctly | Subject may have changed | Re-apply filters manually and save a new profile |

---

## 14. Quick Reference

### Keyboard Shortcuts (Viewer)
| Key | Action |
|---|---|
| `←` / `→` | Previous / Next question |
| `Q` | Show question |
| `A` | Show answer |
| `S` | Show solution |

### QID Format
```
MATC_DSE_2024_P1_Q5
 │     │    │   │  └─ Question number (Q5, or Q5a / Q3ci for parts, or Q23-24 for a shared preamble)
 │     │    │   └──── Paper
 │     │    └──────── Year
 │     └───────────── Source (DSE/CE/AL)
 └─────────────────── Subject
```

The dashboard groups lettered parts under their shared stem when those parts exist. Text printed between parts has its own QID such as `Q7~c` ("before (c)"); the parts after it keep their usual QIDs (`Q7c`, `Q7d`). Math questions that were never split still appear as one card each.

### Sort Fields Available
QID · Question Number · Year · Level · Topic · Subtopic · Source · Section · Question Type · Correct % · Marks (part) · Marks (whole question) · Chapter · Subchapter · Created Time

### Answer Modes Summary
| Code | Short name |
|---|---|
| `QUE_ONLY` | Questions Only |
| `QUE_ANS` | Q + Answer |
| `QUE_SOL` | Q + Solution |
| `QUE_THEN_ANS` | All Qs → All Answers |
| `QUE_THEN_SOL` | All Qs → All Solutions |
