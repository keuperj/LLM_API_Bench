<a href="https://www.llameros.org/"><img src="static/logo.svg" alt="Llameros llama logo" width="96" height="96"></a>

# Llameros API Bench

A local web console for comparing streaming LLM APIs, part of [Llameros](https://www.llameros.org). Python 3.10+; no package installation, build step, chart CDN, or browser extension required.

```sh
python3 server.py
```

Open `http://127.0.0.1:8765` (change with `--port`). Add each provider’s exact model ID, **full chat-completions endpoint URL**, and optional bearer key. Select models and workloads, set repetitions, review the projected API call count, and run. Calls may incur provider charges. Endpoints must accept OpenAI-compatible SSE chat completions with `stream_options.include_usage`. For direct OpenAI models such as `gpt-5-mini`, use `https://api.openai.com/v1/chat/completions` and your OpenAI API key. The runner sends `max_completion_tokens: 512` to that host; other providers retain `max_tokens: 512`.

Chat exercises conversational planning; comprehension requires reasoning over a supplied dispatch; coding asks for a function and tests. Multi-agent coding chains a planner, implementer, and reviewer on the **same selected model**, passing the conversation forward. Generated code is never executed. This measures service performance, not answer quality.

Direct OpenAI `gpt-5-mini` requests use minimal reasoning effort so the 512-token completion budget is less likely to be spent before visible text arrives. TTFT still measures the first visible text, not reasoning or metadata. The Log distinguishes a token limit reached without text from a stream that ended prematurely.

### Dashboard screenshots

These screenshots show the running interface with **synthetic data**, not performance claims about real providers.

**Run setup** — select endpoints and workloads before starting a benchmark.

![Run setup showing two demo models, all four workloads, and the estimated API call count](docs/screenshots/run-setup.png)

**Model comparison** — mean output tokens per second with sample standard deviations across repeated runs.

![Grouped throughput bars for two demo models across chat, comprehension, coding, and multi-agent coding](docs/screenshots/comparison.png)

**Model history** — track how each workload changes over time.

![Historical throughput line chart for one demo model across four workloads](docs/screenshots/history.png)

### Reading results

In **Results & history**, three grouped bar charts compare all four workloads for each saved model name and endpoint. **All benchmark times** gives each available run-level measurement equal weight. Labels show mean, sample standard deviation (n−1, for two or more measurements), and count. Single-run mode shows the individual values. Missing metrics are excluded, not counted as zero; zero RPM from an entirely failed workload is an observed value. Partial runs contribute the measurements they recorded.

Under **Model history**, select a model/endpoint and a metric to plot all workloads against their recorded workload start times, regardless of the comparison run filter. Hover over points for exact local timestamps, values and run IDs. Archived models remain selectable even after deletion. Raw values and failures remain available under **Individual run measurements** and **Log**.

- **TTFT (ms):** mean request-to-first-visible-text delay for successful requests; metadata-only chunks do not count.
- **Output tokens/s:** sum of provider-reported completion tokens divided by aggregate end-to-end request time for successful calls with usage. This includes first-token wait; it is not decode-only speed. A dash means no usable measurement.
- **Requests/min:** successful API calls divided by elapsed workload minutes, including failed attempts. Calls are sequential, with no automatic retries; this measures observed single-client throughput, not maximum concurrency or a provider quota. Each multi-agent stage is a separate call. A failed stage skips dependent stages in that repetition.

### Storage and operation

Open **Log**, then select a run to inspect its timestamped workload and request events. New runs record repetition, agent stage, timings, and diagnostic errors without logging keys, prompts, headers, or response bodies. The log updates during active runs. Runs from before logging was introduced show their saved workload summaries instead; more detailed errors cannot be recovered retroactively.

The app binds only to loopback and is intended for one trusted local user. Run one instance per database. Models, bearer keys and results are stored in `.bench/history.sqlite3` beside the server; keys are **not encrypted at rest**. New database files are owner-only. Protect this directory and its backups; do not expose the app through a public proxy. Use HTTPS for remote providers and enter keys only in the key field. Endpoint URLs are retained in historical results. Raw outputs and provider error bodies are not stored. Removing a model preserves its history. Restarting marks unfinished runs interrupted and preserves completed workload results.

### Verification

`python3 -m unittest -v` runs an HTTP integration test with temporary SQLite storage and a local streaming fixture; no paid API or credentials needed. `node --check static/app.js` optionally checks browser script syntax.

The dashboard uses the parent project's forest-green and lime palette and original llama logo. The upstream logo license is included in `static/LOGO-LICENSE.txt`.

---

[Llameros on GitHub](https://github.com/keuperj/Llameros) · [Part of the LLM-Praxis Research Project](https://www.llm-praxis.de/) · [Developed by Keuper-Labs](https://www.keuper-labs.org/)

**Supported by**

<img src="static/bmftr.png" alt="Federal Ministry of Research, Technology and Space" height="100"> <img src="static/forschung-an-haw.png" alt="Forschung an HAW" height="100">

[Llameros · Manage locally. Share securely.](https://www.llameros.org/) · [MIT licensed (parent project)](https://github.com/keuperj/Llameros/blob/HEAD/LICENSE)