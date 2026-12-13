# Folio on Render

## 1. Run the release locally

Start the same Docker image that Render builds. The staging database and index use dedicated Docker volumes.

```sh
docker compose -p folio-deploy-stage -f compose.staging.yaml up -d --build
python deploy/smoke.py http://127.0.0.1:5185
docker compose -p folio-deploy-stage -f compose.staging.yaml down
```

## 2. Configure the hosted services

1. Put the release on the GitHub branch Render will deploy. Keep environment files and local database contents out of the branch.
2. Create a MongoDB Atlas cluster and a database user with read/write access to `folio_prod`. Allow the Render service's outbound IP ranges in Atlas as soon as the service is created. Use the Atlas connection URL as `MONGODB_URL` in Render.
3. In Render, create a Blueprint from the release branch. The Blueprint targets Singapore, one 2 GB instance, a 2 GB disk, and manual deploys. Enter the MongoDB URL, Groq key, and LangSmith key in Render. The application uses the assigned Render HTTPS URL. Set `FOLIO_APP_URL` in Render when you switch to a custom domain.
4. Add the exact hosted URL followed by `/api/auth/google/callback` to the Google OAuth client's authorized redirect URIs. Set `GOOGLE_OIDC_CLIENT_ID` and `GOOGLE_OIDC_CLIENT_SECRET` in Render. Keep Google test-user access while verifying sign-in.
5. Sign in and import a few public catalog entries via Discover. The deployment starts with its own database and volume. Deploys keep Chroma and its embedding-model cache on `/var/data`.

Hosted Ask AI and catalog imports require sign-in. Discover is the hosted catalog import path. Keep one API process while using embedded Chroma.

## 3. Verify the live release

```sh
python deploy/smoke.py https://your-service.onrender.com
```

Then sign in and check the following in the browser.

- Import a known work through Discover and find it in the library.
- Ask an author question and confirm the catalog citation.
- Ask a story question from the Gutenberg edition of *Pride and Prejudice* and confirm the answer links to the edition.
- Ask about literary Romanticism in Auto mode and confirm the Wikipedia citation.
- Open the scanned Internet Archive edition and advance one page.
- Redeploy, then confirm the imported book, its searchable index, and saved chat are still present.

## 4. Monitor after launch

Point Render at `/api/health/ready`. It checks MongoDB and Chroma. An external uptime monitor can use `/api/health/live` for process availability or `/api/health/ready` for storage readiness. Provider requests run separately from readiness.

Filter Render logs for `qa_result` to see duration, outcome, source count, model calls, token totals, and release. Check metadata-only spans in the `folio-prod` LangSmith project. Track provider errors, timeout rates, latency, and the proportion of insufficient-evidence replies. Compare trends after each release and review genuine answer quality with the source checks above.
