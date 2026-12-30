<p align="center">
  <img src="docs/banner.svg" alt="automa: your internship agent" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-7C3AED"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
  <img alt="Expo" src="https://img.shields.io/badge/Expo-iOS%20%7C%20Android-000020?logo=expo&logoColor=white">
  <img alt="Runs locally" src="https://img.shields.io/badge/AI-local%20or%20any%20API-06B6D4">
  <a href="https://github.com/aamodpaudel/automa/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/aamodpaudel/automa?style=social"></a>
</p>

<p align="center">
  <b>Stop sending 300 applications into the void.</b><br>
  automa finds internships with few applicants, ranks them for <i>you</i>, tailors your resume to each one and fills
  in the whole application. You swipe and approve from your phone. Nothing is submitted without your OK.
</p>

<p align="center">
  <a href="docs/SETUP.md"><b>Set it up in 20 minutes →</b></a>
</p>

---

## Why automa

Most students apply to the same 50 famous postings that 5,000 other people found on the same lists. automa does the
opposite: it hunts for **fresh postings with few applicants** at companies that match what you actually do. Then it
removes the busywork, so you can spend your time on the applications that count.

|  | The usual way | With automa |
|---|---|---|
| Finding roles | Scrolling the same big lists as everyone else | ~400 company job boards, GitHub lists, LinkedIn, Handshake, YC, Google Jobs, ranked by fit **and** competition |
| Resume | One resume for everything | Tailored for each posting: the right version for the role, most relevant bullets first, max 2 pages |
| Forms | Typing your address for the 80th time | Filled from your profile and answer memory. Each answer is asked once and reused forever. |
| Short essays | Starting from a blank box | Drafted from your own resume and stories, in your voice. Never invented. |
| Tracking | A spreadsheet you forget to update | Updated from your inbox automatically |

## Features

**🎯 Matching built for low competition**
- Every posting gets a **match score** and a **focus tier**. Startups, team-specific roles and postings off the big
  lists come first. Household names with thousands of applicants come last.
- **Live LinkedIn applicant counts.** A posting that already has 200+ applicants sinks; a fresh one with 12 rises.
- **Fresh-posting alerts:** a match posted hours ago goes to the top with a phone alert, because early applicants get
  read first.
- **Learns from your swipes**, within limits, so the scores keep their meaning.
- Filters out what you can't apply to, such as citizens-only and ITAR roles, roles for other schools' students, and
  closed postings.

**📝 Applications drafted, never auto-submitted**
- **Tailored resume** for each job, edited in your own .docx so your formatting stays. You see the before and after.
- **Whole form filled** in a hidden browser (Greenhouse, Lever, Ashby, SmartRecruiters and more), with each field marked by where its
  value came from: profile, memory, guess or empty.
- **Approve & submit** from your phone. If the site rejects something, it comes back to you instead of going in wrong.
- **Workday, iCIMS and Handshake:** open them in the app's own browser and tap **Fill**, or use the **Chrome
  extension**. CAPTCHAs are never bypassed.

**✍️ Writing help that stays honest**
- **Short answers** ("Why this company?") drafted only from your resume and your story bank.
- An **AI recruiter check** reads each posting against your resume and tells you when a hard requirement is missing.

**🤝 Networking**
- A **People** tab finds who can get you in: past interns, people who held the role you're applying for, recruiters,
  founders and alumni. It drafts a connection note under 200 characters plus a longer message. You send them yourself.

**🎓 Beyond jobs**
- **Fellowships, grants and programs**, with a filter for international (F-1) students.
- A **Learn** board of courses, GitHub projects, hackathon ideas and startup ideas, each scored for you.

**📬 Tracking**
- **Gmail sync** (read-only) moves applications to interview, rejected or offer, which also teaches the ranking.

