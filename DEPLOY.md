# Deploy PlanProof for free

Local stack, one command after copying the env file:

```bash
make setup
make up
```

That builds the API and the web UI. The UI is at `http://localhost:3000` and the API is at `http://localhost:8000`. Leave model keys empty to run the bundled payments demo. The hosted path below is separate, and it is not described as already live.

This is the path that replaces the offline Google Cloud deployment. You sign in and click. No service in this path has to stay on a credit card to exist, and the site people open does not sleep.

## Why the old deployment is offline

The September 2026 production topology (Cloud Run in `asia-south1`, Cloud Tasks, Cloud Scheduler, Secret Manager, and a Cloud NAT egress IP for MongoDB Atlas) cannot stay up without a billed Google Cloud project.

- Cloud NAT was left running after the "zero-idle" change. NAT is an hourly charge, not part of the Cloud Run free tier. The production-readiness note says that baseline (NAT, Scheduler, Tasks, Artifact Registry) "continues to operate within standard GCP billing tiers."
- The API refuses to boot in production unless `MONGODB_URI`, `SESSION_SECRET`, a GitHub App private key, and the Cloud Tasks invoker settings are all present (`apps/api/app/core/config.py`).
- Model calls go to OpenRouter and AIMLAPI, which are prepaid balances. There was no free-model chain and no recorded demo fallback.
- The README has said the deployment is offline since 10 October 2026. The last recorded live run in this repo is 24 September 2026. A GCP project whose trial credit or billing account stops does not scale to zero. It is disabled, which is what "offline" means here.
- `next.config` used to rewrite the UI at a Cloud Run hostname from that project. That hostname does not answer.

`docs/DEPLOYMENT_GCP.md` is kept as history. Do not follow it for this portfolio deploy.

## What you will run

