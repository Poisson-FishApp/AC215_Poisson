// config.js
//
// Where the API service is. Empty: port 9000 of the host this page was opened from (localhost,
// a GCP VM). On Cloud Run, serve.sh rewrites this file at startup from the API_BASE_URL
// environment variable (deploy.sh sets it to api-service's URL).
window.POISSON_API_URL = '';
