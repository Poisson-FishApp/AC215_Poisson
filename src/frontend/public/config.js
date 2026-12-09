// config.js
//
// Where the API service is. Empty: port 9000 of the host this page was opened from (localhost,
// a GCP VM). On Cloud Run, serve.sh rewrites this file at startup from the API_BASE_URL
// environment variable (deploy.sh sets it to api-service's URL). Loaded as a plain script by
// index.html, so it can change without rebuilding the app.
window.POISSON_API_URL = '';
// The Google OAuth client ID for "Sign in with Google". Empty: sign-in is off (docker compose, CI).
// serve.sh sets it from GOOGLE_CLIENT_ID on Cloud Run; api-service checks tokens for the same ID.
window.POISSON_GOOGLE_CLIENT_ID = '';