| Piece | Where | Why this one | What it does not do |
| :--- | :--- | :--- | :--- |
| Website | [Vercel Hobby](https://vercel.com) | Next.js 16, no sleep, no credit card on the Hobby plan | Not for commercial use. 100 GB bandwidth / month on Hobby. |
| API | [Render Free web service](https://render.com/docs/free) | Runs the existing Docker image as a normal process, so an inline verification can finish after the HTTP response. No paid plan is required for the Free instance. | Spins down after 15 minutes without a request. Wakes in about a minute. 750 instance hours per workspace per month. |
| Database | [MongoDB Atlas M0](https://www.mongodb.com/cloud/atlas/register) | The API is written for MongoDB. M0 is free and does not need a credit card. | 512 MB storage, shared CPU. Enough for a demo, not a product with many users. |
| Model | OpenRouter, then AIMLAPI, then Gemini, Groq, OpenAI, or Anthropic | The API speaks the OpenAI chat API for every provider except Anthropic, which uses the Messages API. `PLANPROOF_PROVIDER_CHAIN` sets the order. | Quotas change. When every key is missing or every call fails, only the bundled payments demo still runs. |

A GitHub Actions ping to keep Render awake is **not** included. Render's free tier is defined as spinning down after 15 idle minutes, and they do not offer a supported keep-awake switch on that instance. One always-on instance would also use almost the entire 750-hour monthly grant. The page recruiters open is the Vercel site, which stays up. The first API call after a nap shows a clear "waking up" error and works on the next try.

## What you need to create

1. A [MongoDB Atlas](https://www.mongodb.com/cloud/atlas/register) account.
2. A [Render](https://render.com) account.
3. A [Vercel](https://vercel.com/signup) account (Hobby, GitHub login).
4. Optional, for live model calls: a [Google AI Studio](https://aistudio.google.com/apikey) key. Groq and OpenRouter are optional fallbacks.
5. This GitHub repo. The buttons below deploy from `https://github.com/NikhilRaikwar/PlanProof`.

You do not need a GitHub App, a GCP project, or Redis.

## 1. MongoDB Atlas (free)

1. Create a project and a **M0** cluster. Pick a region close to Render (Frankfurt or Washington).
2. Database Access → Add user. Username and password for this project only. Save the password.
3. Network Access → Add IP Address → **Allow access from anywhere** (`0.0.0.0/0`).
   Atlas M0 has no VPC peering. The Render free instance has no stable egress IP, so a tight allowlist is not available on this tier. The database user should have access only to this cluster, and the URI stays in Render, not in the browser.
4. Connect → Drivers → copy the `mongodb+srv://` URI. Replace `<password>` with the user password. If the password has `@`, `:`, or `/`, URL-encode it.
5. You will paste that URI into Render as `MONGODB_URI`. Database name: `planproof`.

## 2. API on Render

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/NikhilRaikwar/PlanProof)

1. Click the button (or New → Blueprint → this repo). Render reads `render.yaml`.
2. When it asks, set:
   - `MONGODB_URI` — the Atlas URI from step 1.
   - `SESSION_SECRET` — 32+ random bytes. On your machine: `openssl rand -hex 32`.
   - `PLANPROOF_WEB_ORIGINS` — put `https://planproof.vercel.app` for now if you have not created the Vercel project yet. You will replace it in step 4 with the real origin. No trailing slash. Several origins are comma-separated.
3. Instance type: **Free**.
4. Wait until the service is live. Open `https://<your-service>.onrender.com/health/live`. You want `{"status":"ok"}`.
5. Open `https://<your-service>.onrender.com/health/ready`. The first time can take a minute if the instance was asleep. You want `"mongo":"ok"` and `"queue":"inline"`.
6. Copy the `https://<your-service>.onrender.com` origin. No trailing slash. That is the API URL.

Optional model keys (Dashboard → the service → Environment). Leave them empty to run the bundled demo only.

| Variable | Where the key comes from | Free-tier note |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com/apikey) | No credit card. The console shows the current quota. Default model `gemini-2.5-flash`. |
| `GROQ_API_KEY` | [Groq console](https://console.groq.com/keys) | No credit card. Used only if Gemini is missing or fails. |
| `OPENROUTER_API_KEY` | [OpenRouter keys](https://openrouter.ai/keys) | Primary. Default model is `google/gemini-2.5-flash` (low cost, structured JSON). Set `OPENROUTER_PRIMARY_MODEL` to a `:free` model if the key has no balance. |
| `AIMLAPI_API_KEY` | [AIMLAPI](https://aimlapi.com/) | Fallback only, after OpenRouter fails. Default model `gpt-4o-mini`. |

After adding a key, save. Render restarts the service. You do not rebuild the image for env changes.

## 3. Website on Vercel

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https://github.com/NikhilRaikwar/PlanProof&env=NEXT_PUBLIC_PLANPROOF_API_URL&envDescription=Render%20API%20origin%2C%20no%20trailing%20slash&project-name=planproof&repository-name=planproof)

1. Click the button. Import the GitHub repo. Framework preset: Next.js.
2. Environment variable, available to Production and Preview:
   - `NEXT_PUBLIC_PLANPROOF_API_URL` = the Render origin from step 2, no trailing slash.
3. Deploy. The browser calls Render directly so a cold start is not cut off by a short Vercel proxy timeout.
4. Copy the site origin, for example `https://planproof.vercel.app` or the `*.vercel.app` name Vercel assigned. No trailing slash.

## 4. Let the API accept the site

1. Render → planproof-api → Environment.
2. Set `PLANPROOF_WEB_ORIGINS` to that exact Vercel origin. Example: `https://planproof-abc123.vercel.app`.
3. Add `http://localhost:3000` as well if you want local UI against the hosted API: `https://planproof-abc123.vercel.app,http://localhost:3000`.
4. Save and wait for the restart.
5. If you change `NEXT_PUBLIC_PLANPROOF_API_URL` later, redeploy the Vercel project. That value is baked in at build time.

## 5. Check that it works

1. Open the Vercel URL. The landing page loads even if Render is asleep.
2. Click **Try the bundled demo**.
   - If the API was asleep, the button says it is waking up. Wait about a minute and click again.
   - You should land on **Verify an engineering plan** with the payments-platform plan filled in and a READY snapshot selected.
3. Submit the plan. The run page should move off `QUEUED` without a model key. The bundled plan replays a recorded claim list and then runs the real repository tools. Expect a provider line of `demo-replay`, a disproved schema or ledger claim, and a human question. That is a demo of the gate, not an evaluation score.
4. `GET /health/ready` on the API shows `model_providers`. An empty list means no live key is set. The demo still runs.

## Limits that will bite

- **Render sleep.** 15 minutes idle. First request returns a connection error from the browser until the process is up. The landing page stays on Vercel the whole time.
- **Render hours.** 750 free instance hours per workspace per calendar month. A service that is asleep does not consume them. If you use the hours up, Render suspends free services until next month.
- **Render request while asleep.** The platform shows its own loading page to browsers that hit the service directly. The PlanProof button catches a failed fetch and tells you to retry.
- **Atlas M0.** 512 MB. Demo sessions and runs accumulate. Delete old `demo-*` data from the Atlas UI if the cluster fills.
- **Atlas network.** `0.0.0.0/0` is required on this tier. The database password is the real control. Do not reuse it anywhere else.
- **Model quotas.** Gemini, Groq, and OpenRouter free tiers throttle or return 429. Identical prompts are cached in Mongo for 7 days (`model_response_cache`). The bundled payments plan does not need a key.
- **Other plans without a key.** They fail with `No model provider is configured` or `Every configured model provider failed`. The run is marked `FAILED`. Nothing is invented.
- **One active run per account, 3 runs per day, 10 per month, 30 per day globally.** Those are the defaults in `.env.example`. Change them in Render if you want a tighter public demo.
- **Vercel Hobby** is personal/non-commercial. Fine for a job-search portfolio. It is the wrong plan if this becomes a paid product.
- **GitHub App installs** are off until you set `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_APP_SLUG`, and the OAuth client. The demo does not need them.

## Local demo (same code path)

```bash
cp .env.example .env
# Set SESSION_SECRET to any 32+ character string. Leave the model keys empty.

docker compose up --build
```

UI: `http://localhost:3000`. API: `http://localhost:8000`. Health: `http://localhost:8000/health/ready`.

Without Docker:

```bash
# MongoDB listening on localhost:27017
cd apps/api
uv sync --all-groups
export MONGODB_URI=mongodb://127.0.0.1:27017 PLANPROOF_DEMO_MODE=true
export PLANPROOF_EXECUTION_MODE=inline SESSION_SECRET=local-dev-session-secret-32chars
uv run uvicorn app.main:app --reload --port 8000
```

```bash
npm ci
npm run dev
```

## If a signup screen asks for a card

- **Vercel Hobby** and **Atlas M0** do not need one.
- **Render Free** is documented as a free instance ([Render free docs](https://render.com/docs/free)). If the form asks for a card, pick the Free instance and do not add a paid instance. A card on file can bill you if you later pick a paid plan.
- **Google AI Studio** API keys for the free tier do not need a card. Turning on paid billing in Google Cloud is a different product. Do not do that for this deploy.
- The old GCP project is not required. Attaching a billing account and redeploying Cloud Run brings back the fixed NAT and Cloud Tasks cost unless you delete that network. This blueprint does not create it.
