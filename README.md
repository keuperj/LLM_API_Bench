<a href="https://www.llameros.org/"><img src="static/logo.svg" alt="Llameros llama logo" width="96" height="96"></a>

# Llameros API Bench

A local web console for comparing streaming LLM APIs, part of [Llameros](https://www.llameros.org). Python 3.10+; no package installation, build step, chart CDN, or browser extension required.

```sh
python3 server.py
```

Open `http://127.0.0.1:8765` (change with `--port`). Add each provider’s exact model ID, **full chat-completions endpoint URL**, and optional bearer key. Select models and workloads, set repetitions, review the projected API call count, and run. Calls may incur provider charges. Endpoints must accept OpenAI-compatible SSE chat completions with `stream_options.include_usage`. For direct OpenAI models such as `gpt-5-mini`, use `https://api.openai.com/v1/chat/completions` and your OpenAI API key.

Coding and Multi-Agent Coding request at most **2,048 output tokens per call** at every context size. Each planner, implementer and reviewer call has its own 2,048-token limit. Chat and Text Comprehension remain capped at **512 output tokens**. The runner sends the limit as `max_completion_tokens` to direct OpenAI endpoints and `max_tokens` to other providers.

Chat exercises conversational planning; comprehension requires reasoning over a supplied dispatch; coding asks for a function and tests. Multi-agent coding chains a planner, implementer, and reviewer on the **same selected model**, passing the conversation forward. Generated code is never executed. This measures service performance, not answer quality.

Direct OpenAI `gpt-5-mini` requests use minimal reasoning effort so the completion budget is less likely to be spent before visible text arrives. TTFT still measures the first visible text, not reasoning or metadata. The Log distinguishes a token limit reached without text from a stream that ended prematurely.

### Model identity

For a **Llameros or other self-signed HTTPS endpoint**, open **Add/Edit model → Trusted TLS certificate** and select the public server certificate or its issuing CA bundle in PEM format (up to 64 KiB). Obtain it from the server administrator or verify its fingerprint independently before trusting it. Use a URL whose hostname or IP matches the certificate. No private key or client certificate is needed. The upload is saved locally and supplements system trust only for requests made with this model configuration; TLS and hostname checks remain enabled. Leave the file blank on edit to keep it, upload another to replace it, or select **Remove saved certificate** to revert to system trust.

In **Add model**, enter the provider URL, optional bearer key and trusted PEM. **Search models** queries the provider's OpenAI-compatible models list and offers the returned IDs in a dropdown. Use a base URL (such as `https://provider.example/v1`) or full chat-completions URL. If discovery is unsupported, enter the full chat URL and model name manually. **Test model** sends one short streaming request using the draft configuration (provider charges may apply). Neither action saves an endpoint or creates benchmark history; choose **Save model** when ready.

Use the **Clone** icon beside a model endpoint to create an independent entry. Use **Search models** or enter the provider model name manually. **Test model** checks that name with the source endpoint's saved URL, certificate and key; provider charges may apply. Neither action creates a clone or records a benchmark. Enter a new benchmark ID and select **Create model** to save. Credentials stay on the server, and history is not copied.

Choose a unique **Benchmark ID** when adding a model. For example, two configurations can both send `qwen3` as the **Provider model name** but appear as `Qwen · Provider A` and `Qwen · Provider B` throughout the charts and PDF report. The ID stays fixed, including after deletion, so another configuration cannot claim its history. Existing configurations and archived results automatically receive the model name as their ID; a numeric suffix disambiguates duplicates.

### Scheduled benchmarks

Once started, **Run benchmark** becomes **Stop benchmark**, or **Schedule Benchmark** becomes **Stop schedule**. Confirm to cancel the current workload and skip all remaining work, including future scheduled repetitions. Completed workload results stay in history. Waiting schedules wake immediately; a request blocked on network I/O may show **Stopping…** until it returns or times out. New launches stay locked during cancellation. Stopping locally does not guarantee a provider will stop billing for a request it already received.


**Schedule Benchmark** uses the same models, workloads, context sizes and call budget as **Run benchmark**, but spreads the selected repetitions over **Window (hours)** (0.001–168 hours). For example, 4 repetitions over 2 hours schedules one full suite at a random time in each half-hour interval. Each repetition is saved as a separate timestamped run. The server reserves the benchmark slot from scheduling until the last repetition finishes; the progress bar shows completed workloads and the next start even after a page refresh. You may close the tab, but keep the server running. Restarting interrupts pending repetitions rather than replaying paid requests. If a repetition overruns the next target, that run starts as soon as possible within the window; starts that miss the window are marked **Missed**. An already-running suite can finish after the window ends.

### Input context sizes

In **Run setup → Input context sizes**, select one or more sizes for Text Comprehension, Coding and Multi-Agent Coding. **Short** is selected by default and uses the original prompts. **Medium** adds about 16,000 characters of deterministic input and **Long** adds about 64,000. These are character targets, not exact token counts or a change to the model’s configured context window. Larger inputs may exceed a provider’s limit or incur additional charges. The output cap is unchanged.

For comprehension, the model retrieves and reconciles three named dispatches from the beginning, middle and end of a shipment ledger. The coding tasks reference three specific batches in a larger interval fixture. In multi-agent runs the fixture is supplied to the planner and remains in the conversation for the implementer and reviewer. Every model receives identical initial input for a given workload and size; later agent outputs naturally vary.

Chat stays Short regardless of the size selection. All four workloads at all three sizes produce **10 workload results and up to 16 API calls per model per repetition** (repetitions are aggregated into each workload result). Comparisons and history keep each workload/size combination separate; records made before this feature count as Short.

### Workload examples (Short)

The inputs below are the user messages sent by [the benchmark runner](bench.py). The outputs are illustrative replies, not captured responses or answers a model must match.

#### Chat

**Input:** A friend has one afternoon to learn bread baking. Suggest a short plan and ask a follow-up question.

**Example output:** Try flatbread so you can practice mixing, resting, and cooking in one afternoon. Mix the dough first, then let it rest while you clear a space to roll it out. Cook one round in a hot skillet and taste it before rolling the rest: would you prefer a thinner, crisper bread or a thicker, softer one?

#### Text Comprehension

**Input:** Read this dispatch: The north depot shipped 48 crates on Monday. Eight returned damaged. The south depot shipped 30 on Tuesday, all intact. Only undamaged crates earn a $5 credit. Summarize the events and calculate each depot’s credit, citing the relevant figures.

**Example output:** North earns **$200**: 40 of Monday’s 48 crates qualify after subtracting the 8 damaged returns (40 × $5). South earns **$150**: all 30 crates shipped Tuesday arrived intact (30 × $5).

#### Coding

**Input:** Implement a Python function that merges overlapping integer intervals. Include tests for empty input and touching endpoints.

**Example output:** Treat intervals as closed: `(1, 3)` and `(3, 5)` share the endpoint `3`, so they merge.

```python
def merge_intervals(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            left, right = merged[-1]
            merged[-1] = (left, max(right, end))
        else:
            merged.append((start, end))
    return merged


assert merge_intervals([]) == []
assert merge_intervals([(3, 5), (1, 3)]) == [(1, 5)]
```

#### Multi-Agent Coding

The same model receives up to three requests per repetition. Each request includes the previous messages and replies; the reviewer sees the actual implementation, not just the original task.

| Stage | New input message | Example output |
| --- | --- | --- |
| Planner | As planner, outline a solution: Implement a Python function that merges overlapping integer intervals. Include tests for empty input and touching endpoints. | Sort by start, then scan left to right. Extend the last interval when the next start is at or before its end; otherwise append a new interval. Test empty input and a shared endpoint. |
| Implementer | As implementer, write the code and tests using the plan. | The `merge_intervals` function and two assertions shown in **Coding** above. |
| Reviewer | As reviewer, inspect the implementation against the task and suggest corrections. | The `<=` comparison correctly merges touching endpoints. Add `assert merge_intervals([(1, 8), (2, 3), (10, 12)]) == [(1, 8), (10, 12)]` to check that a nested interval does not shrink the result and a disjoint interval stays separate. |

### Dashboard screenshots

These screenshots show the running interface with **synthetic data**, not performance claims about real providers.

**Run setup** — select endpoints and workloads before starting a benchmark.

![Run setup showing two demo models, all four workloads, and the estimated API call count](docs/screenshots/run-setup.png)

**Model comparison** — mean output tokens per second with sample standard deviations across repeated runs.

![Grouped throughput bars for two demo models across chat, comprehension, coding, and multi-agent coding](docs/screenshots/comparison.png)

**Model history** — track how each workload changes over time.

![Historical throughput line chart for one demo model across four workloads](docs/screenshots/history.png)

### Reading results

Select **PDF Report** at the top right of **Results & history**, then choose **Save as PDF** in the browser print dialog. The branded report includes the summary and three workload comparison plots for the selected run filter, followed by all three history metrics for every measured model/endpoint across all saved runs. It is generated locally from the current snapshot without contacting a provider. The report includes endpoint URLs, so review it before sharing.

**Model summary** appears first. Its vertical bars show the mean TTFT, output tokens/s and requests/min for each model and endpoint across the selected runs. Each available workload/context measurement has equal weight; a dash means no data, and `n` is the number of contributing measurements. Each metric uses its own zero-based scale. If models ran different workloads or context sizes, their summary means reflect that mix; use the detailed charts below for like-for-like comparisons.

In **Results & history**, three grouped bar charts compare all four workloads for each saved model name and endpoint. **All benchmark times** gives each available run-level measurement equal weight. Labels show mean, sample standard deviation (n−1, for two or more measurements), and count. Single-run mode shows the individual values. Missing metrics are excluded, not counted as zero; zero RPM from an entirely failed workload is an observed value. Partial runs contribute the measurements they recorded.

Directly below **Model summary**, **Compare models** lets you select two or more measured endpoints, including archived ones. Each metric has a shared scale across workload/context groups, with adjacent bars in the same model order. The run filter applies to both the choices and measurements. Values are means across available runs; `n=0` and a dash indicate missing data, not a measured zero.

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