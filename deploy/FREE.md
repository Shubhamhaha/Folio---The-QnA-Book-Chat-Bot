# Folio on Render Free

Use the **Free** Docker Web Service with the existing free Atlas cluster. Folio serves the React frontend and API together from one HTTPS origin. This release runs a quantized MiniLM export in ONNX Runtime and stores its library vectors in Atlas. The local default still uses Chroma.

## Configure the web service

1. In Render, select **New → Web Service → Public Git Repository**. Select the Folio repository, the `deploy/folio-render-free` branch, Docker, and `Dockerfile.free` as the Dockerfile path. Keep the root directory at the repository root. Choose Singapore if available and verify that instance type is **Free ($0/month)**. Disable automatic deploys. Set the health check to `/api/health/ready`.
2. Set the variables below in the Render dashboard. Use the SRV connection string for `folio_app` from Atlas. Set the database to `folio_prod` and enter credentials as Render secrets.

   | Variable | Value |
   | --- | --- |
   | `FOLIO_PRODUCTION` | `true` |
   | `DATABASE_NAME` | `folio_prod` |
   | `MONGODB_URL` | Atlas driver connection string |
   | `LLM_PROVIDER` | `groq` |
   | `FOLIO_LLM_STRICT_PROVIDER` | `true` |
   | `GROQ_API_KEY` | Groq secret |
   | `FOLIO_LANGSMITH_TRACING` | `true` |
   | `LANGSMITH_PROJECT` | `folio-prod` |
   | `LANGSMITH_API_KEY` | LangSmith secret |

3. Once Render assigns the service, open **Connect → Outbound** and add its displayed CIDRs to the Atlas IP access list. The first deploy may wait for Atlas connectivity. If necessary, deploy again after Atlas shows the entries as active.
4. Folio creates the `folio_minilm_chunks` collection and the `folio_minilm_vectors` search index at startup. Atlas builds the index asynchronously. Wait for the readiness endpoint to return `atlas_vector_search: ok`.
5. Add `https://<service>.onrender.com/api/auth/google/callback` to the Google OAuth client's redirect URIs. Set `GOOGLE_OIDC_CLIENT_ID` and `GOOGLE_OIDC_CLIENT_SECRET` in Render.

## Verify the hosted app

Run `python deploy/smoke.py https://<service>.onrender.com` and follow the browser verification in [the deployment guide](README.md). Start with a few catalog imports. The hosted database starts with its own catalog. Import books through Discover to populate the Atlas index.

Free services cold-start after idle periods. Atlas holds catalog records, accounts, history, and vectors across app restarts. Keep one web worker with the free memory allocation. Check the `qa_result` logs and the metadata-only `folio-prod` LangSmith traces after testing search, a book-scoped answer, and an edition summary.
