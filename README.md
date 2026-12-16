# St. Joseph's Sr. Sec. School, Raipur — Public Demo

This is the **public demonstration site only**. It uses fictional sample candidates and four test accounts. It is separate from the official election package and must never be used to collect official votes.

## What's included

- St. Joseph's school crest and warm brown animated theme.
- Head Boy and Head Girl elections.
- House Captain — Boys, House Captain — Girls, House Vice-Captain — Boys, House Vice-Captain — Girls.
- Blue, Green, Yellow and Red Houses.
- Fictional sample nominees and test voters: Class `11-C`, rolls `901` (Blue), `902` (Green), `903` (Yellow), `904` (Red).
- Admin login, demo vote insights, CSV export, open/close voting, candidate management.

## Publish the demo for free with Render

1. Create a GitHub repository named `st-josephs-election-demo`. Keep it separate from the official repository.
2. Upload the contents of this folder (not the containing folder) to the repository. Do **not** upload `.env`, `data.json`, passwords, or a real student list.
3. In Render, choose **New → Blueprint** and connect this demo repository.
4. Render detects `render.yaml`. Review the service and deploy it on the Free plan.
5. After deployment, open the Render service's **Environment** page and reveal/copy the generated `ADMIN_PASSWORD`. Admin ID is `demo-admin`.
6. Open the public `onrender.com` URL and test using one of the four demo accounts above.

The demo's `data.json` is deliberately local and disposable. Render Free services have an ephemeral filesystem and may restart or spin down, so demonstration votes can reset. That is acceptable for a non-official demo. Do not add real student information to this deployment.

## Run locally on Windows

1. Install Python 3.
2. Copy `.env.example` to `.env`.
3. Replace the sample password and hash secret with private random values. Never upload `.env` to GitHub.
4. Double-click `start_windows.bat`.
5. Open `http://localhost:8000`.

## Important

- This is a demo, not the official voting service.
- Keep its admin password private even though the candidate and test voter data are fictional.
- Do not copy demo data into the official election database.