**🔒 Private by design**
- Everything runs on **your laptop**: profile, resume, answers and database. Use a **free local model**
  ([Ollama](https://ollama.com)) or any OpenAI-compatible API (Gemini, OpenAI, OpenRouter, Grok, Kimi). Matching,
  form filling and answer memory never get an answer from an AI model.
- One **opt-in exception**: the essay humanizer (`HUMANIZER_ACTOR`, off by default) sends each essay draft to a
  third-party Apify actor.

## Action Center

Open **Actions** to filter pending tasks by category or search by company, role, or issue.
Each task has one primary category. Swipe the filter row horizontally to see all active categories.

- **Verification, sign-in and form issues** can reopen the employer page. Tap **Fill** if needed, check the role and submit yourself. This opens the saved URL in the app and does not restore the backend browser session.
- **Review, missing information, documents and consent** open the draft for review. Questions can be answered on their cards.
- **Check submission** means the site did not show a recognizable confirmation. Check your email or portal before trying again.
- **Assessments and interviews** use matched messages from optional Gmail sync. Follow the instructions in the original email. Marking a follow-up complete closes the task without submitting another application.

New Expo and ntfy action alerts carry a job ID and task ID. Automa looks up the task on the configured server before opening it. Resolved alerts return to Actions. Older job-only alerts require one unique pending application task. Update the backend and mobile client together to enable these links.

## How it works

```mermaid
flowchart LR
    A["🔎 Find<br/>~400 job boards, GitHub lists,<br/>LinkedIn, Handshake, YC, Google Jobs"] --> B["🎯 Rank<br/>fit + applicant count<br/>+ freshness + your swipes"]
    B --> C["📱 Swipe<br/>✓ apply · ✕ skip · ★ priority"]
    C --> D["📝 Draft<br/>tailored resume +<br/>whole form filled"]
    D --> E["👀 Review<br/>edit any field<br/>on your phone"]
    E --> F["✅ You approve<br/>it submits"]
    F --> G["📬 Track<br/>Gmail sync"]
    G -. "outcomes teach the ranking" .-> B
```

```
 phone (Expo app)                        your laptop (the server)
 ┌──────────────────┐                   ┌───────────────────────────────────────────────┐
 │ Matches (swipe)  │ ◄─── Wi-Fi or ──► │ FastAPI  app/main.py                          │
 │ Inbox → Review   │     Tailscale     │  ├ sources.py   job boards, lists, LinkedIn    │
 │ Tracker · People │                   │  ├ matching.py  local scorer + learner         │
 │ Profile / memory │ ◄── push alerts ─ │  ├ tailor.py    resume per posting             │
 └──────────────────┘                   │  ├ applier.py   draft → your approval → submit │
                                        │  ├ llm.py       Ollama or any OpenAI-style API │
 Chrome extension ◄────────────────────►│  └ scheduler    find every 6 h, draft every 20 m│
                                        └───────────────────────────────────────────────┘
```

<details>
<summary><b>The full pipeline, step by step</b></summary>

1. **Find**, every 6 hours, from every source. Each match gets a **focus tier**, and the learned score only orders
   jobs *within* a tier:
   - **Tier 1:** a company with a direct line from your school (`preferences.connections`), a role on your focus
     track at a company that isn't a household name, or a small startup in your field
   - **Tier 2:** other smaller or less crowded companies, and focus-track teams at big companies
   - **Tier 3:** household names, with thousands of applicants per role

   Within a tier, your **role list** decides (`matching.pref_rank`). The default list leans ML + signal processing:
   biosignal / health sensing, audio / DSP, medical devices, medical imaging, BCI, then AI / ML, SWE and data
   science. Edit it for your field. **Resume per track:** each job starts from the resume version for its rank
   (`resume.variants` in `data/profile.json`), then tailoring adjusts it to the posting.
   **⋯ / ⚑ on any job:** flag a posting as closed, a repost or not related. A flagged role never comes back.
2. **Pick:** you swipe or paste a link. Autopilot drafts up to `AUTOMA_DAILY_TARGET` (8) a day from tier 1-2 matches
   scoring at least `AUTOMA_AUTOPILOT_MIN_SCORE`, at most 2 per company, one per role (the same role posted in 5
   cities is drafted once), and pauses while 25 drafts wait on you.
3. **Draft:** the resume is tailored (headline, skills and bullets reordered by relevance; bullet rewording only
   with an API model, because small local models invent claims). The form is filled in a hidden browser and
   **never submitted**.
4. **Review on the phone:** every field shows its value and its source. **View & edit filled form** shows the whole
   application with a screenshot of the page. Essays are written ahead from your story bank within the form's limit
   (or it asks you for a missing detail), and each one needs your **Looks good** before Submit unlocks. If the form
   says not to use AI, nothing is written ahead and you get a warning.
5. **Approve & submit:** the server re-fills exactly what you approved and submits it. Your edits go into memory.
6. **Track:** Gmail sync reads recruiting emails every 30 minutes and updates the tracker.

</details>

## Quick start

```bash
git clone https://github.com/aamodpaudel/automa.git && cd automa
cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python -m playwright install chromium
cp ../.env.example ../.env       # set AUTOMA_API_TOKEN and AUTOMA_LLM
.venv/Scripts/python -m uvicorn app.main:app --host 0.0.0.0 --port 8787
# then: cd mobile && npm install && npx expo start  → scan with Expo Go
```

The full walkthrough, including macOS, connecting your phone, and the Chrome extension, is in
**[docs/SETUP.md](docs/SETUP.md)**.

## Writing model (`AUTOMA_LLM` in `.env`)

| Setting | Cost | Notes |
|---|---|---|
| `ollama` (default) | free | Runs on your laptop (a GPU with 8 GB or more helps): `ollama pull qwen3:8b` |
| `openai` + Gemini base URL | free tier | Key from Google AI Studio. The free tier may use your data. |
| `openai` (OpenAI, Grok, Kimi, OpenRouter) | paid | Any OpenAI-compatible API; base URLs are in `.env.example` |
| `none` | free | Your master resume as-is; you write the essays |

Only resume tailoring, essay drafts, outreach messages and idea lists use it, plus sorting unclear form questions into
"fact" or "essay". It never supplies a fact on a form.

## Sources

| Source | How | Needs |
|---|---|---|
| SimplifyJobs and other GitHub internship lists | public GitHub data, with descriptions fetched for top postings | nothing |
| ~400 Greenhouse / Lever / Ashby company boards | official public APIs, discovered automatically | nothing |
| LinkedIn job search + applicant counts | Apify actor, daily | `APIFY_TOKEN` |
| Handshake, YC Work at a Startup, hiring.cafe | Apify actors | `APIFY_TOKEN` |
| Google Jobs | SerpApi, daily | `SERPAPI_KEY` (free plan) |
| Your GitHub repos | GitHub API, used for matching and essay context | optional `GITHUB_TOKEN` |
| Essay humanizer (off by default) | Apify actor, once per essay draft; sends the essay text to a third party | `HUMANIZER_ACTOR` + `HUMANIZER_APIFY_TOKEN` |
| Anything else | paste the posting's link, or browse inside the app and tap **Add job** | nothing |
| Your Gmail | IMAP, read-only, every 30 minutes | `GMAIL_APP_PASSWORD` |

## Make it yours

The first start writes a blank `data/profile.json`. Fill it from the phone's **Profile** tab or by hand:

- `name`, `email`, `phone`, `addresses`, `education` (add `school_short`, e.g. "MIT"), `work_auth`, `languages`
- `resume.master_docx`: path to your resume (.docx); `resume.variants` for versions per track
- `about`: a few sentences about you, used for idea lists and outreach; `pitch`: one line ("I built X ...");
  `focus`: what you work on ("ML and robotics"); `ideas_context`: extra rules for idea lists
- `preferences.connections` (companies with a line from your school), `preferences.near_school` (cities near you),
  `interests` (term weights from 0 to 3)
- Optional: `data/ideas_seed.json` and `data/opportunities_seed.json`, your own curated lists

The default role lanes (in `matching.py`) and LinkedIn searches (`LINKEDIN_SEARCHES` in `.env`) lean toward ML and
signal processing. Change them to fit your field.

**Private files, never committed:** `resume/` (your resumes), `data/` (database, profile, answer memory, tailored
resumes, logs), `.env` (keys).

### Run it as an always-on server (Windows, optional)

Use a scheduled task that starts `backend/run_server.py` at login (logs go to `data/server.log`). Run
`setup_admin.ps1` once as administrator: it turns off Wi-Fi power saving and lets only your own Tailscale devices
reach port 8787.

## Use at your own risk

automa automates job sites whose terms of service may forbid scraping or automated form filling (LinkedIn, Workday
and others). You run it on your own machine with your own accounts and keys, and you review and approve every
application yourself. Be honest in what you submit: automa only reorders and drafts from what you give it.

## Roadmap

- [x] Gmail sync: confirmation and rejection emails update the tracker
- [x] In-app browser and Chrome extension autofill for Workday, Handshake and CAPTCHA steps
- [x] Live LinkedIn applicant counts in the ranking
- [ ] One-command installer
- [ ] Role lanes configurable from the app
- [ ] Hosted version for people without a laptop server

## Contributing

Issues and pull requests are welcome. If automa helped you land an interview, a ⭐ helps other students find it.

## License

[MIT](LICENSE)
