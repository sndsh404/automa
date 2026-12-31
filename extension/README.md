# Automa browser extension

The phone's in-app browser, for Chrome / Edge / Brave on a computer.

| Button | What it does |
| --- | --- |
| Fill (Alt+Shift+F) | Fills every field it knows: this application's reviewed draft first, then your saved answers and profile. Green = filled, yellow = needs you. Works inside embedded Greenhouse/Lever iframes. |
| Resume (Alt+Shift+R) | Attaches the tailored PDF for this job, or your master resume for jobs Automa doesn't track. |
| Save answers | Saves what you typed on the page to memory, so the next form fills it. |
| I applied | Marks the job submitted in the tracker. |
| Add job | Puts an untracked posting into your queue (tailored resume + drafted answers). |

It never presses Submit.

## Install

1. Open `chrome://extensions` (or `edge://extensions`) and turn on **Developer mode**.
2. Click **Load unpacked** and pick this `extension` folder.
3. Click the Automa icon, open **Settings**, and paste `AUTOMA_API_TOKEN` from the repo's `.env`.
   - On the laptop: server `http://127.0.0.1:8787`
   - On another computer: the laptop's Tailscale address, e.g. `http://100.x.y.z:8787`

After you edit the code, press the reload icon on the extension card.

## Workday: Fill this Workday step

Automa fills an empty employment section from your master resume. If any entry already contains data,
it leaves the work history alone for you to review. It never deletes entries to match your resume.
The data comes from `GET /profile/history`, which re-reads the master resume each time. Anything it couldn't set is listed
in the popup; check the page before Save and Continue.
