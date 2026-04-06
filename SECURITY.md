# Security Guide

## Before Making the Repository Public

- Use a new PAT (GitHub token) with minimal scopes.
- Enable GitHub two-factor authentication on your account.
- Add branch protection for `main`:
  - Require pull requests.
  - Require status checks (CI/CD + Secret Scan).
  - Disable force pushes.
  - Require linear history.
- Enable GitHub Advanced Security features available to your plan:
  - Secret scanning.
  - Push protection.
  - Dependabot alerts.

## Secrets Handling

- Never commit `.env`.
- Keep production secrets only in GitHub Actions Secrets and Netlify Environment Variables.
- Required GitHub secrets for deployment:
  - `NETLIFY_AUTH_TOKEN`
  - `NETLIFY_SITE_ID`
  - `API_BASE_URL`
- Rotate any secret immediately if accidentally exposed.

## Runtime Safety

- Keep `FLASK_DEBUG=false` in production.
- Deploy Flask backend on a trusted Python host with HTTPS.
- Set `API_BASE_URL` to the HTTPS backend URL used by the Netlify front end.

## Dependency Safety

- Dependabot is configured to open weekly dependency update PRs.
- Merge security updates quickly after CI passes.
