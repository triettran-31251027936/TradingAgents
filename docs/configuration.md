# Configuration

Settings and data live in `~/.tauric/tradingagents/`, the configuration directory:

| Where                | What                                                                          |
| -------------------- | ----------------------------------------------------------------------------- |
| `config.json`        | the model, reasoning, provider settings, limits and sync                      |
| `credentials.json`   | stored keys, readable only by you                                             |
| `chatgpt-auth.json`  | a ChatGPT sign-in, readable only by you                                       |
| `history.jsonl`      | the last questions asked in the terminal                                      |
| `agents/`, `skills/` | your own agents and skills (see [usage](usage.md#your-own-agents-and-skills)) |
| `sessions/`          | sessions                                                                      |
| `memory/`            | notes and recorded decisions                                                  |

The update check's state is kept there too. `TRADINGAGENTS_HOME`, an absolute path, moves the whole directory. Skills shared between agent clients, in `~/.agents/skills/`, are read from there wherever the directory is.

A complete `config.json`:

```json
{
  "model": "anthropic/claude-sonnet-5-5",
  "reasoning": "high",
  "providers": {
    "openai-compatible": {
      "baseURL": "https://your-server/v1",
      "contextWindow": 131072
    }
  },
  "limits": { "question": { "time": "20m" } },
  "sync": "on"
}
```

### Vietnam desktop snapshots

`TRADINGAGENTS_VN_SNAPSHOT` points to the Trading Agents desktop's `quantitative.json` for a headless
question (`-p`). The question uses the snapshot date and local source. Use the explicit `BID.VN` symbol
or the matching exchange-qualified symbol. Quotes are archived closing prices. Price history includes
the retained VN-Index benchmark when present. Statements include the Vietnamese provider's date of
publication and units. Cash flow periods are shown as reported.

Sessions and memory for this mode stay under the file's SHA-256 in `vietnam-snapshots/` inside the
TradingAgents directory. Use the same file for `--resume` or `--continue`. Tauric session sync is
disabled for these turns. This mode currently serves quotes, daily history, issuer profiles and their
verified closing-date valuation multiples, plus income, balance and cash-flow statements. The
`ownership` tool also serves verified BID public-disclosure samples from BIDV, VSDC and CafeF.
It reports the observation window and governance cutoff. An empty sample leaves activity outside
those disclosures unknown. The `news` tool serves the retained ticker-specific headlines and
excerpts, with the feed window and pagination status. Full articles, publisher classifications, and
estimates are reported as unavailable.

The `macro_series` tool reads retained Vietnamese macro series such as `vn.cpi_yoy` and
`vn.real_gdp`. Its results distinguish official dated releases from series retained in the
archive without original release timestamps.

### Local Codex CLI for the desktop fork

Select `--model codex-cli/<model>` for a local run. The CLI uses the existing Codex sign-in. Set
`TRADINGAGENTS_CODEX_PYTHON` to the absolute path of the desktop engine's Python executable and
`TRADINGAGENTS_CODEX_WORKER` to its `desktop/native_codex.py`. Use `--reasoning low`, `medium`,
`high`, `xhigh`, `max`, or leave the provider default. Set `providers.codex-cli.contextWindow`
in `config.json` to a value supported by the selected model. The BID smoke run used a budget of
131,072 context tokens. The route records token counts when available.
It does not support API sampling parameters or a provider-enforced output-token cap.

### Codex–DeepSeek specialists

For a headless question, set `TRADINGAGENTS_TEAM` to the path of a local JSON profile. Select the
main model with `--model codex-cli/<model>`. Save the DeepSeek credential through the existing
credential command or environment variable. The team profile contains model names and limits.

```json
{
  "agents": {
    "equity": { "model": "deepseek/deepseek-flash", "reasoning": "none" },
    "risk": { "model": "deepseek/deepseek-flash", "reasoning": "none" },
    "macro": { "model": "codex-cli/gpt-6.1-sol", "reasoning": "low" },
    "quant": { "model": "codex-cli/gpt-6.1-sol", "reasoning": "low" }
  },
  "deepseek": { "maxRequests": 6, "maxOutputTokens": 2048 }
}
```

The main agent delegates through the native `run_agent` tool. Its specialists can read cited
records passed with their briefs. DeepSeek specialists share the request limit for each question.
Each specialist gets a share of that request limit. Its last request has tools disabled so it can
report using the evidence it already read. Failed requests count against the limit.
Use `none` to reserve the output cap for tool calls and
reports instead of private reasoning tokens. The output cap applies to each DeepSeek request and
does not set a dollar budget. Run events identify the provider and model actually selected for
each role.

With `TRADINGAGENTS_VN_SNAPSHOT`, built-in specialists can work with the tools that have archived
data. Their prompts list the unavailable tools. A role name in the profile identifies a research
discipline and does not imply data coverage. Sessions using a team profile stay local and are
scoped to that profile.

| Environment variable                                                                              | Sets                                                                               |
| ------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `TRADINGAGENTS_MODEL`                                                                             | the model, as `provider/id` (or the server's model, with `TRADINGAGENTS_BASE_URL`) |
| `TRADINGAGENTS_BASE_URL`                                                                          | an OpenAI-compatible server's address                                              |
| `TRADINGAGENTS_MODEL_API_KEY`                                                                     | that server's key                                                                  |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY` | a provider's key (see [models](models.md))                                         |
| `TAURIC_API_KEY`                                                                                  | the Tauric API key                                                                 |
| `TRADINGAGENTS_SYNC`                                                                              | `on` or `off`, over the setting in `config.json`                                   |
| `TRADINGAGENTS_HOME`                                                                              | one directory for configuration and data                                           |
| `TRADINGAGENTS_NO_UPDATE_CHECK`                                                                   | any non-empty value turns off the check for a newer release                        |

Settings come from the command line first, then the environment, then `config.json`.
