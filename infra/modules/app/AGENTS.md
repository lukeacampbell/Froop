# App module

Owner: Graham Cohick, web-app-and-api. Tasks: WEB-T02 (Cognito sign-in), WEB-T03
(API Gateway and the API Lambda), WEB-T04 (CloudFront).

Read `planning/architecture/web-app-and-api/AGENTS.md` first. Follow OPS-I01:
every setting is a variable, and every name the dashboard or the API needs is an
output. This module is called from `infra/envs/dev`, which is shared, so wiring it
in there needs every owner's review. Nothing here is applied by hand: deploys go
through CI only.
