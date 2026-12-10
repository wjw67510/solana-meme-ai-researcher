# Optional free-tier AI review

The research workflow can call three independent hosted reviewers. All three are optional; no key is committed to the repository. The configured model IDs must be kept current because providers retire models.

## Providers and default models

| Provider | Default model | Access |
|---|---|---|
| Google Gemini API | `gemini-3.8-flash` | Free tier is available for eligible models; quotas apply. Google states free-tier content may be used to improve products. Only public token/on-chain facts are sent. |
| Groq | `qwen/qwen3.8-27b` | Rate-limited free API access; current account limits apply. Qwen3.8-27B is Apache-2.0 open-weight. Groq also supports the open-weight `openai/gpt-oss-120b` as an optional model override. |
| Cloudflare Workers AI | `@cf/qwen/qwen3.8-27b` | Uses the current Qwen 3.8 27B model ID. Workers AI has a 10,000-Neuron daily free allocation, but actual request capacity depends on model usage and account limits. |

Model names can be overridden with repository Actions variables:
- `GEMINI_REVIEW_MODEL`
- `GROQ_REVIEW_MODEL`
- `CLOUDFLARE_REVIEW_MODEL`

## Enable from GitHub mobile or browser

Open the repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.

Add only the providers you want to enable:
- `GEMINI_API_KEY`
- `GROQ_API_KEY`
- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ACCOUNT_ID`

Cloudflare requires both its API token and account ID. Never paste API keys into chat, source files, issues, or commits. Do not grant more permissions than needed.

## Safety boundary

The models review a compact set of public facts for the final candidate/near-miss list. They do not browse the web, discover tokens, change scores, promote candidates, or bypass any deterministic contract, liquidity, creator, LP, wallet-flow, or trade-activity gate. Invalid model output and provider outages are recorded as unavailable and do not change recommendations.

A model saying `NO_NEW_CONCERN` is not a safety certification. Any AI warning must be checked against the original on-chain/provider evidence. Free-tier quotas and terms can change; monitor provider usage.
