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

## No-cloud local AI (no API key)

A local model is a separate option from the hosted free-tier services above. The repository supports an OpenAI-compatible **local/LAN endpoint** through `LOCAL_LLM_BASE_URL` and `LOCAL_LLM_MODEL`. It sends no cloud API key and rejects public internet hostnames/IPs. The local server must be running on the same device or a private LAN.

### Android options

- **OlliteRT**: Android app that runs models on the phone and exposes a local OpenAI-compatible endpoint. Its project currently documents Android 12+, arm64-v8a, 6 GB RAM minimum (8 GB recommended), and a Gemma 4 E2B example model. This is the closest phone-based alternative to Ollama.
- **OpenWeights**: Android app that runs supported GGUF/ExecuTorch models directly on-device; it is useful for private manual analysis, but it is not automatically a backend for a GitHub-hosted workflow.
- **OfflineLLM**: Android llama.cpp app with zero network permission; it is fully offline, but likewise does not provide a remote endpoint for the cloud workflow.

### Important connection limitation

GitHub-hosted Actions runs on GitHub's cloud machines. They cannot reach a phone's `localhost` or private Wi-Fi address. Therefore, setting `LOCAL_LLM_BASE_URL` in repository Actions will not connect GitHub Actions to your phone. The local reviewer works when the research process itself runs on the same phone/computer as the local runtime, or on a machine on the same private LAN. Do not expose the phone's local model server to the public internet just to bridge this gap.

Example for a research process running on the same device as an OlliteRT-compatible server:

```text
LOCAL_LLM_BASE_URL=http://127.0.0.1:8000/v1
LOCAL_LLM_MODEL=your-downloaded-model-id
```

No `LOCAL_LLM_API_KEY` is required. Local AI remains advisory-only and cannot change recommendation decisions. Larger models may be too slow or exceed phone memory; choose a model the device can actually load.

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
