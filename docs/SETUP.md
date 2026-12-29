<p align="center"><img src="logo.svg" width="96" alt="automa logo"></p>

# Set up automa in 20 minutes

automa runs on **your laptop** (the server that finds jobs and fills forms) and **your phone** (where you swipe and
approve). Nothing runs in anyone else's cloud: your profile, resume and answers stay on your machine.

## What you need

- A laptop (Windows works best; macOS and Linux work too) with **Python 3.11+**, **Node.js 20+** and **Git**
- A phone with **Expo Go** (App Store / Play Store)
- Your resume as a **.docx** file
- Optional, for free AI writing on your own laptop: **[Ollama](https://ollama.com)**, plus a GPU with 8 GB or more
  helps (or use a Gemini / OpenAI key instead, see step 3)

## 1. Get the code

```bash
git clone https://github.com/aamodpaudel/automa.git
cd automa
```

## 2. Start the server

**Windows**
```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
```

**macOS / Linux**
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
```
On macOS / Linux, install [LibreOffice](https://www.libreoffice.org) too: it turns tailored resumes into PDFs.

## 3. Settings (`.env`)

Copy `.env.example` (in the repo root) to `.env` and set at least:

```ini
AUTOMA_API_TOKEN=any-long-random-string   # your phone sends this; make up 30+ characters
AUTOMA_LLM=ollama                          # or: openai (with LLM_BASE_URL / LLM_API_KEY / LLM_MODEL), or none
```

- **Free and local:** install Ollama, then run `ollama pull qwen3:8b`.
- **Free in the cloud:** get a Gemini key from Google AI Studio, then set `AUTOMA_LLM=openai`,
  `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `LLM_API_KEY=<key>` and
  `LLM_MODEL=` a current Gemini Flash model name from AI Studio.

Optional keys add more job sources: `APIFY_TOKEN` (LinkedIn applicant counts, Handshake, YC), `SERPAPI_KEY`
(Google Jobs), `GMAIL_APP_PASSWORD` (the tracker updates itself from your inbox). Each one is explained in `.env.example`.

## 4. Add your resume and run

Put your resume at `resume/resume.docx` (create the `resume` folder in the repo root), then start the server:

```bash
cd backend
.venv/Scripts/python -m uvicorn app.main:app --host 0.0.0.0 --port 8787   # macOS/Linux: .venv/bin/python
```

The first job search starts two minutes after the first launch. Give it about 10 more minutes to fill your deck.

## 5. Connect your phone

```bash
cd mobile
npm install
npx expo start
```

Scan the QR code with Expo Go (iPhone: with the Camera app). In the app, open **Profile → Server** and enter:

- **Server:** `http://<your laptop's IP>:8787`. Find the IP with `ipconfig` (Windows) or `ipconfig getifaddr en0`
  (macOS). The phone and the laptop must be on the same Wi-Fi.
- **Access token:** your `AUTOMA_API_TOKEN`

To use it away from home, install [Tailscale](https://tailscale.com) on both devices and use the laptop's
`100.x.y.z` address instead.

## 6. Make it yours (the step that matters most)

In the **Profile** tab, fill in your name, contact details, school, graduation date and work authorization. Then add
**3-5 stories** to the story bank: a hard bug, a project you're proud of, a team you led. Every paragraph answer
automa drafts comes only from your resume and these stories, so the better they are, the better your drafts.

For the extras (outreach drafts, idea lists, nearby cities), see the fields listed in the README's
[Make it yours](../README.md#make-it-yours) section. They live in `data/profile.json`.

**In a different field than ML?** Change `LINKEDIN_SEARCHES` in `.env` to your own searches (for example
`mechanical engineering intern;product design intern`), and adjust the role lanes in `backend/app/matching.py`
(`pref_rank`).

## 7. Optional: Chrome extension

For Workday and other sites that need you to log in: open `chrome://extensions`, turn on **Developer mode**, click
**Load unpacked**, pick the `extension` folder, and enter the same server and token in its settings.

## Daily use

1. **Swipe** on Matches: ✓ apply, ✕ skip, ★ top priority.
2. Open the **Inbox**: each application is drafted with a tailored resume and every field filled.
3. **Review**, edit anything, tap **Approve & submit**. Nothing is ever submitted without your approval.

## Something wrong?

- **The phone can't connect:** check that the server is running, that both devices are on the same Wi-Fi, and that
  you typed the IP with `:8787`. On Windows, allow Python through the firewall when asked.
- **No paragraph drafts:** check `AUTOMA_LLM` in `.env`, and that Ollama is running (`ollama list`).
- **No matches yet:** the first search can take about 10 minutes. The server log is `data/server.log`.
