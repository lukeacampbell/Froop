# Dashboard (web-app-and-api)

The Froop dashboard: React and TypeScript, built with Vite (WEB-014).
Owner: Graham Cohick. It calls the API in `services/api/` (WEB-I01).

## What's built

WEB-T11, the shell and sign-in:

- Sign-in through the Cognito hosted UI with `oidc-client-ts`: the authorization
  code flow with PKCE. Tokens are kept in `sessionStorage` and never put in a URL.
- An API client that sends the access token with every request, and sends the
  student back to sign in on a 401.
- `GET /me` on every load, before any screen is shown.
- The five screens of WEB-009 on hash routes (`#/matches`, `#/matches/{postingKey}`,
  `#/resume`, `#/sources`, `#/settings`), with no router library. Each screen is
  a placeholder until its own task (WEB-T12 to WEB-T15).

## Commands

Run these in `web/`, with Node 22 or later:

```sh
npm ci
npm test            # unit tests (Vitest, jsdom, React Testing Library)
npm run typecheck
npm run lint        # ESLint; any warning fails
npm run build       # needs the four settings below
npm run dev         # http://localhost:5173
```

## Served version

Every build writes `dist/version.json`, `{"commit": ...}`, from `GITHUB_SHA` (or
`"local"`). After a deploy, `node scripts/served-version.mjs <dashboard URL> <commit>`
reads it back through CloudFront and fails unless it names that commit (WEB-T16
criterion 3). It retries for about five minutes while the invalidation spreads.

## Settings

Every environment-specific value comes from build settings (see `.env.example`).
For local development, copy `.env.example` to `.env.local` and fill it in. In CI
the values come from Terraform outputs (OPS-012). None of them is a secret.

## API types

`src/api-types.gen.ts` is generated from the API's OpenAPI schema and is never
edited by hand. After changing the API, regenerate it and commit the result:

```sh
npm run generate:types
```

That needs the API's Python environment at `services/api/.venv` (or set
`FROOP_API_PYTHON`). TypeScript is pinned to version 5 because
`openapi-typescript` 7 doesn't run on TypeScript 7.
