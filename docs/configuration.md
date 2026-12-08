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
