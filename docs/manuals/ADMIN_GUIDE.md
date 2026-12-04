# Online Question Bank System — Administrator Guide

> Operator manual for humans. Agents and developers should start at [OVERVIEW.md](../../OVERVIEW.md); the runtime facts for the current host are in [docs/core/01-runtime-and-ops.md](../core/01-runtime-and-ops.md) and the full settings table in [docs/core/06-system-settings.md](../core/06-system-settings.md).

---

## Table of Contents

1. [Installation & Setup](#1-installation--setup)
2. [Environment Configuration](#2-environment-configuration)
3. [Database Initialisation](#3-database-initialisation)
4. [Starting the Application](#4-starting-the-application)
5. [User Management](#5-user-management)
6. [Topic & Chapter Management](#6-topic--chapter-management)
7. [Question Management & Tagging](#7-question-management--tagging)
8. [File Ingestion (Smart Import)](#8-file-ingestion-smart-import)
9. [Export & Import](#9-export--import)
10. [Database Health & Sync](#10-database-health--sync)
11. [Toolbox](#11-toolbox)
12. [File Browser](#12-file-browser)
13. [System Settings](#13-system-settings-super-admin)
14. [Backup & Recovery](#14-backup--recovery)
15. [Production Deployment](#15-production-deployment)
16. [Troubleshooting](#16-troubleshooting)

---

## 1. Installation & Setup

### Requirements
- Python 3.8+
- MariaDB 10.x or MySQL 8.x
- Windows or Linux

### Steps

```bash
# 1. Clone / copy project to server
# 2. Create virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux/Mac

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment (see Section 2)
copy .env.example .env

# 5. Create the database in MariaDB
# In MySQL client:
CREATE DATABASE oqb2 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

# 6. Initialise tables and default data
python init_db.py

# 7. Start the application
python run.py
```

### Windows Quick Start

Run `quickstart.bat` to set up the virtual environment and install dependencies automatically.

---

## 2. Environment Configuration

Copy `.env.example` (in the repo root; it documents every key) to `.env` and edit:

```ini
# Database
DB_HOST=localhost
DB_USER=root
DB_PASSWORD=your_password
DB_NAME=oqb2

# Flask
SECRET_KEY=change-this-to-a-long-random-string
FLASK_DEBUG=1          # Set to 0 in production

# Paths
SOURCE_PATH=Q:\Source              # Where question image/doc files live (read-mostly library)
STORAGE_PATH=Q:\Storage            # Unified app-managed tree (Shared / System / User)
# Optional fine-grained overrides (default to subfolders of STORAGE_PATH):
#   SHARED_PATH, SYSTEM_PATH, USER_PATH, PDF_SOURCE_PATH, DOC_THUMBNAIL_PATH
OUTPUT_PATH=C:\oqb2\output         # LEGACY fallback for pre-migration generated docs

# AI Tools (optional — proofreading + Markdown generation)
LLM_API_KEY=                       # Global fallback LLM API key (per-endpoint keys override it)
LLM_KEY_SECRET=                    # Optional Fernet secret for encrypting UI-entered endpoint keys (else SECRET_KEY)
AI_TOOLS_ENABLED=1                 # Master on/off (also editable in System Settings)
LLM_IMAGE_MAX_DIM=1600             # Image downscale long-edge in px (also in System Settings)
```

**Important**:
- `SOURCE_PATH` must be readable by the Python process. On Windows, this can be a network share (e.g. `Q:\Source`).
- `STORAGE_PATH` must be **writable and on the same drive as `SOURCE_PATH`** (the File Browser refuses roots on other drives). Its `Shared` / `System` / `User` subfolders are created automatically at startup.
- `OUTPUT_PATH` is now only a legacy fallback for generated documents created before the storage migration; new documents are written to `STORAGE_PATH/User/<username>/generated`. Run `python cli.py migrate-storage` to relocate existing files (see §14).
- Never commit `.env` to version control.
- AI Tools keys are optional — leave them blank if you don't use the feature. Rotating `LLM_KEY_SECRET` (or `SECRET_KEY` when it's blank) invalidates any endpoint API keys stored encrypted in the DB.

---

## 3. Database Initialisation

```bash
python init_db.py
```

This creates all tables and inserts:
- **Default subjects**: MATC, MAT1, MAT2, ICT
- **Default admin user**: `admin` / `admin123` — **change this password immediately**
- **Sample topics** for MATC (optional, for testing)

To add additional subjects, insert rows directly into the `subjects` table:
```sql
INSERT INTO subjects (id, name) VALUES ('PHY', 'Physics');
```

### Upgrading an existing database (Versions refactor)
The asset **language** column was renamed to **version** and the enum widened to include `ENO`/`CHO`. Existing deployments auto-upgrade on first startup (an idempotent `INFORMATION_SCHEMA` check in `app/__init__.py` runs `ALTER TABLE question_assets CHANGE COLUMN language version ENUM('EN','CH','BI','ENO','CHO')`). To run it manually instead — e.g. on a DB copy first — use the idempotent standalone script:
```bash
python migrate_versions.py
```
It is safe to run repeatedly; it renames `language`→`version` (carrying the `uq_asset_identity` unique index over), or widens an existing `version` enum, or does nothing if already up to date.

---

## 4. Starting the Application

### Development
```bash
python run.py
# Listens on http://0.0.0.0:5000. Reloader on, interactive debugger off.
```

### Windows boot start

On the school host, double-click **OQB Server** on the desktop, or run `oqb.bat` in the repo. That window shows whether the server is up, the login-page health check, the database port, and the log. From the same window you can view or follow the log, and start, stop, or restart the server. Stop and restart take the site offline; both ask before they do it.

Windows also starts the server about 15 seconds after boot, including when the computer is sitting at the sign-in screen. The boot task is named **OQB2 Server**. It has no window of its own. The log is `STORAGE_PATH\System\logs\oqb-server.log`.

Menu **8** installs or repairs that task. Word and PDF are more reliable before anyone signs in if you let Task Scheduler store the Windows account password. Windows keeps the password; it is not written into the OQB folder. The stored password is used the next time the server starts. Restart from the console when you want the running process to pick it up. If PDF export fails while nobody is signed in, run menu 8 again and store the password.

Do not also run `dev-server.bat` while the boot task is already serving port 5000.

### Production (gunicorn + nginx)
```bash
gunicorn -w 4 -b 127.0.0.1:5000 "app:create_app()"
```

Configure nginx to proxy to `127.0.0.1:5000` and serve HTTPS.

---

## 5. User Management

Navigate to **Admin → Users** (Super Admin only).

### Roles Per Subject
Each user has a permission level for each subject independently:

| Role | Browse | Generate Docs | Admin Panel |
|---|---|---|---|
| **No Access** | ❌ | ❌ | ❌ |
| **View Only** | ✅ | ❌ | ❌ |
| **User** | ✅ | ✅ | ❌ |
| **Admin** | ✅ | ✅ | ✅ (their subjects) |
| **Super Admin** | ✅ | ✅ | ✅ (all subjects + user mgmt) |

### Adding a User
1. Click **Add User**
2. Enter username, password, and whether to grant super admin
3. Save, then open **Permissions…** on that user's row and set each subject

### Editing Permissions
The page is a table: search, filter (status, local / SMS-linked / JIT, super admins, subject, group), and 25 users per page. Disabled accounts are hidden until you choose **Show disabled**. The Access column is the effective level: the highest of the personal permission, every group the person belongs to, and the SMS level.

Open **Permissions…** on a row. The side panel lists every subject: the personal permission (saves immediately, one subject at a time), the level inherited from groups (read-only), the SMS level (read-only), and the effective level. Tick **Groups** and press **Save groups** to change which groups this person belongs to.

**User Groups** (Admin menu, or the button on this page) is where you define a group: a name, a role on each subject, and the people in it. A person can be in several groups. On each subject they receive the highest role any of those groups grants. A group never removes a personal permission or an SMS level, and it cannot make someone a super admin. Deleting a group removes only what people inherited from it.

### Changing your own password
On your own row, click **Change password**, enter the new password, and save. Your username and super-admin role stay as they are. You cannot delete your own account.

### Disabling or deleting a user
- **Disable account** (button on the user row, next to the actions menu) is the action for staff who leave: the user is signed out and cannot sign in, and their files, presets, sets and shares are kept. **Enable account** undoes it. SMS never re-enables an account you disabled. Disabled users are hidden in the table until **Show disabled**.
- **Delete** is a permanent **erase**. The dialog first shows what will go: generated files (and their PDFs), My Files sections, search profiles, generation presets and question sets (shared ones too — they are not handed to anyone), file shares in both directions, and the files in the user's personal folder. Type the username to confirm. The audit log keeps a `user_deleted` entry with these counts.
- An erased account that is linked to SMS comes back as a **new, empty** account the next time the person signs in through SMS. Use Disable for staff who leave.
- Delete is refused for your own account, for the last active super admin, while one of the user's documents is still generating, and while a Toolbox PDF save to the server for that user is still running (try again when it finishes).

### SMS sign-in (when enabled)
Staff can sign in from the school SMS (System Settings → **SMS sign-in**: `SMS_SSO_ENABLED`, `SMS_LOGIN_BUTTON_ENABLED` shows **Sign in with SMS** on the login page, `SMS_JIT_ENABLED`, feed keys). Deployment, key pinning and the workshop test window are in [SMS_SSO_DEPLOYMENT.md](SMS_SSO_DEPLOYMENT.md).

- A teacher's level on a subject is the **highest** of the personal grant, every user group they belong to, and their SMS level (SMS role → default level; SMS subjects mapped to OQB subjects). SMS levels are never written into the personal dropdowns or into a group, and they disappear when SMS sign-in is switched off. A group never lowers the SMS level.
- An SMS-linked user cannot be made super admin, and a super admin can never be linked or sign in through SMS — keep a password-only break-glass super admin.
- Sessions: SMS sign-ins end after 12 hours, or 2 hours without activity, and are never remembered. Password sign-ins follow the same limits (System Settings → **Sign-in and sessions** → `PASSWORD_SESSION_LIMITS`) unless the user ticked **Remember me** (only offered to accounts not linked to SMS; at most `PASSWORD_REMEMBER_DAYS`). Linking an account cancels its remember-me at the next click. Logging out is a button (POST); it signs out of OQB only.
- **Admin → SMS sign-in** (super admins; the Admin menu shows a red badge while alerts are open) has six tabs: **Overview** (switches, primary issuer and key, counts, warnings — e.g. no password super admin, a test issuer still enabled), **Subject mapping** (map each SMS subject to one or more OQB subjects; unmapped ones are highlighted and grant nothing beyond the default level), **Linking** (the SMS staff list with suggested OQB accounts, a form to link by typing the issuer and SMS `sub`, and every linked account with Unlink), **Snapshots** (approve or discard a held push), **Trust list** (pin / unpin keys after checking the fingerprint, settings, open / close a workshop test window), **Audit and alerts** (every sign-in, link, push and trust change; acknowledge alerts).
- On this page each row shows an **SMS-linked** badge (a warning icon if the last SMS list did not include them), **Active** / **Disabled** / **Disabled by SMS**, **Super Admin** and **Local only**. SMS levels are in the permissions panel, not on the row. The **Disable account** / **Enable account** button sits beside the actions menu (an account you disable stays disabled whatever SMS says; enabling also undoes an SMS deactivation). The menu: **Edit**, **Reset password** (local accounts that have a password), **Permissions…**, **End all sessions**, **Make local-only** / **Allow SMS linking**, **Unlink from SMS** (one item per link), **Delete**.
- Linking: teachers link themselves on first SMS sign-in (with their OQB password), or a super admin links them on **Admin → SMS sign-in → Linking**. With `SMS_JIT_ENABLED` an unlinked teacher from the live SMS gets a new password-less account; its username is the e-mail name, with `-2`, `-3` … on a clash.
- **Directory feed** (`SMS_FEED_ENABLED`): every 10 minutes SMS sends the full staff list. OQB updates names and SMS levels of linked teachers, disables a linked account when SMS marks the person inactive (they are signed out at their next click) and re-enables it when SMS lists them again — but never re-enables an account you disabled yourself. A linked teacher missing from the list is left alone and flagged. If one push would disable more than 5 accounts or 10 % of linked accounts (whichever is larger), nobody is disabled: the push is **held** and super admins get an alert to approve or discard it on **Admin → SMS sign-in → Snapshots**.
- **Workshop test accounts** (contract section 2a): create one dedicated, non-privileged account per SMS test account here (**Add User**, any strong password, no subject permissions; the planned names are `sso_test_viewer`, `sso_test_maths`, `sso_test_admin`), then link it by typing the workshop issuer and the test account's `sub` (**SMS sign-in → Linking → Link by SMS account ID**). Never link a test account to a real teacher's account. **Close test window** on the Trust list unlinks and disables these accounts in the same step (or use **Unlink and disable all**).

---

## 6. Topic & Chapter Management

### Topics (`/admin/topics`)
Topics represent the **curriculum taxonomy**:
- **Topic** → broad category (e.g. "Number and Algebra")
- **Subtopic** → specific unit (e.g. "Polynomials")

The page shows **one subject at a time**. Use the subject dropdown (top right) to switch. The last subject you opened is remembered, including when you jump to Chapters.

- **Add**: *Add Topic* at the top, *+ Subtopic* on a topic row.
- **Rename**: double-click a name (or click the pencil), type, then press Enter or click away. Esc cancels.
- **Chinese name**: the grey text after the name (`+ 中文名稱` when there is none). Double-click it or press the **中** button, type the Chinese name, then Enter. Saving it blank removes the Chinese name. The Add dialogs also have an optional **Chinese name** field. See *Chinese names* below.
- **Reorder**: drag the grip handle on the left of a row, or use the up/down arrows. Subtopics move within their own topic. The order is saved immediately and is the order used by the dashboard sort, generated section headings and topic numbering.
- **Hide / unhide**: the eye button. A hidden topic or subtopic stays on this page (dimmed, with a *Hidden* badge) and in every tag editor, but is left out of the dashboard filter (unless the filter's eye switch is on), out of generated topic numbering, and out of the Auto Tag hints. Hiding a topic also hides its subtopics in those places without changing their own setting, so unhiding the topic brings back exactly what was there before. Useful for textbook-chapter subtopics or retired topics that old questions still use.
- **Delete**: the bin button. Deleting a topic removes its subtopics and un-tags linked questions.
- **Numbering & MC/CQ preview** (switch in the card header, on by default): shows the number each topic / subtopic would get when a paper is generated with *Number topics / subtopics* (`01`, `1.1`, …, hidden ones skipped), plus MC / CQ chips and a question count for the questions tagged with it as **major** topic / subtopic. That is the suffix a generated section heading would carry. The numbers update as you drag or hide rows.
- **Show numbers before topic names** (two switches above *Add Topic*): **Topics** (on for every subject) shows `01 Basic Algebra`; **Subtopics** (off) shows `1.1 Law of Indices`. It applies wherever teachers see topic names: the dashboard filter, question tags, the tag editor, Batch Edit and Reorder blocks. The number is ordinary text in front of the name, not a chip. Turning these off does not change generated papers — those still follow the Generate page option. The choice is saved as soon as you flip the switch.
- **Default preview format** (drag list below the switches, like Version Priority; the top wins): which kind of file the dashboard and Present show for this subject when a question has more than one, e.g. *Markdown → Image → Word* for a subject that is moving to Markdown. Teachers can still choose their own order in the dashboard **View → Preview format** menu; theirs wins for them. Generated papers are not affected. Saved as soon as you drop an item or use an arrow.

Every change saves a restore point first (see Restore Points below).

### Chapters (`/admin/chapters`)
Chapters represent **textbook organisation** (separate from the topic/subtopic system):
- **Chapter** → textbook chapter
- **Subchapter** → section within a chapter

Same one-subject view, drag / arrows, double-click rename, Chinese name and hide / unhide as topics. Chapters are never numbered, so there is no preview switch.

Questions can be linked to both a topic AND a chapter — they serve different filtering purposes.

**Undo**: every add, rename, delete, hide/unhide and reorder on these pages first saves a **restore point** for the subject. If an edit goes wrong, click **Restore Points** in the page header (or `Admin → Restore Points`) and restore the point taken before it. See [Restore Points](#restore-points-admin--restore-points-per-subject).

**Subjects** (`/admin/subjects`, Super Admin): add/rename subjects and give each an optional **Chinese name**. Tick **Split questions into parts by default (PDF import)** so the PDF import wizard starts with that checkbox on for papers of this subject.

### Chinese names

Every subject, topic, subtopic, chapter and subchapter has an **English name** (required) and an optional **Chinese name**. Type each into its own field. Do not put both into the English name (`化學反應 Chemical Reactions`): teachers choose under the globe menu whether they see English, 中文 or both, and OQB joins the two names itself.

- The English name is what OQB uses to sort and to match names in CSV imports and Auto Tag. A topic without a Chinese name is shown in English everywhere, including Chinese mode.
- Generated papers print names in the language chosen under Generate → **Heading language** (by default it follows the first version: EN → English, CH → 中文, BI → both).
- Auto Tag sees both names and still answers with the English one. Imports and Auto Tag accept either name.
- Changing a Chinese name saves a restore point like any other topic edit.

**Cleaning up a subject whose names hold both languages (e.g. CHEM):**

1. Open Admin → Topics, pick the subject, and for each topic / subtopic double-click the name and leave only the English, then double-click the grey `+ 中文名稱` text and type the Chinese. Repeat on Admin → Chapters. (Or export the Topics CSV, put the Chinese into `topic_name_zh` / `subtopic_name_zh`, and fix the English in the UI — a CSV import never renames an English name.)
2. Open **Admin → AI Tagging Tuning** for the subject and click the bin button on the **Teacher corrections report** card: the recorded corrections quote the combined names, which no longer exist.
3. Run **Suggest tags** (Edit → Tags) on a few questions of the subject to check that Auto Tag still picks the right topics.

Every rename saves a restore point, so a mistake can be undone from Restore Points.

---

## 7. Question Management & Tagging

### Question List (`/admin/questions`)

**Pick a subject first.** The page works on one subject at a time: choose it in the **Subject** box at the top (there is deliberately no "All subjects"). Search, filters, "select all" and every bulk action only ever touch that subject, and the server refuses a bulk action that would reach into another one. The page remembers the last subject and, separately for each subject, the filters you used. If you switch subject while rows are selected, it asks before clearing the selection.

**One row per question.** Each whole question is one row; its parts (`(a)`, `(b)`, `(c)(i)`, shared text such as "before (c)", the questions under a range like `Q23-24`) sit underneath and open with the arrow on the left. **Expand all / Collapse all** are under the table. When a filter matches only a part, its question opens by itself so you can see the part; rows that did not match are shown faded for context.

**Filters:** QID search (use `*` as a wildcard), Source, Years (tick several), Paper, Type, **Structure** (questions with parts, standalone questions, printable parts only, top-level rows only), Verified, **Proofread status** with a **Scope** menu (which versions / asset types / formats count; default EN/CH/BI, all types and formats), and **Has archive**. Active filters appear as chips under the bar; click × on a chip to remove it, or **Reset** to clear them all. **Dashboard selection** lists only the questions you selected on the dashboard (inside this subject).

A small archive icon next to the asset count marks a root that keeps a **whole-question archive** (the unsplit original stored when a question is imported or split into parts); click it for a quick full-size preview. Upload, reorder or delete the archive from Edit → Assets on that root.

Each row's **⋮** menu has: Open in dashboard, Import files, Split into parts (questions without parts), Combine parts (questions with parts), Delete. These act on that one row only.

**Coming from elsewhere.** The dashboard **Manage** button, Database Health anomaly links and AI Tagging Tuning links open this page with a list of questions. If they are all in one subject, the page switches to it and shows only those questions (yellow chip; × to go back to the full list). If they span several subjects, a yellow bar asks which subject to open.

### Tagging a Question
Click the edit (pencil) icon → a modal opens with three tabs:

**Details tab**: level, question type, section, description, correct percentage, **marks**, answer text, comment, plus **Hierarchy** (breadcrumb, child parts, create child, set parent, **Split into parts**, **Combine parts**)

**Tags tab**: major topic, major subtopic, minor topics (M2M), subtopics (M2M), chapter, subchapter. On a stem these fields are disabled — tags live on the parts; the stem shows the union of descendant tags.

**Assets tab**: view, upload, delete, and reorder asset files

Rules:
- Major subtopic must belong to major topic if both are set
- Minor topics allow cross-topic tagging (question appears in multiple topic filters)

**Batch Edit** (dashboard, yellow **Batch Edit** button once questions are selected): tick the fields to overwrite — level, question type, section, correct percentage, marks, the topics bundle, or the chapter bundle. Marks are written to parts and single questions only; a split question's stem in the selection is skipped. **Preview changes** lists every selected question that would actually change, with the current value struck out and the new value after the arrow. The review is split into pages of 10; use the page controls above or below the list. The eye icon on a row opens that question's preview without leaving the review. Minor topics and subtopics also show which names are added and removed. Questions that already have those values are counted, not listed as changes. Nothing is written until **Apply changes**, which saves every changed question on every page. Applying saves a restore point for each subject in the selection.

**Suggest tags (AI).** With AI Tools enabled, the Tags tab has a **Suggest tags** button: pick the versions to send and the fields to fill, and the model's suggestions populate the form for review (nothing is saved until you click **Save Tags**). The status line lists any names the model used that do not exist in your taxonomy and, when the model supplies them, its one-line reason per field. When you then click **Save Tags**, the app records what the model suggested against what you actually saved — this feeds the subject's **AI Tagging Tuning** page (below) and does not change the question.

**Marks.** Each part, and each question that is not split, can store the marks printed on the paper (Details tab → **Marks**, a whole number; blank means "not recorded"). On a split question the box is greyed out and shows the total of its parts, because the total is always worked out from the parts, never typed. For ICT-style questions, enter `(a) 2`, `(b) 3` and so on; the question then shows as 5 marks. Other ways to fill marks:

- **Bulk Edit** → **Marks** (one value for every selected part).
- The Question Tags CSV (`marks` column, see *Export & Import*).
- **Suggest tags** / **Auto Tag** with the **Marks** field ticked: the model reads the number printed for that question or part, and leaves it empty when none is printed. Auto Tag fills empty marks only, unless you tick overwrite. If a super admin has customised the Auto Tag output format, add `"marks": <integer>|null` to it or the model will not be asked for marks.
- PDF Batch Import (see *Toolbox*).

Marks appear on dashboard cards (`3m`, or `12 marks` on a split question's header), can be sorted on (Filter and Generate), and drive **By marks** spacing.

**Marks spacing rules** (per subject). On the Generate page, any Before / After spacing option can be set to **By marks (subject rules)**. The rules are edited from the Generate page: **Edit marks rules** under the spacing cards. Any teacher can change them for one paper (**Use for this paper**, never saved); subject admins also get **Save as subject default** and **Clear saved rules**. For each side you add bands, "up to N marks → skip L lines / add P page breaks", in any order (they are sorted by the number). Leave **Up to** blank for one final "anything more" band. Below the bands, an optional **per-mark fallback** gives `base + lines per mark × marks` lines (with a cap) when no band matches. *Before a question* is judged on the whole question's total and applies once before its first part. For *After*, choose **each part** (judged on that part's own marks; ICT, CHEM, ECON style) or **the whole question** (judged on the total, applied once after the last part, with no gap between parts; MATC style). Questions with no marks, or no rule that matches, fall back to the lines number on the Generate card. **Clear saved rules** removes the subject's rules.

Rules apply to every question of the subject, MC included, so use **By marks** on the CQ card and keep the MC card on a fixed number of lines. Starting rules set up for DSE-style papers (adjust after printing a sample):

| Subject | Before a question (whole-question total) | After | Skipped lines are |
|---|---|---|---|
| MATC | up to 7: 1 line; more: new page | once after the **whole question**, on its total: up to 3: 12 lines; up to 5: 16; up to 7: 22; up to 9: 1 page break; more: 2 page breaks | Blank space (working) |
| ICT | up to 15: 2 lines; more: new page | after **each part**: 2 lines per mark, at most 16 | Answer lines |
| CHEM | up to 12: 2 lines; more: new page | after **each part**: 1 + 2 lines per mark, at most 20 | Answer lines |
| ECON | up to 8: 2 lines; more: new page | after **each part**: 1 + 2 lines per mark, at most 20 | Answer lines |

MATC is set to *After the whole question*: parts of a split question run on, and the space follows the last part, sized on the total (Section A 3–7 marks, Section B 10+ marks: rest of the page plus one blank page). The per-mark rules for ICT, CHEM and ECON follow the answer-book habit of about two writing lines per mark.

### AI Tagging Tuning (`Admin → AI Tagging Tuning`, per subject)

Subject admins can shape how Auto Tag classifies their own subject, without editing the global AI Prompts (super-admin only). The page has a subject switcher and five parts:

- **Subject-specific instructions** — free text the model receives on every Auto Tag call for this subject. **Append** adds it to the built-in rules (e.g. *"Level 3 means the question needs two chapters combined"*, *"Section is always A or B in Paper 1"*). **Replace** makes your text the whole system prompt body — use **Built-in rules** to copy the default as a starting point. The JSON output contract is always re-attached by the server, so you cannot break the parser from here. **Feed teacher-correction patterns** (0 = off) also injects the N most frequent disagreements from the report below (*"the model suggested X but the teachers chose Y (3 times)"*).
- **Taxonomy hints** — a one-line description per topic / subtopic / chapter / subchapter that the model sees next to the name (*"word problems on speed; NOT graphs of motion — that is Kinematics"*). Saved on blur / Enter. Hidden nodes are never sent to the model.
- **Run settings** — endpoint, versions and fields shared by Preview and Evaluate.
- **Preview the exact prompt** — type a QID and see the system prompt and user turn exactly as they would be sent (images are counted, not shown). No model call is made.
- **Evaluate against existing tags** — runs Auto Tag on a random sample (or specific question ids) of questions you have **already tagged** and reports how often the model agrees, overall and per field, with a disagreement table (model said / tagged as / model's reason). **Nothing is written.** Change a hint, run again, compare. Use specific ids for a repeatable benchmark.
- **Teacher corrections report** — agreement rate, per-field stats, the most frequent *model → teachers* confusions, and recent rows, collected automatically from **Suggest tags → Save Tags** in the edit modal. The trash button clears the log (also resets the patterns fed to the model).

### Restore Points (`Admin → Restore Points`, per subject)

A per-subject undo for tagging mistakes. Just **before** any of these saves, the app stores the subject's current state as a restore point:

- adding, renaming, deleting, hiding or reordering a topic, subtopic, chapter or subchapter, or editing a tagging hint;
- **Save Tags** in the edit modal (only when the question's tags actually change);
- **Bulk Edit** on the dashboard (one point per subject);
- importing the Question Tags, Topics or Chapters CSV;
- starting an **Auto Tag** run;
- a PDF Batch Import that writes marks (one point, taken just before the import saves them);
- applying a **Review** item that changes tags (one point for **Apply all…**);
- a tag, topic or chapter change made by the **AI agent** (shown as *AI agent edit*, with the agent's reason as the note).

Marks count as part of the saved state, so restoring a point also restores the marks.

The page shows one subject at a time (same subject picker as Topics / Chapters) and lists the points newest first, whether or not they are pinned: when it was saved, which kind of save it was taken before, who made it, and an optional note. The newest 100 points per subject are kept, plus the first point of each day for the last 30 days. A pinned point is kept as well, and does not count toward the 100.

- **Take snapshot** — save a point now, with an optional note (e.g. *"before reorganising topic 7"*). Do this before any large manual clean-up, then pin it if you want that state kept.
- **Pin / Unpin** — pin keeps that point until you unpin it (or the subject is deleted). Unpinning a point that is already outside the newest 100 and the daily anchors removes it straight away.
- **Preview / restore** — shows what restoring that point would change *right now*: topics / chapters that come back, get renamed back or are removed, how many questions get re-tagged, per-field counts, and a sample of questions with *now → after restore* values. Nothing is written by the preview.
- **Restore this point** — puts back, for this subject only: the topic, subtopic, chapter and subchapter lists (names, order, hidden flag, tagging hints) and every question's major / minor topics, subtopics, chapter, subchapter, level, type, section and correct %. The current state is saved as a new **Before restore** point first, so you can undo the restore the same way.

What a restore does **not** do: it does not touch answers, comments, question descriptions, verified / checked flags, or files; it does not bring back questions that were deleted since the point; questions added since keep their tags; topics or chapters added since are kept if questions still use them. Other subjects are never changed. Ask other teachers not to edit the subject while you restore.

Split into parts, Combine parts, set parent and PDF import do not create restore points.

### Review (`Admin → Review`, per subject)

A place to check proposed tag and field changes one question at a time, instead of trusting a list blindly. Proposals come in **batches**: from the AI agent, or pasted as JSON on **Import JSON** (preview first; rows with errors are dropped, warnings are shown). The yellow number next to **Review** in the Admin menu counts items waiting in your subjects.

Open a batch to work through it. Each item shows the question (Question / Answer / Solution and version switch) next to a table of fields: **Now** and **Proposed**, the agent's reason and its confidence.

- **Apply** (key A) writes the ticked fields. Untick a field to leave it, or click the pencil to change the proposed value first. A restore point is saved before any tag change.
- **Reject** (R) with a note for the agent: why it was wrong. **Skip** (S) leaves the item for later. **Edit** (E) opens the usual Edit window for anything else. ← and → move between items.
- If the question changed after the proposal was made, the item says so and shows what the proposal saw. Check the current values; applying asks you to confirm.
- **Apply all…** applies every pending item (optionally only those at or above a confidence level) under one restore point. Items whose question changed stay pending for you.
- **Batch → Mark done / Archive / Reopen** tidies the list.

Applied and rejected tag decisions are added to the **Teacher corrections report** in AI Tagging Tuning, so Auto Tag learns from them. A batch can be linked to a request; the link appears on both pages.

### Requests (admin side)

Teachers report problems from the dashboard (**Report**), the Enlarge view, the Edit window or Question Management (**Report issue**); see the User Manual, section 12. The **Requests** menu in the top bar lists them with a red unread count. Admins see the **My subjects** tab (requests about their subjects); super admins also see **All requests**, including general ones without a subject.

As an admin of a request's subject you can reply, attach files, change its status, and open or edit the linked questions from the right-hand panel. An open request page updates by itself every few seconds (new messages, the agent's replies and attachments, status changes, approval cards); the list page and the red count update when you open a page. Pictures open in a preview window instead of a new tab. Replying to a **Resolved** or **Needs more info** request reopens it and hands it back to the agent (your own reply too); to add a last remark without waking the agent, set the request to **Closed** first. The **Waiting for the agent** filter shows what the AI agent will pick up on its next run: open requests where a person spoke last, and approved plans.

**Approving the agent's plans.** Before a change that needs consent, the agent posts a plan and the request shows **Awaiting approval** with **Approve** / **Reject** buttons. Only an admin of *every* subject of the request (a super admin for a general request) can decide. Rejecting needs a note so the agent can revise the plan. The agent carries out an approved plan on its next run and posts what it did; if it replaces a file, the old file is attached to the thread first.

Requests are never deleted. Deleting a subject turns its requests into general ones (reporter and super admins only); deleting a user keeps their requests for the admins.

### Batch Operations

**Selecting.** Ticking a question selects it **with all its parts**; ticking a part selects just that part (and its own sub-parts). A box with a dash means only some of its parts are selected; click it again to select them all. The header box selects every question on the page. When the whole page is selected and there are more pages, a blue bar offers **Select all N matching rows in <subject>** — that picks exactly the rows the filters matched (with *Printable parts only* that means just the parts you print). Your selection stays while you page or change filters inside the subject.

**The action bar.** While something is selected, a bar sticks to the bottom of the screen with the count ("12 selected in ICT · 3 questions · 9 parts"), **Review** (list only the selected rows), **Clear**, and the menus **Status**, **Assets**, **AI**, **Structure** and **Delete questions**.

**Every action opens the same side panel**, in three steps:
1. **Configure** — the options for that action.
2. **Review & confirm** — what will happen, how many rows, the first 50 QIDs, and a check on the server: the page re-checks that every row is still in this subject, and for deletes it does a dry run that lists exactly what will go. For **Delete questions**, **Delete assets**, **Combine parts**, **Copy / move** with *Move* or *Overwrite*, and **Auto-tag** with *Overwrite*, you must type the subject code (e.g. `ICT`) to unlock the button. Any other change to more than 100 rows needs a tick.
3. **Run** — a progress bar and live log. **Stop** stops AI work after the current question; other actions stop sending new work (the server may finish the item it is on). At the end you see the counts, **Select the N failed row(s) only** (to retry just those) and **Copy log**.

The panel cannot be closed while an action is running.

- **Batch Update** — on the dashboard (**Batch Edit**), not here: choose which fields to update (level, type, section, topics, correct %) and set their values. Only ticked fields are changed.
- **Delete questions** — permanently removes questions and their assets from the database (and from disk if you tick it). If a selected question has parts you did not select, tick **Also delete child parts that are not selected** or select them too; otherwise the review step stops you. **Also delete parent rows left with no parts** (on by default) removes the question / stem / shared-intro rows whose parts are all being deleted, so "select all on the dashboard → Manage → delete" leaves nothing behind; the review step lists those rows. This includes a question that keeps a **whole-question archive** (the original unsplit image): once all its parts are deleted, the question and its whole-question image are deleted too, and the review step names them in red. Untick the option if you want to keep them.
- **Delete assets** (Assets menu) — removes only the files that match the formats × versions × types you tick (all start unticked); the questions stay. The review step shows how many assets that is before anything is removed.
- **Set verified / Set proofread state** (Status menu) — mark the selection verified or not; set a manual proofread state on chosen version × type slots (*Overwrite* to replace existing states).
- **Generate IMG from DOC/MD** (Assets menu) — bulk-renders the DOC/MD source assets of the selected questions into PNG IMG assets via Microsoft Word. Options: asset types (QUE/ANS/SOL), versions (EN/CH/BI/ENO/CHO), source format preference (DOC > MD), one tall PNG per slot **or** one PNG per source page, overwrite existing IMG, render width (px), transparent background. Streams progress live.

  **Use cases:**
  - Convert a question library authored in Word to flat images (e.g. for export to a system that can't read DOCX).
  - Replace stale 3-part IMG scans with a single high-fidelity image rendered from the updated DOCX source.
  - Bake the current rendering of an MD question (with pandoc-converted equations) into a plain PNG snapshot.

  **Notes:** Requires Microsoft Word on the server (same path as DOC thumbnails / PDF output). Word is run once per question with the global lock serialising other Word jobs — a 100-question batch takes 2–5 minutes. The output PNG preserves MathType OLE objects, embedded images, and native tables because the path is Word → PDF → PyMuPDF rasterisation. Resolution defaults to the **System Settings → Batch IMG Generation → Default render width** value (default 1500 px).

- **Copy / move assets** (Assets menu) — copies or moves matching assets between slots inside each selected question. Add one or more steps, then choose Copy or Move, source versions, source asset types, source formats, target versions, target asset types, target formats, and whether to overwrite target assets. Steps run in order and stream a live log. A step with *Move* or *Overwrite* needs the subject code typed in the review step. IMG parts keep their part numbers/order; MD and DOC/DOCX remain single-slot. If exactly one source version or asset type is selected, it can map to any target version/type (for example `QUE→SOL`); if multiple source versions/types are selected, the corresponding target axis is greyed out and mirrors the source selections. Formats are always same-format only.

- **Set MCQ ANS images** (Assets menu) — for MC questions whose Answer is a single A–D, copies the matching answer image into the ANS slot.
- **Import files for selection** (Assets menu) — opens Smart Import limited to the selected QIDs. The **Import files** button in the page header opens it for anything.
- **AI menu** — runs a configured LLM (local or cloud) over the selected questions; each item opens the side panel with an endpoint picker. Main operations (Auto-tag is described under *AI Tagging Tuning*):
  - **Check images (proofread):** pick the *typed* version to check (e.g. EN) and the *official* reference version (e.g. ENO), plus the asset types (QUE/ANS/SOL). For each slot the typed and official images are sent to a vision LLM, which reports discrepancies (typos, wrong numbers, altered math, swapped options). The result is recorded on each asset and shown in the edit-question modal as both a compact header badge and a prominent **status bar** above the slot's images: green **OK**, red **issues** (with the full issue list), amber **check error**, or grey **Not proofread**. Tick *Re-check* to redo slots already checked. The status bar is **editable** — use the inline buttons to **mark correct**, **mark issue…** (prompts for a note + severity), or **clear** (set back to unchecked) without re-running the model.
  - **Generate Markdown:** pick the *source* image version (typed or official) and the *target* version, plus asset types. The LLM transcribes the image(s) into a Markdown asset (math as LaTeX). *Embed figures* controls diagram handling: with it on, a **text-only** question produces clean Markdown with **no image**, while a question that **has a diagram/graph/geometry** gets a base64 image placed where the figure belongs — **cropped to just that figure** when the model can locate it, otherwise the whole source image. *Overwrite* replaces an existing target MD.
  - **Generate ANS/SOL (solve):** pick target versions (EN/CH/BI/ENO/CHO) and targets (**ANS Markdown**, **SOL Markdown**, and/or **ANS Text**). The LLM reads the QUE, works out the answer, and writes the requested output. This is different from Generate Markdown, which only transcribes source images. Optional **Also send ENO/CHO SOL** supplies official solutions as context when they exist. *Overwrite* replaces existing target MD / Answer Text.
  - **Check ANS/SOL (solve):** pick versions, targets, and formats (IMG/MD/DOCX). The LLM independently solves the QUE, then checks the existing ANS/SOL target. ANS/SOL asset issues are stored in the same proofread status fields and appear in the edit modal; **ANS Text** checks are reported in the run log only and do not persist check state.

  The Run step streams per-slot results with a progress bar, and **Stop** is a genuine server-side cancel (it stops after the current item, so no more LLM calls fire). Subject-admins can run this on their own subjects. The AI menu only appears when AI Tools are enabled (System Settings → AI Tools). **Endpoints must be configured first** — see [§12 System Settings → LLM Endpoints](#12-system-settings-super-admin). A vision-capable model is required for these operations.

  **Per-question shortcuts:** inside the edit-question modal — on **both** the Question Management page and the dashboard — each version/asset-type slot's **Markdown** area has a **Generate with AI** button (and a robot *regenerate* button when a Markdown asset already exists) whenever **any** version has source images for that type (e.g. you can build EN Markdown from ENO scans). ANS/SOL sections also have **Solve Gen** and **solve-check** controls that work from the QUE, and the **Answer Text** field has **Generate** / **Check** buttons. These per-slot controls appear for any admin when AI Tools are enabled.

### Creating a Question Manually
Click **Add question** (enabled once a subject is picked) → 3-step wizard:
1. Question details (subject — preset to the subject you are working in, with a warning if you change it — source, year, paper, **question number**). The number field accepts a plain integer (`5`), a part (`3a`, `3ci`), or a range stem (`23-24`). A part also creates the parent stem if it does not exist yet.
2. Upload asset files
3. Set tags

### Renaming a Question (QID Change)
Edit → Details tab → change QID field. This rewrites that question's QID and, if it has child parts, rewrites those QIDs too. Associated files on disk are renamed to match when you confirm the file move. You cannot change a stem into a part (e.g. `Q3` → `Q3a`) while children still hang off it.

### Split into parts
From Edit → Details, **Split into parts** opens a crop page for an **IMG** question that is not already a stem (Markdown/Word QUE is refused). Draw a **stem** box for the shared background and one box per part (`a`, `b`, `ci`, …; `~c` for text printed between parts, see [Shared text between parts](#shared-text-between-parts)), or click **Auto-detect parts** to let the vision model propose boxes, then adjust. The editor is the same overlay used in PDF Batch Import: drag to move (or click a box and use the arrow keys; **Shift** for bigger steps), eight resize handles, a live magnifier while dragging (hold **H** to hide it), crop thumbnails and a full-size preview, an **Add box** button (draw mode), and **Delete** to remove the highlighted box. If this question has several images (for example after Combine stacked the old parts), they are joined into one picture first, then Auto-detect runs the same **Detect parts** step as PDF import. A question that is already one image is detected as-is. Only tick **Image is a full exam page** when the picture still contains other questions or a large margin. Grey = stem, amber = part. The same boxes are applied to every version that has an image. Optionally copy this question's tags onto every part (the stem is then cleared). On a root question, Split also keeps a **whole-question archive** (the unsplit image) if one is not already stored, so Combine can restore it later.

Question Management: use the row's **⋮ → Split into parts**, or select **exactly one** standalone question and use **Structure → Split into parts**.

### Combine parts
From Edit → Details, **Combine parts** (shown on stems that are not range stems like `Q23-24`) folds the lettered parts back into this question and **deletes the part rows**. Confirm lists the parts that will go and warns if Markdown/Word files on those parts will be lost.

- If this is the **root** and a whole-question archive exists, Combine **restores that archive as QUE** (the original unsplit image) and keeps solutions from the parts as extra pages on the root.
- If there is **no archive**, Combine stacks every part's images onto this question (several pages by default). Tick **stitch** only if you want one tall image. On a root you can also tick **save as the whole-question archive** so a later Combine can restore it.
- On a **nested stem** (for example `Q1c` with `(i)`/`(ii)`), only that subtree is combined. The rest of the question is unchanged. The archive on the root is not used.

Question Management: use the row's **⋮ → Combine parts**, or select stems and use **Structure → Combine parts** (overlapping selections collapse to the outermost; you type the subject code to confirm). Leaves and range stems in the selection are skipped and listed as failures in the log.

To **split again** after Combine: open the restored question and use Split into parts as usual.

### Depends on earlier parts
In Edit → Details → Hierarchy, a lettered part has a **Depends on earlier parts** switch. Turn it on when the part's wording relies on earlier parts ("using your answer in (a)", "hence"). When a teacher views or generates that part on its own, the earlier parts of the same question are printed as background too (in addition to the shared stem). The dashboard card shows an **uses earlier parts** badge. The PDF import agent sets this automatically when it can tell from the wording.

### Shared text between parts
Some papers print a new passage, table or diagram **between** two parts, and only the later parts use it (for example ICT 2025 P1B Q7: a web form for (a) and (b), then a database table before (c) that (c) and (d) both use). That text is stored as its own row, a **shared block**, with QID `…_Q7~c` ("before (c)"). The parts after it keep their QIDs (`Q7c`, `Q7d`); the block sits between (b) and (c) on the dashboard, in Present and in papers, and selecting (d) alone prints the stem, the table, then (d). A block is never tagged, never selected on its own, and cannot be combined; it has no "depends on earlier parts" switch.

- **PDF import** creates blocks for you: a stem box detected, or added with **Add box → stem**, **below** a part becomes the block before the next part. In **Split into parts**, Auto-detect does the same; a box you draw yourself needs the label `~c` (only one box may be `stem`). You can also type the label in PDF import: `7~c` (`7d~iii` for text inside (d) before (d)(iii); `d~iii` in the Split tool). `~a` / `~i` are not allowed — text before the first part is the stem (or that part's own intro).
- **Create child** in Edit → Details accepts `~c`; existing parts from (c) on move under it.
- **Text used by some parts only.** By default a block is used by every later part, up to the next block. When only (b) uses the table printed before (b) (ICT 2017 P2D Q4), open the block (`…_Q4~b`) → Details → Hierarchy → **Ends after part** → choose `(b)` → **Apply**. The preview lists the parts that will stop showing the table; after you confirm, (c), (d), (e) print without it. The block then reads "before (b), (b) only" (or "up to (c)"). Choose "Up to the next shared block / end of question" to undo. A block's parts must be next to each other: it cannot skip (c) and come back for (d). Setting a part's parent by hand against a block's end is refused with a message pointing to this control. In PDF import, a shared row has the same **Ends** dropdown.
- **Deleting** a block on its own just removes the text: its parts move back up under the question. Tick "delete children" to delete the parts too.
- **Fixing older imports.** Questions imported before this feature have that text as **page 2 of the question's own QUE**, so it prints at the top, above (a). To fix one: Edit → **Assets** → on the QUE page that holds the text, click the **layers** button → enter the part it is printed before (e.g. `c`) → enter the last part that uses it (leave blank if every later part does) → check the preview (the parts that will move, the versions affected) → confirm. Every image version that has that page is moved together; a version with only one page, and any Markdown/Word QUE, is left alone (you get a warning).

### Asset Management
Edit → Assets tab:
- **Upload**: select file, choose type (QUE/ANS/SOL), version (EN/CH/BI/ENO/CHO), and part number. The Assets tab has one tab per version. Supported formats: images (`.png`/`.jpg`/`.gif`/`.bmp`), Word (`.doc`/`.docx`), and **Markdown** (`.md`/`.markdown`). On a **root** question there is also a **Whole question archive** strip (images only): the unsplit original, not used in papers until you Combine. Upload one if the question was split before archives existed. This strip is the only place to manage the archive; teachers can view it from the dashboard group header (**Whole** button), in Present (**Whole** chip) and from the archive icon in Question Management.
- **Delete**: removes from DB and disk
- **Reorder**: drag to change part_number order (for multi-image questions)

### Markdown assets
Markdown assets are **self-contained**: LaTeX math goes inside `$...$` (inline) or `$$...$$` (display), and images are embedded as `data:image/...;base64,...` URIs (not separate files). Each (QUE/ANS/SOL × version) slot can hold **at most one** `.md` asset (single-part only).

The Edit Question modal exposes two editors per slot:
- **Inline modal** — click **Edit** on an MD asset card (pencil icon), or **New Markdown (inline)** in an empty slot. EasyMDE toolbar, live KaTeX preview, paste-image-as-base64, optimistic concurrency (Ctrl/Cmd+S to save).
- **Fullscreen page** — click **Open fullscreen** on a card, or **New Markdown (fullscreen)** in an empty slot. Same editor, full viewport, beforeunload guard.

### Pandoc requirement (for generation)
Document generation converts Markdown assets to Word via **pandoc** + docxcompose, so pandoc must be installed on the server. Install once:
- **Windows**: [pandoc releases](https://github.com/jgm/pandoc/releases); if pandoc is not on `PATH`, set `PANDOC_PATH=C:\Program Files\Pandoc\pandoc.exe` in `.env`.
- **Linux**: `apt install pandoc` (or distro equivalent).
- **macOS**: `brew install pandoc`.
Verify with `pandoc --version`. Without pandoc, MD assets fall back to an italic placeholder in generated `.docx` (with a clear error message in the log).

### Microsoft Word requirement (for DOC source files + PDF output + DOC thumbnails)

DOCX source assets are merged into the generated document via Microsoft Word COM (`pywin32`), and PDF output uses Word's `ExportAsFixedFormat`. This gives full fidelity for MathType OLE objects, embedded images, drawings, custom fonts, and native tables — features that XML-splicing libraries can't preserve reliably.

**Requirements (Windows only):**
- Microsoft Word installed on the application server (any modern licensed version).
- `pywin32` (installed automatically by `pip install -r requirements.txt` on Windows; the requirement is gated with `sys_platform == "win32"`).
- `PyMuPDF` (used to rasterise PDF pages to PNG for DOC asset thumbnails).
- Optional: `pip install psutil` for precise orphan-WINWORD.EXE cleanup.

**Behaviour without Word:**
- DOC source files render as the legacy italic placeholder (`[Word document: ...]`) in generated `.docx`.
- PDF output is rejected at the API with HTTP 400 ("PDF output requires Microsoft Word + pywin32...").
- DOC thumbnails are silently skipped; the dashboard / viewer show the old download-only stub.

**Configuration keys (in `.env`):**
| Key | Default | Purpose |
|---|---|---|
| `WORD_COM_TIMEOUT` | `300` | Per-job watchdog (seconds) — kill WINWORD if a single call hangs. |
| `WORD_COM_LOCK_TIMEOUT` | `600` | Max wait for the global Word lock when another generation is running. |
| `DOC_THUMBNAIL_PATH` | `<SYSTEM_PATH>/doc_thumbnails` | Where the cached thumbnail PNGs live (every page of the Word file stacked, up to 10; files cached before 3 Dec 2026 show page 1 only until re-rendered). |
| `DOC_THUMBNAIL_WIDTH` | `1000` | Render width in pixels (~A4 at 96 DPI). |

**Concurrency:** only ONE Word session runs at a time per server (a module-level `threading.Lock`). Concurrent generations queue up to `WORD_COM_LOCK_TIMEOUT`; on timeout the job fails with a clear error message in the GeneratedFile row.

**Source DOCX format expectations:** the merger automatically strips section properties (`<w:sectPr>`) from each source DOCX before insertion, so the master document's A4 / narrow-margins / page numbers always win. Authors do not need to remove their own page setup manually.

**Backfilling thumbnails for an existing library:**
- Open **Admin → Database Health** as a super admin and scroll to the **DOC Asset Thumbnails** card.
- **Backfill Missing** walks every DOC asset and renders a PNG when one isn't already on disk. Skips slots that also have an image (those are rendered when a teacher who puts Word first opens them).
- **Force Re-render All** wipes and regenerates every DOC thumbnail. Useful after changing `DOC_THUMBNAIL_WIDTH`, `THUMBNAIL_TRANSPARENT`, `THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP`, `THUMBNAIL_TEXT_AREA_CROP`, or any other rendering tunable.

**Image width.** With **Crop to page text area** on (System Settings → Thumbnails, default), every image rendered from a DOCX keeps the full width between the page margins, so all questions with the same page setup come out the same width and their text is the same size on the cards. Only the height follows the content. A picture or table that runs into the margin makes that one image a little wider; nothing is cut off. Thumbnails made before this setting existed keep their old, uneven widths until you run **Force Re-render All**. For IMGs created with **Generate IMG**, run it again with **Replace existing IMG** ticked.
- **Delete All** drops every cached PNG; the lazy resolver re-creates them on demand.
- Backfill and Force Re-render All keep one Word open and render about one file every 1.5 seconds (roughly 15 minutes for 600 files). Every 20 files Word briefly lets other jobs go first, so a teacher generating a paper during a backfill waits about half a minute at most, not until the backfill ends.
- You can also let the lazy-render kick in automatically: any time a user opens a question card / modal / viewer that resolves to a DOC, a render is scheduled in the background. The thumbnail appears in-place within a few seconds (live JS poller — no manual refresh needed).

**Per-preview "Re-render" button:**
Every rendered DOC thumbnail (dashboard card, preview modal, admin question modal) shows a small refresh icon next to the download link — visible only to admins. Clicking it deletes the cached PNG, schedules a fresh render with the current settings, and swaps in the new image live. Great for spot-checking changes to thumbnail tunables without doing a Force Re-render All on the whole library.

**Troubleshooting:**
- **Stuck job / orphan WINWORD.EXE process**: open Task Manager and end any Word processes; subsequent generations will start a fresh instance. The `word_session` cleanup falls back to `taskkill /f /im WINWORD.EXE` if Word.Quit fails.
- **Thumbnails never appear** for a freshly-uploaded `.docx`: check the Flask log for `DOC thumbnail render failed` or `DOC thumbnail worker crashed`. Usually means Word is missing, hung, or the source file is corrupt. The lazy resolver auto-retries after a 5-second cooldown, so a transient failure recovers automatically.
- **Card shows "preview rendering…" indefinitely**: usually means the global Word lock is held by another long-running generation. The poll budget is 3 minutes; if it expires, hard-refresh the page or click the per-preview Re-render button to retry.
- **Rerender doesn't show the new look**: hard-refresh once (Ctrl+F5 / Cmd+Shift+R) to evict any pre-fix browser cache entries. After that, the `Cache-Control: no-cache` headers force the browser to revalidate every fetch.
- **"PDF requires Microsoft Word + pywin32" error**: install pywin32 (`pip install pywin32`) and ensure Word is licensed and runnable as the same user the Flask process runs as.

---

## 8. File Ingestion (Smart Import)

Navigate to **Admin → Smart Import**. It has two modes:
- **Library scan** — the classic strict scan of `SOURCE_PATH` (described below).
- **Folder import** — match an arbitrary folder of files onto questions, with review (see [Folder import](#folder-import-heuristic)).

### Source Directory Structure
Files must be organised under `SOURCE_PATH` following this structure:
```
SOURCE_PATH/
  MATC/
    PP/
      DSE/2024/P1/   MATC_DSE_2024_P1_Q1_EN_QUE.png
      CE/2005/P1/    MATC_CE_2005_P1_Q1_EN_QUE.png
    QB/
      MATHSMART2024/ MATC_QB_MATHSMART2024_Q1_EN_QUE.png
```

### Filename Convention
```
SUBJ_SOURCE_YEAR_PAPER_QNO_VERSION_TYPE[_PART].EXT
MATC_DSE_2024_P1_Q5_EN_QUE.png
MATC_DSE_2024_P1_Q5_EN_QUE_2.png   ← second image of the same question (not a sub-part)
ECON_DSE_2023_P1_Q3a_ENO_QUE.png   ← sub-question 3a (different QID)
MATC_DSE_2024_P1_Q5_EN_QUE.md      ← Markdown (no _PART; single-part only)
MATC_DSE_2024_P1_Q5_ENO_QUE.png    ← ENO = official public-exam scan
```
`QNO` may be `Q5`, `Q5a`, `Q3ci`, or `Q23-24` (shared preamble covering questions 23–24). `_2.png` is a second image of the same QID, not a lettered part.
`VERSION` ∈ `EN` / `CH` / `BI` / `ENO` (English Official) / `CHO` (Chinese Official).

### Running a Library scan

**From the web UI** (recommended):
1. Go to Admin → Smart Import → **Library scan** mode
2. Optionally select a specific subject to scan only that subfolder
3. Click **Preview** to see what files will be processed
4. Click **Start Ingestion**
5. Watch the live log for progress and errors

**From CLI**:
```bash
python cli.py ingest
python cli.py ingest --source-path "D:\NewFiles"
```

### What a Library scan Does
- Scans `SOURCE_PATH` recursively
- Parses filenames with regex patterns
- Creates `Question` records (if new QID) and `QuestionAsset` records (insert or update path)
- Skips files that don't match any naming pattern
- Reports errors to `ingest_errors.log`

<a name="folder-import-heuristic"></a>
### Folder import (heuristic match + review)

Use this when you have a folder of files that are **not** canonically named/placed — for example, updated/fixed images exported as `2012/P1/Q9.png`, or a fresh dump you have not renamed yet. Supports **IMG, DOC, and MD**.

1. Go to Admin → Smart Import → **Folder import** mode.
2. Pick the source folder:
   - **Server…** — a folder already on the server (any location you can access in the file browser, e.g. under `Shared/<subject>`). The picker starts in the folder you last used in the file browser.
   - **Upload…** — upload an entire folder straight from your computer (the browser sends every file plus its sub-folder paths; they are staged on the server for matching).
3. Set the **profile** — the defaults applied to every file: Subject, Source (DSE/CE/AL/QB), default Version (EN/CH/…) and Type (QUE/ANS/SOL), and optionally the QB Detail. These fill in whatever the folder/filenames don't already encode.
   - Flags: **Overwrite existing slot** (replace files already in the target slot), **Back up replaced files** (copies the files about to be replaced into `System/ImportBackups/<timestamp>/`, preserving their relative path, *before* they are deleted — a simple undo trail), **Create missing questions** (also create the `Question` record when the QID does not exist yet — handy for ingesting a brand-new folder).
   - Optional **Analyze with AI**: asks an LLM to infer the folder's structure (which defaults to use) and re-runs the match. Requires AI Tools to be enabled; the prompts are editable on **Admin → AI Prompts** and the endpoint is set by **`SMART_IMPORT_DEFAULT_LLM`** in System Settings.
4. Click **Analyze folder**. Each file becomes a proposal with a status — **Overwrite** / **Add** / **Unmatched** / **Ambiguous** / **Skip** — plus a confidence and an **old-vs-new preview**.
5. **Review**: tick the files to apply (or use *Accept all matched*), fix any QID or slot (version/type) inline, and filter the list (e.g. show only unmatched/ambiguous). Click **Compare** on any row for a full-window side-by-side of the existing vs new file (with the existing asset's reported issue shown); use the **←/→** arrow keys or Prev/Next to flip through, and **a** (or the Accept checkbox) to accept while reviewing.
6. Click **Apply**. Accepted files are copied into their canonical `SOURCE_PATH` location and the slot is overwritten (images replace the whole slot; DOC/MD replace the single slot). Watch the live log.

> **What "Back up replaced files" does:** when an accepted file would overwrite an existing slot, the current file(s) on disk are first copied to `Q:\Storage\System\ImportBackups\<timestamp>\<original/relative/path>` before being replaced. Nothing is backed up for *Add* proposals (there was no existing file). It is a manual safety net — the app does not auto-restore from it.

Opening Folder import from **Admin → Questions** via the **Import Files** button restricts matching to the currently-selected questions (and disables create-missing) — ideal for batch-fixing flagged questions.

### After importing
Run the tag editor in Admin → Questions to assign topics, levels, etc. to newly ingested questions. Use batch update for efficiency.

---

## 9. Export & Import

Navigate to **Admin → Export / Import**.

All exports are CSV, saved with a UTF-8 marker so Excel shows Chinese names correctly (keep **CSV UTF-8** when you save in Excel). Imports are **idempotent** — safe to re-run. Topic and chapter names in any import may be written in English, in Chinese, or as `English 中文`.

### Question Tags

**Export** produces one row per question with all tag fields:
```
qid, subject, major_topic, major_subtopic, minor_topics, subtopics, chapter, subchapter, section, level, q_type, correct_percentage, marks, description, answer, comment
```
`minor_topics` and `subtopics` are semicolon-separated lists. `marks` is blank for split-question stems (their total comes from the parts); on import, a value on a stem row is ignored with a warning, a blank cell clears the marks, and anything that is not a whole number from 0 to 999 is left unchanged with a warning.

**Import** reads the CSV and updates each question's tags. Choose which fields to import using the checkboxes before uploading.

### Topics / Subtopics

**Export** produces one row per subtopic (or one row for a topic without subtopics):
```
subject_id, topic_name, topic_name_zh, topic_hidden, subtopic_name, subtopic_name_zh, subtopic_hidden
```
`topic_hidden` / `subtopic_hidden` are `1` (hidden) or `0`. `*_name_zh` hold the Chinese names (blank when none).

**Import** creates topics and subtopics that don't already exist (by name match within subject, in either language), sets the order from the row order, and updates the hidden flags where the cell is `0` or `1` and the Chinese name where the `*_name_zh` cell is filled. A blank cell or a missing column leaves the value as it is, so older CSVs still import. An import never changes an existing English name — rename those on the Topics page. A row whose English name is unknown but whose Chinese name matches an existing topic updates that topic and is listed in the warnings.

### Chapters / Subchapters
Same format as Topics, but for the chapter system: `subject_id, chapter_name, chapter_name_zh, chapter_hidden, subchapter_name, subchapter_name_zh, subchapter_hidden`.

**Workflow tip**: Export → edit in Excel → import to bulk-create or update topics/chapters.

---

## 10. Database Health & Sync

Navigate to **Admin → Health** (Super Admin only).

### DB Statistics (auto-loads on page open)
- Total questions, assets, subjects
- Per-subject question and asset counts
- Anomalies: untagged questions, questions with no assets, questions with no level or q_type, duplicate QIDs, path mismatches, stems that still have their own tags, parts with no QUE (when the root also has none), empty range stems

Click any anomaly count to see the full list of affected QIDs.

### Untracked Files
Click **Scan Untracked Files** to find files on disk that have no corresponding DB record. Use this to catch files that were added to `SOURCE_PATH` but never ingested.

### Orphan Sync
Click **Dry Run** first to preview what would be removed:
- **Orphaned assets** — DB records whose file no longer exists on disk
- **Orphaned questions** — questions with no assets remaining (grace period: < 24h old questions are skipped; a stem that still has child parts is not treated as an orphan even if it has no files of its own)

Click **Delete Mode** (or run `python cli.py sync --no-dry-run`) to execute the deletions.

---

## 11. Toolbox

Navigate to **My Stuff → Toolbox**. The Toolbox is a home for self-service utilities. The landing page is available to all logged-in users; individual tools apply their own permissions.

### Markup (`/admin/toolbox/markup`)

Markup is available to all logged-in users. It is a mobile-friendly infinite white canvas for handwritten solutions and image annotation:

1. Open from **Toolbox → Markup**, from Present mode's QUE/SOL panel pencil button, by uploading/pasting an image inside the tool, or by sharing an image to the installed PWA on Android.
2. Draw with pen or highlighter. Use one finger/stylus to draw and two fingers to pan/pinch-zoom. The Hand tool pans with one finger.
3. Use lasso to select strokes and move/delete them. Add text or perfect line/rectangle/ellipse shapes from the toolbar.
4. Export/share creates a white-background PNG cropped to the regions containing the imported image or drawings.

Markup autosaves locally in the browser's IndexedDB so an in-progress drawing can be restored on the same device. It does not save drawings on the server.

**PWA notes**:
- Android Chrome can install Markup and expose it as a Share target for image files after the PWA has been opened once.
- iOS Safari can install the PWA and use upload/paste/photo-picker workflows, but iOS does not support Web Share Target. Use an iOS Shortcut workaround only as a manual fallback.
- PWA install/share features require HTTPS in production (localhost also works for development).

### PDF Tool (`/admin/toolbox/pdf`)

The PDF Tool is admin-only. It is a workbench for preparing scanned PDFs:

1. **Load a PDF** — upload a file, or **Pick from server** to choose one via the unified file selector (your accessible Shared subject folders + your personal My Files home, with filter / sort / paste-path; it starts in the folder you last used). You can also **drag a PDF or image file straight onto the preview grid** — it is uploaded and its pages are added untouched (no split / filters, default DPI; images become single pages), skipping steps 1–2.
2. **Process & add to preview** — pick the active source, set the **Resolution (DPI)** (page-size independent: 200 DPI ≈ A4 1654 px / A3 2339 px wide; 150 draft, 300 print), choose a *Rotate first* angle, an *A3 split mode*, and optional **deskew**, then add the resulting pages to the preview grid. Brightness, contrast, sharpen, grayscale, and black & white are applied in Step 3 (preview toolbar). The active-source page strip is shown here.
   - **Split modes**: *None* (whole pages); *Split each A3 down the middle* (left then right half); *Mode 1 — folded individual copies/booklets* (enter the ordered A4 pages per student; default 4, and padding slots such as the 8th page of a 7-page booklet are dropped per student); *Mode 2 — destapled A4 booklet stack* (the split halves are reordered back into reading order; assumes an even number of A3 pages).
3. **Assemble** — **select** pages (click; Ctrl/Cmd-click to toggle; Shift-click for a range; or drag a box over them — on touch devices tap **Select** or **long-press** a page to enter tap-to-select mode) and act on them with the **operations toolbar** (rotate, the **Adjust** menu for brightness / contrast / sharpen / grayscale / B&W / deskew, **Crop** — draw/move/resize a crop box and apply it to all selected pages; re-cropping narrows further and *Remove crop* restores the full page — Mark up, Find & Mark, reset, delete, copy/cut/paste). Keyboard shortcuts: **Del**, **Ctrl+A**, **Ctrl+C/X/V**, **Ctrl+Z**, **Esc**. Drag selected pages to **reorder** them together, **double-click** a page for a large preview (with a **Quick / Full res** toggle and ←/→ navigation), and load more PDFs to **merge** them into the same preview. A slider above the grid adjusts the thumbnail size (remembered per browser).
4. **Redact / Highlight / Mark up** (optional) —
   - **Mark up** opens a fullscreen editor: draw redact boxes, **Remove boxes** (erase content and leave plain white page — true removal on export, not just a cover), highlights, text, freehand pen strokes, or **insert an image** (signature, stamp, logo — PNG transparency preserved); move/resize/delete marks; **Copy to → all/selected pages** stamps a mark across the document. The **Text** tool is Acrobat-style — click the page and type directly (Enter = new line, click away to commit, Esc to cancel; click an existing text mark to re-edit), with **typeface** (Helvetica/Times/Courier) and **font size** controls that apply live while you type. The editor has its own per-page **Undo/Redo** (Ctrl+Z / Ctrl+Y) and **zoom** (mouse wheel, pinch, +/− buttons; pan with right-mouse drag, two fingers, middle-drag, or space+drag).
   - **Find & Mark** searches for phrases and marks every match: engines are **Auto**, **Digital** (PDF text layer), **OCR** (scanned pages — needs Tesseract, see Notes), or **AI** (vision LLM; reuses the PDF Import endpoints). Each term can **Highlight**, **Redact**, or **Remove** (erase to white) its matches. The AI engine has two modes: **Find the search terms** (each term keeps its own style) or **Custom instruction** (describe anything — "every signature", "all personal names" — with its own mark style). All searches **stream live progress** (per-page) and have a **Stop** button, so even long scanned PDFs never time out, and a **Run pages in parallel** option speeds them up (OCR across CPU cores, or AI round-trips across the endpoint's concurrency). Fuzzy matching with a threshold slider handles OCR noise; phrases broken across lines/pages still match; sideways/rotated scans are auto-detected (OCR retries other orientations). Results arrive as **pending** marks (dashed orange) — review and **Accept all** (or **Discard pending**), or adjust/delete them in the editor first. Pending marks are never exported.
5. **Export** — the **file name** defaults to the loaded PDF's name. Choose *Combined PDF* or *ZIP of page images*, an **Output** mode when marks exist (**Digital** keeps the PDF vector and applies **true redaction** — the covered text/images are removed from the file, not just hidden; **Image (flatten)** rasterises everything so redacted content is unrecoverable pixels), and an optional **Compression**: *Light* (recompress images, keep resolution), *Medium* (~150 DPI), *Strong* (~100 DPI), or *Fit to size…* with a max-MB limit (the server retries down a quality ladder until the file fits — best effort). Then **Export selected** (download) or **Save to server** (the file selector opens in folder-pick mode so you choose any writable location — a Shared subject folder or your My Files home; picking a folder root falls back to a `Saved` subfolder — so Batch PDF Import can pick it up). With a partial selection you are asked **Selected only or All pages**; with nothing selected, all pages export. If the server file name already exists you are asked to **Overwrite** or **Rename**. For Mode 1, tick *Separate file every 4 pages* to get one file per student.

**Notes**:
- Pages with only lossless operations (a single 90° rotate, or a crop) are exported without re-rasterising via `pypdf`; any pixel adjustment (deskew / brightness / sharpen / B&W) rasterises that page at the chosen DPI.
- Deskew requires NumPy (the control is disabled if NumPy is unavailable).
- **OCR search requires Tesseract**: install [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) (Windows installer) plus the `pytesseract` Python package. Common install paths are auto-detected; otherwise set `TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe` in `.env`. The OCR option is greyed out when unavailable. OCR render resolution is the **Toolbox OCR DPI** System Setting (default 300); parallel worker count is **Toolbox Find & Mark parallel workers** (`TOOLBOX_OCR_WORKERS`, default 4, capped by CPU count); sideways-scan handling is **Toolbox OCR auto-orientation** (`TOOLBOX_OCR_AUTO_ORIENT`, default on).
- **AI detect** requires AI Tools to be enabled with a vision-capable LLM endpoint (defaults to the PDF Import endpoint). Its prompts are editable on **Admin → AI Prompts** (group "PDF Batch Import — Generic Extraction", shared with Generic Extraction).
- The same processing controls appear in **PDF Batch Import → Step 1 → Pre-process scans**, so scans can be rotated / split / cleaned up as they are staged for import.

### PDF Batch Import (3 steps)

1. **Setup** — choose Exam paper or Generic extraction, enter the paper name (exam), upload or pick question/solution PDFs, set deskew/pre-process, optionally set **Pages** (1-based source PDF range such as `1-8` or `3,5,12-14`; blank loads every page), then **Load PDF**. If Paper name is still empty, choosing a PDF starts a guess from the first page and also fills a provisional name from the file name (`2024_P1A.pdf` becomes `PHYS_DSE_2024_P1A` when you admin only Physics). **Load PDF** uses that provisional name immediately and does not wait for the guess. When the guess returns a better code, and you have not typed over the field, the name updates (including the staged session). A name you have typed is kept. If the file name has no paper code and the guess is still running, Load PDF asks you to type a name or click Load PDF again after the guess finishes. That guess uses **Default LLM for PDF paper name** (System Settings → AI Tools); leave that blank to use the PDF Batch Import endpoint.
2. **Bounding boxes** — the usual path is **Detect questions**, then check and fix the boxes. You can also skip detection and draw every box yourself.
   - **Crop width** decides the left and right edges of every box. **Auto** (the default) uses the printed rectangle when the scan has one (dashed green guide; drag its rails to correct a page; each page's **Frame** button marks it "No frame" or adds one), and otherwise gives every question on that side the same width as the widest box — so frameless papers such as DSE multiple choice still get evenly sized crops. **Uniform width per side** ignores frames; **Model's own boxes** keeps exactly what the model drew. The line under the buttons tells you how many pages have a frame and what will happen to them.
   - **Split questions into parts** (for structured papers; starts ticked if the subject's default is on): after the numbered questions are found, a second pass cuts each one into its shared background (the **stem**, grey) and lettered parts (amber). While it is ticked the button reads **Detect questions + parts**. If the model returns parts but no stem and there is printed text above part (a), the stem is added for you (the log says so). A shared-stimulus range such as `31-32` ("Questions 31 and 32 refer to …") is split into its shared stem plus questions `31` and `32`; it is left alone when 31 or 32 already has its own box. **Detect parts** runs the split on any boxes that are still whole questions; per-question **Re-split** / **Unsplit** and each page's **Re-split page** redo it without starting over (a question that continues on another page is redone across all its pages).
   - Each page card has **Add box ▾**: **Add question** (the next number), **Add part** (the next letter of the question you draw inside — drawing the first part inside a whole question box shrinks that box to the stem above it; **Unsplit** puts it back), or **Add stem**. **Re-run ▾** re-detects one page (the arrow holds that page's method and endpoint). **Renumber from here** makes the numbers on this page and every later page run on consecutively; a question that continues from the previous page keeps its number, and parts move with their question. A shared-stimulus range such as **27-28** moves together with its questions 27 and 28. A box at the top of a page that carries the **same number** as the last box on the previous page is only kept as that question continuing when its row's **Cont.** button is on (detection turns it on for questions it sees spilling over a page). Otherwise Renumber treats it as a new question, and the numbering banner points such repeats out. Press **Cont.** to switch between "continues the question from the previous page" and "new question", then renumber.
   - Numbers update for you when you add or delete a box: adding a question shifts later questions up only where they would clash (a gap from a question the model missed is filled, not pushed along), and deleting a box only renumbers when it was the last box of that question. Parts and stems always move with their question. A banner above the pages checks the numbers on each side: a **drop** (numbers going down) is red and offers **Renumber … from page N**; a **gap** (e.g. "Q27–Q29 are missing between Q26 (page 8) and Q30 (page 10)") is amber and offers **Re-run page N** for any page in between that has no boxes; the same number boxed twice on one page is flagged too, because those boxes would be imported as one joined image.
   - A page whose model call failed (usually a timeout — each model call may take up to **LLM timeout for PDF import calls**, 60 s by default in System Settings, and each page is tried twice) shows a red **detection failed — Re-run** badge instead of "no regions"; hover it for the error, then click **Re-run** on that page. A Re-run waits longer: up to the endpoint's own **timeout** (Admin → LLM Endpoints, 120 s by default) when that is longer than the import timeout. If one page still times out, raise that endpoint's timeout, or pick a faster endpoint in the page's **Re-run ▾** menu.
   - Every row has a **+** menu for adding to *that* question (not a new question — use **Add box ▾** for that). The new box gets the same width, so you only drag its top or bottom edge:
     - **Stem** goes at the top of the question.
     - **Part Q4c** goes at the bottom.
     - **Parts Q4a + Q4b** cuts a whole question in half when it has no stem.
     - **Sub-part** adds `4bi` inside a part, or `4bii` below `4bi`.
     If the question's original box has empty space above or below, the new box fills it. Otherwise it is cut from the neighbouring box, and the two stay joined: drag the line between them and both move. On a whole question, Stem or Part turns it into a stem + part (a), and **Unsplit** puts it back as one box.
   - While a Re-run or Re-split is in flight the clicked button shows a spinner and the other page actions grey out (the log still lists each model step). Q# can be `3`, `3a`, `3ci`, or `23-24`; a part with its own sub-parts (`4d` above `4di`, `4dii`) is simply labelled that way and turns grey automatically — the grey/amber role is worked out from the labels you type, never set by hand. The **Delete** key removes the highlighted box. After you click a box, the **arrow keys** nudge it (hold **Shift** for bigger steps). Hold **H** while dragging to hide the magnifier. Each page's list runs top to bottom in the same order as the boxes on the page. The link icon marks a part as **uses earlier parts** (see below).
   - Once a job has run, a strip stays pinned under the top bar while you scroll. It shows what is happening (loading the PDF, detecting questions with a page count, splitting parts, the AI agent, re-running a page, importing), whether it finished, stopped or failed, and the latest log line. It has **Stop** while a job can be stopped and **Log** to jump to the full log. **Detection method** is the first control in this step. **LLM only** is the default and is unchanged. **Classical CV** finds the printed question numbers and draws the boxes with no model call (needs NumPy; a local Tesseract install can read the numbers); while it is selected the vision endpoint, parallel toggle, custom prompt, debug, and **Run AI agent** are hidden, and **Model's own boxes** is not offered. Custom prompt and debug stay under **Advanced** for the LLM method, which also shows the box axis order of the chosen endpoint. Pages it is unsure about show a confidence badge and a yellow banner. **Re-detect low pages with LLM** calls the vision model for those pages only, and only after you click it. Generic extraction stays on LLM only. The IMG Split page can use Classical CV for the optional "find the question first" pass; splitting into parts is still the model.
   - **Run AI agent** (experimental; exam papers, after the PDF is loaded): a full-auto alternative to the detection buttons, in its own strip in this review step. The agent first reads the whole paper as thumbnails to build an outline (which pages hold questions, which numbers, which parts), then locates questions with those expectations, splits multi-part questions, re-draws its own boxes and asks the model to check them, and repairs what it can. Anything it could not settle appears in the **Needs attention** panel (red = a question or part it could not find, amber = something to double-check); click an entry to jump to the box. Review only those, then Import. Running the agent replaces any boxes already in the session. The run continues on the server if the browser tab drops; reopen the page or click **Run AI agent** to rejoin. Cost is capped by **AI agent: LLM call budget per run** in System Settings.
   - **Marks**: on exam papers each question box row has a small marks box. Detection fills it with the printed marks when it can read them: the question total on a whole question, each part's own marks after **Split into parts** (the stem row then keeps the printed total, if any). Correct or type values by hand. When a question's parts add up to something other than its total, an amber **Check the marks** banner above the pages lists it (e.g. "Q4: parts add up to 9 but the total is 10"). Only the marks on parts and unsplit questions are saved; a stem's number is just the check value.
3. **Import** — exam: pick QUE/SOL versions (both default to ENO), overwrite/trim options, **Import to database**; generic: **Download all as ZIP**. Parts flagged "uses earlier parts" are stored with that flag. Marks are written only where the question has none yet, unless Overwrite is ticked; when any marks will be written, a restore point (`PDF import (marks)`) is saved first.
- Config keys: `TOOLBOX_DEFAULT_DPI` (default resolution; also in Admin → System Settings), `TOOLBOX_OCR_DPI`, `TOOLBOX_OCR_WORKERS`, `TOOLBOX_OCR_AUTO_ORIENT` (System Settings), `TOOLBOX_RASTER_WIDTH`, `TOOLBOX_EXPORT_WIDTH`, `TOOLBOX_SAVE_SUBDIR`, `TESSERACT_CMD` (`.env` only). Dependencies: `pypdf>=4.0`, `rapidfuzz`, `pytesseract` (+ local Tesseract install for OCR).

---

## 12. File Browser

There are now **two** browsers sharing one backend:

**Super-admin browser** — **Admin → Files** (Super Admin only). Browse, upload, download, rename, delete, copy and create directories across multiple **roots**: `Source`, the whole `Storage` tree, and any extra roots you register via **Manage roots** (must be on the same drive as `SOURCE_PATH`; they persist in System Settings). Useful for correcting filenames without direct file-system access.

**Per-user browser** — **My Stuff → File Browser** (`/files/browser`), available to everyone except pure viewers. Each user sees:
- their personal **My Files** home (`Storage/User/<username>`) — full read/write;
- the **Shared** folder for each subject they can access — read/write for subject **admins**, read-only for **users** (viewers are excluded);
- their `generated/` subfolder is shown **read-only** (manage generated documents from **My Files** instead, so database records stay in sync).

The browser reopens in the folder you last used (My Files or a Shared subject folder). It is saved on your account, so it follows you to another computer. PDF Import, Smart Import, and the PDF Tool open their server file/folder picker in that same folder. **Admin → Files** remembers its own place separately, so browsing Source does not change the My Files / Shared folder.

**Note**: After renaming asset files in `Source`, re-run ingestion or use the question rename function in Admin → Questions to keep the database in sync.

---

## 13. System Settings (Super Admin)

Navigate to **Admin → System Settings**.

A DB-backed page for runtime tunables. Changes apply immediately to the running server — **no restart needed**. Settings persist in the `system_settings` table and override the `.env` / `Config` bootstrap default. Reset any single setting back to its `.env` default with the per-row "Reset to .env default" link.

### Categories

| Group | Keys | Notes |
|---|---|---|
| Dashboard | `QUESTIONS_PER_PAGE` | Default page size for question lists (users can still override per session). |
| Markdown | `MD_MAX_SIZE_BYTES` | Hard cap on individual `.md` asset uploads. |
| Word COM | `WORD_COM_TIMEOUT`, `WORD_COM_LOCK_TIMEOUT` | Per-job watchdog / global-lock wait. |
| Thumbnails | `DOC_THUMBNAIL_WIDTH`, `THUMBNAIL_TRANSPARENT`, `THUMBNAIL_WHITENESS_THRESHOLD`, `THUMBNAIL_BOTTOM_PADDING_PX`, `THUMBNAIL_SYMMETRIC_HORIZONTAL_CROP`, `THUMBNAIL_TEXT_AREA_CROP` | Apply to new renders only — after changing, run **Database Health → DOC Asset Thumbnails → Force Re-render All** to apply to existing cache. |
| Batch IMG Generation | `BATCH_IMG_DEFAULT_WIDTH`, `BATCH_IMG_DEFAULT_STITCH` | Defaults for **Generate IMG** in Question Management (pre-filled in the form for super admins; applied by the server when the width is left blank). |
| AI Tools | `AI_TOOLS_ENABLED`, `LLM_IMAGE_MAX_DIM`, `*_DEFAULT_LLM` | Master on/off switch, image downscale size, and per-feature default LLM endpoints (`AUTOTAG`, `MD`, `CHECK`, `SOLVEGEN`, `SOLVECHECK`, `PDF_IMPORT`, `PDF_PAPER_NAME`, `EXPLAIN`). `PDF_PAPER_NAME` is only the paper-name guess; blank uses the PDF Import endpoint. |
| PDF Import | `PDF_IMPORT_RASTER_WIDTH`, `PDF_IMPORT_RASTER_WORKERS`, `PDF_IMPORT_LLM_TIMEOUT_SECONDS`, `PDF_IMPORT_COORD_ORDER`, `PDF_IMPORT_DESKEW_DEFAULT`, `PDF_IMPORT_DEFAULT_METHOD`, `PDF_IMPORT_CROP_PAD_PCT`, `PDF_IMPORT_REFINE_GROW_PCT`, `PDF_IMPORT_ASSIST_PAD_PCT`, `PDF_IMPORT_CV_LOW_CONFIDENCE`, `PDF_IMPORT_TRIM_WHITE_DEFAULT`, `PDF_IMPORT_WIDTH_MODE_DEFAULT`, `PDF_IMPORT_FRAME_INSET_PCT`, `PDF_IMPORT_FRAME_NORMALISE_WIDTH` | Raster quality / parallelism, how long one detection / split model call may take (60 s; 0 = the endpoint's own timeout), the default bounding-box axis order (an endpoint can override it), the starting Crop width mode, page-frame inset / crop-width normalise, and the defaults pre-ticked in the PDF Batch Import wizard. |
| Toolbox | `TOOLBOX_DEFAULT_DPI`, `TOOLBOX_OCR_DPI`, `TOOLBOX_OCR_WORKERS`, `TOOLBOX_OCR_AUTO_ORIENT`, `TOOLBOX_SESSION_RETENTION_HOURS` | PDF Tool export DPI, Find & Mark OCR settings, and how many hours staging sessions stay in the **Restore session** list before purge (default 48). |
| Markup | `MARKUP_NORMALIZED_MAX_DIM` | Longest-edge canvas size (world units) for imported Markup images (default 2400). Larger = bigger default fit view and thicker default pen sizes. |
| SMS sign-in | `SMS_SSO_ENABLED`, `SMS_LOGIN_BUTTON_ENABLED`, `SMS_JIT_ENABLED`, `SMS_FEED_ENABLED`, `SMS_FEED_BRAKE_MIN`, `SMS_FEED_BRAKE_PCT`, `SMS_EMBED_ENABLED` | See section 5 "SMS sign-in (when enabled)" and [SMS_SSO_DEPLOYMENT.md](SMS_SSO_DEPLOYMENT.md). `SMS_LOGIN_BUTTON_ENABLED` (off by default) shows **Sign in with SMS** on the OQB login page; leave it off when staff should open OQB only from inside the SMS. `SMS_EMBED_ENABLED` lets the SMS show OQB inside its own page (HTTPS only); leave it off otherwise. |
| Requests and Review | `REQUESTS_ENABLED`, `REQUESTS_MIN_REPORT_LEVEL`, `REQUESTS_MAX_ATTACHMENT_MB`, `REQUESTS_MAX_ATTACHMENTS_PER_MESSAGE` | Turn Requests on or off, the lowest role that may report (default `user`; `viewer` lets view-only staff report too), and attachment limits (20 MB, 10 files per message). |
| AI agent | `AGENT_MCP_ENABLED`, `AGENT_MCP_ALLOWED_IPS`, `AGENT_DEFAULT_NAME` | The AI agent endpoint (off by default) and the addresses allowed to call it (default this computer only). See "AI agent endpoint" below. |
| Chat links | `CHAT_LINKS_ENABLED`, `CHAT_LINKS_RATE_LIMIT_PER_MINUTE`, `CHAT_LINKS_MAX_TURNS_PER_SESSION`, `CHAT_LINKS_UNSAVED_RETENTION_DAYS` | Turn Chat Links on or off, messages per minute from one address (10), the most messages in one chat (50) and how long unsaved chats are kept (7 days). See "Chat Links" below. |
| Sign-in and sessions | `CSRF_MODE`, `PASSWORD_SESSION_LIMITS`, `PASSWORD_REMEMBER_DAYS` | `CSRF_MODE`: keep `enforce`; `report` only logs refused posts (first days of a deployment). Password sessions end after 12 h or 2 h idle unless **Remember me** was ticked (unlinked accounts only, up to `PASSWORD_REMEMBER_DAYS`, 0 hides the box). SMS sessions always end after 12 h / 2 h idle. |

The authoritative list with types, ranges, and defaults is [docs/core/06-system-settings.md](../core/06-system-settings.md).

### LLM Endpoints (AI Tools)

The **AI Tools** feature (proofreading, Markdown generation, solve-generation/checking, and auto-tagging in Question Management — tuned per subject under **AI Tagging Tuning**, see section 7) needs at least one configured LLM endpoint. Open **Admin → LLM Endpoints** (linked from the System Settings header and the Admin navbar; super-admin only).

- Click **Add Endpoint** and fill in: **Name**, **Model name**, **Base URL** (the API root — e.g. `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, `https://api.poe.com/v1`, or `http://localhost:11434/v1`; do **not** include `/chat/completions` or `/responses`), **API key** (optional — blank uses the `.env` `LLM_API_KEY`), provider, max output tokens, temperature, timeout, and the **Vision** toggle.
- **API protocol**: **Chat Completions** (default — local Ollama/LM Studio, OpenRouter GPT-5.5) or **Responses API** (recommended for Poe reasoning models).
- **Box axis order**: how the model writes bounding boxes for PDF import, the PDF tool's region scan and figure crops. Leave it on **Use system default** (`PDF_IMPORT_COORD_ORDER`) unless the boxes come out shifted or transposed; Gemini / Gemma models usually need **y-first**. Setting it per endpoint lets a Gemini and a Qwen endpoint be used side by side.
- **Reasoning**: set **Reasoning effort** (`off` / `low` / `medium` / `high`, or inherit from System Settings → **Default reasoning effort**). For Responses endpoints, set **Reasoning summary** (`auto` / `none`). Raise **Max output tokens** (e.g. 8192+) for reasoning models. Use **Advanced request JSON** for provider-specific body fields (Poe Chat Completions may need keys here because top-level `reasoning_effort` is ignored).
- **Vision is required** for both AI Tools operations. Local models must be vision-capable (e.g. Qwen-VL, Llava, Llama-Vision).
- API keys entered here are **encrypted at rest** (Fernet). The plaintext is never shown again — leave the key field blank when editing to keep the stored key, type a new value to replace it, or tick **Remove the stored key** to fall back to `.env`.
- Use the **Test** button to send a tiny ping and confirm connectivity / auth / model name.
- Use the **Chat** button for a raw direct conversation with the endpoint. Vision endpoints support pasted, dragged, or attached images; reasoning models show a collapsible **Reasoning** panel while streaming.
- Cloud (OpenAI, OpenRouter, Poe) and local (Ollama, LM Studio, vLLM) endpoints all work, as do Anthropic/Gemini behind an OpenAI-compatible proxy.

### Settings that stay in `.env`

Secrets and infrastructure paths are intentionally NOT exposed here:

- `SECRET_KEY`
- DB credentials (`DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`)
- `SOURCE_PATH`, `OUTPUT_PATH`, `DOC_THUMBNAIL_PATH`
- `PANDOC_PATH`
- `LLM_API_KEY` (global fallback LLM key), `LLM_KEY_SECRET` (Fernet secret for encrypting endpoint keys — rotating it invalidates stored keys)
- `AGENT_API_TOKEN` (the AI agent's key), `REQUESTS_PATH` (where request attachments are kept; default `STORAGE_PATH\Requests`), `CHAT_LINKS_PATH` (images sent in chat links; default `STORAGE_PATH\ChatLinks`)

Edit these in `.env` and restart the server.

### AI agent endpoint (MCP)

An external AI agent (for example a scheduled Grok bot running on the server) can read the library, handle Requests, submit Review batches and make changes through `/mcp`. Every change it makes is logged, carries a reason, and takes a restore point before tag or topic changes. It cannot delete anything.

To set it up:

1. Put a long random value in `.env` as `AGENT_API_TOKEN` and restart the server. Treat it like a password: it gives **super-admin** access.
2. Turn on **AI agent → `AGENT_MCP_ENABLED`** here. Leave `AGENT_MCP_ALLOWED_IPS` at `127.0.0.1,::1` when the agent runs on this server; add another address only for a trusted machine.
3. Point the agent at `http://127.0.0.1:5000/mcp` with the header `Authorization: Bearer <token>` (and `X-Agent-Name: Grok` so its messages carry a name). For an agent that can only start a local program, use `scripts/oqb_mcp_stdio.py` with the token in the `OQB_MCP_TOKEN` environment variable.
4. The agent first calls `get_instructions`, which returns the agent playbook (`docs/agents/PLAYBOOK.md`): how to work through requests, when to ask for approval, how to propose review batches.

**Waking the agent at once (optional).** If the agent's platform gives its routine a webhook URL (for example a Grok Bot routine), put it in `.env` as `AGENT_WAKE_WEBHOOK_URL` (HTTPS), with `AGENT_WAKE_WEBHOOK_SECRET` if the routine checks a secret, and restart. OQB then calls that URL whenever a teacher's or admin's action leaves a request waiting for the agent: a new report, an answer to the agent's question, an approval or rejection. The agent starts within seconds instead of at its next scheduled run. The call carries only the request number, status, subject, title and linked QIDs, never the message text. If the call fails, nothing changes for the teacher; the agent's regular schedule still picks the request up.

To stop the agent at once, turn `AGENT_MCP_ENABLED` off; the endpoint then answers "not found". To review what it did, ask it (or a developer) for `list_agent_actions`, check the request threads it posted in, and use **Restore Points** to undo tag changes.

### Chat Links (pre-defined prompt chats)

**Admin → Chat Links** (super admins) publishes a chat with a fixed instruction for the model, shared as a link and a QR code. Example: a Chinese-writing tutor that looks at a photo of a student's essay and gives advice on the second paragraph, but never writes it for them. The people using the link do not need an OQB account unless you ask for one.

1. Click **New chat link** and fill in:
   - **Title** (shown at the top of the chat page), **Description** (optional; only admins see it).
   - **System prompt**: what the model must and must not do; it applies to every message.
   - **Welcome message** (optional, Markdown): shown first, for example "Take a photo of your essay and send it".
   - **What people can send**: text, images, or both, and **Images per message**. Images need an endpoint with **Vision** on.
   - **Replies**: unlimited (up to the hard cap in System Settings), or a number of follow-up messages. `0` = one message and one reply.
   - **Save chats so super admins can read them later**: on = every chat appears under **Saved chats**. Off = you cannot read them; the server deletes them after the retention period.
   - **Ask for a name before the chat starts**, with a label such as "Name and class number".
   - **LLM endpoint**, and optionally **Max reply tokens** and **Messages per day for this link**.
   - **Access**: leave both off for anyone with the link; add a **Password**, **Require an OQB sign-in**, or both.
   - **Expires** (optional) and **Enabled**.
2. Click **Create chat link**. The **Share** card shows the link (**Copy link**, **Open**) and the QR code (**Copy QR image**, PNG and SVG download).
3. Edit the link at any time; users see the change on their next message. **New link (revoke the old one)** retires the old link and QR (for example after it reached the wrong class). **Turn off** stops it at once ("not found" for users); an expired link says it has expired. You can still open a turned-off or expired link yourself as a preview.

Users' browsers keep a copy of their chat. When they open the link again they choose **Continue previous chat** or **Start a new chat**. The reply limit is counted on the server, so starting over or clearing the browser does not reset an ongoing chat, but a new chat is a new allowance (the per-minute limit and the daily cap still apply).

**Delete** asks you to type the title and removes the link with all its chats and images.

### Tips

- After flipping **THUMBNAIL_TRANSPARENT** on/off, the existing cached PNGs still use the old setting. Run **Force Re-render All** in DB Health to apply.
- **WORD_COM_LOCK_TIMEOUT** governs how long an incoming generation will wait if another Word job is in progress. Raise it for large batch generations; lower it for snappier UX.
- **MD_MAX_SIZE_BYTES** is enforced on upload. Existing oversized MD assets remain readable.

---

## 14. Backup & Recovery

### Undoing tag / topic mistakes in one subject
Use **Admin → Restore Points** first (see [Restore Points](#restore-points-admin--restore-points-per-subject)). It rolls back one subject's topic / chapter lists and question tags without touching other subjects, and the restore itself can be undone. Restoring a whole database dump would also roll back every other subject's work since the dump.

The MariaDB binary log is off on the current host, so there is no point-in-time database recovery — keep regular dumps as well.

### Database Backup
```bash
mysqldump -u root -p oqb2 > oqb2_backup_$(date +%Y%m%d).sql
```

### File Backup
Back up the entire `SOURCE_PATH` directory (the question library) and the `STORAGE_PATH` tree. Within `STORAGE_PATH`, the important data is `Shared/` (per-subject shared files) and `User/` (personal homes + generated documents); `System/` holds only regenerable caches/temp and can be skipped. Generated documents can also be re-created from the app, so they are lower priority than `Source` + `Shared`.

### Migrating an existing deployment to the Storage tree
After upgrading, relocate legacy files into the new layout. **Preview first** (no changes are made):
```bash
python cli.py migrate-storage --dry-run
```
Review the printed plan, then apply:
```bash
python cli.py migrate-storage --no-dry-run
```
This creates the `Storage` tree + one `Shared/<SUBJECT>` folder per subject, moves the DOC thumbnail cache into `System/doc_thumbnails`, moves each generated document (and its PDF sibling) into `User/<username>/generated`, and archives the old flat `Source_PDF` into `Shared/_archive` (super-admin only — subject admins refile from there into each subject's Shared folder). It is idempotent and skips anything already in place. Use `--old-pdf-source` / `--old-thumbnails` if your legacy folders aren't at the defaults.

### Recovery
```bash
# Restore database
mysql -u root -p oqb2 < oqb2_backup_20260523.sql

# Re-ingest if source files were modified since backup
python cli.py ingest
```

---

## 15. Production Deployment

### Security Checklist
- [ ] Change default `admin` password
- [ ] Set a strong, random `SECRET_KEY` in `.env`
- [ ] Leave the interactive debugger off (`use_debugger=False` in `run.py`; `FLASK_DEBUG` does not turn `/console` back on)
- [ ] Use a strong database password
- [ ] Enable HTTPS via reverse proxy
- [ ] Restrict DB access to localhost only
- [ ] Review user permissions regularly

### Gunicorn + Nginx Example

`gunicorn.service` (systemd):
```ini
[Service]
WorkingDirectory=/opt/oqb2
ExecStart=/opt/oqb2/venv/bin/gunicorn -w 4 -b 127.0.0.1:5000 "app:create_app()"
Restart=always
```

Nginx config snippet:
```nginx
location / {
    proxy_pass http://127.0.0.1:5000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    # Needed for SSE (ingestion/health streams):
    proxy_buffering off;
    proxy_cache off;
}
```

---

## 16. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Images not displaying | `SOURCE_PATH` wrong or drive not mounted | Verify `.env`, ensure drive is accessible |
| Ingestion skips all files | Wrong folder structure or filename convention | Check the naming rules in Section 8 |
| Generation stays "pending" | Background thread crashed at startup (likely DB error) | Open `oqb.bat`, view the log, then restart from that window |
| Site down after a reboot | Boot task missing, or the server exited | Open `oqb.bat`. Check health and the log. Menu 8 installs the boot task |
| PDF / Word fails only when nobody is signed in | The boot process has no interactive desktop | `oqb.bat` menu 8, and store the Windows password in the task |
| Can't access admin panel | User has no admin permissions | Super admin must assign `admin` role |
| "stale generating" on startup | Server restarted mid-generation | Auto-reset to `failed` — safe to regenerate |
| Sync deletes too much | Files on a network drive that was temporarily disconnected | Only run sync when `SOURCE_PATH` is fully accessible |
| Path mismatch in health stats | File was moved/renamed externally | Use Admin → Questions rename, or re-ingest |
