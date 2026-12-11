# CodeMentor API

Start one Uvicorn worker as described in the [project guide](../README.md). The running service provides the request schemas at /docs.

| Endpoint | Purpose |
| --- | --- |
| GET /api/health | Provider and storage status |
| POST /api/reviews | Review submitted Python source |
| POST /api/reviews/{review_id}/findings/{finding_id}/fixes | Generate a candidate |
| POST /api/fixes/{candidate_id}/verify | Check syntax and static findings |
| POST /api/fixes/{candidate_id}/accept or /reject | Record an explicit decision |
| GET /api/fixes/{candidate_id}/export | Export the accepted code and patch |
| POST /api/github/pr-reviews | Read-only analysis of a GitHub PR URL |
| POST /api/github/webhook | Queue a signed GitHub pull request event |
| GET /api/github/webhook/deliveries/{delivery_id} | Read delivery results using the webhook status bearer token |
| GET /api/github/webhook/deliveries/{delivery_id}/actions | Read action outcomes using the same token |
| GET /api/admin/webhook/deliveries | Inspect recent deliveries as an administrator |
| POST /api/admin/webhook/deliveries/{delivery_id}/retry | Retry eligible failed deliveries before any external action |
| GET /api/verification/capabilities | Inspect available verification and write configuration |

Use the authenticated settings UI for provider consent, repository policy, the GitHub token and webhook secret. Ambiguous write outcomes require manual inspection in GitHub. The SQLite action ledger suppresses duplicate attempts for a reviewed hunk.
