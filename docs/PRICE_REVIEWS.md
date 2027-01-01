# Reviewed AI prices

Prices live in `PROFILE_REVISIONS` in `src/ai_assistant/llm/profiles.py`. Each profile has a list
of price revisions with fixed start and end dates. After the last end date the model is refused
(`UNKNOWN_PRICING`). Nothing extends a price automatically.

## Review of 2026-12-26 (09:52 UTC)

New revisions run from 2027-01-01T00:00Z to 2027-03-26T00:00Z. USD per 1M tokens, Standard tier.
"Cache write" is the total write price; the code stores the part above the input price.

| Model | Period | Input | Cached | Cache write | Output | Above 272K input: input / cached / write / output |
| --- | --- | --- | --- | --- | --- | --- |
| deepseek-flash (peak) | old and new | 0.30 | 0.006 | none | 1.20 | none |
| gpt-6-luna | old and new | 0.10 | 0.01 | 0.125 | 0.50 | 0.20 / 0.02 / 0.25 / 0.75 |
| gemini-3.5-flash-lite | old and new | 0.30 | 0.03 | none | 2.50 | none |
| gpt-6.1-terra | old | 1.00 | 0.025 | 1.25 | 5.00 | 2.00 / 0.05 / 2.50 / 7.50 |
| gpt-6.1-terra | new | 1.00 | **0.05** | 1.25 | 5.00 | 2.00 / **0.10** / 2.50 / 7.50 |
| gemini-3.8-flash | old | 0.75 | 0.075 | none | 3.75 | none |
| gemini-3.8-flash | new | **1.50** | **0.15** | none | **7.50** | none |
| gemini-4-hydrogen | old, and new until 2027-01-12 | 1.50 | 0.075 | none | 7.50 | none |
| gemini-4-hydrogen | from 2027-01-12 | 1.50 | 0.075 | **1.875** | 7.50 | none |
| deepseek-v4-pro (peak, not enabled) | old and new | 1.32 | 0.044 | none | 3.96 | none |

Sources, all read on 2026-12-26. All seven models are still offered.

- OpenAI: <https://developers.openai.com/api/docs/pricing>. Cache writes use the default 30-minute
  price. The 12-hour price is higher and needs a request option that this app does not send.
- Google: <https://aistudio.google.com/docs/pricing> (the old `ai.google.dev` address redirects
  there) and <https://aistudio.google.com/docs/caching>.
- DeepSeek: <https://api-docs.deepseek.com/quick_start/pricing>. The peak price is used at all hours,
  so costs can be recorded too high but not too low.

Google does not state a time zone for its dates. The new prices start at 00:00 UTC, which is earlier
than midnight in the United States, so the higher price is never applied late.

## How it behaves

- Profile keys such as `openai-gpt-6-luna-standard-2026-12` are names, not price periods. They did
  not change.
- Callers pass the time to `get_live_chat_profile` and `get_reviewed_profile`.
- At start, Studio stores the current and future prices of the configured chat models. A changeover
  needs no restart.
- A chat or synthesis consent, or a coding approval, is valid only for the price it was given for.
- A coding run that is active at a changeover stops at its next request. Nothing is sent at an
  expired price.
- Studio shows a warning from 14 days before the last reviewed price of a configured model ends.

## Next review (before 2027-03-26)

Read the official pages, then add one entry per profile to `PROFILE_REVISIONS` with a new rate ID,
starting exactly at the previous end date. Never edit an existing entry: past costs refer to it.
