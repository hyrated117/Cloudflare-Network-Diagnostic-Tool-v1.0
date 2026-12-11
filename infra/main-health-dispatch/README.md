# main-health-dispatch

A Cloudflare Worker on a fifteen-minute cron that starts
`.github/workflows/main-health-audit.yml` on `main` with `workflow_dispatch`. GitHub's
`schedule` delivery is best effort and produced fifteen runs in five days, 5.1 to 13 hours
apart; a dispatch starts in seconds. The workflow keeps its own cron as the fallback.

## Deploy

```sh
cd infra/main-health-dispatch
npx wrangler deploy
```

## Token

The Worker needs a GitHub token with `Actions: write` on this repository, stored as the
secret `GITHUB_DISPATCH_TOKEN`. Make a fine-grained personal access token:

1. Open <https://github.com/settings/tokens?type=beta> and select **Generate new token**.
2. Set **Repository access** to **Only select repositories** and choose
   `hyrated117/Cloudflare-Network-Diagnostic-Tool-v1.0`.
3. Set **Permissions** → **Actions** to **Read and write**. GitHub adds **Metadata: Read**.
4. Copy the token and store it in the Worker:

```sh
npx wrangler secret put GITHUB_DISPATCH_TOKEN
```

The token is not in this repository and is not written to it. GitHub shows it once; give
it an expiry you will renew, because an expired token makes every dispatch fail.

## Check

```sh
npx wrangler dev --test-scheduled
curl "http://localhost:8787/__scheduled?cron=*/15+*+*+*+*"
npx wrangler tail
```

The log line `dispatched main-health-audit.yml on main at …` is one run started. The
Actions tab shows it with the `workflow_dispatch` event.
