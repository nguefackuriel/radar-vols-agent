# Radar Vols: open source AI agent

Every day, this agent finds **round-trip flights well below their usual price** from Montreal (YUL)
and nearby airports (Quebec City, Ottawa, Burlington, Plattsburgh), and **hotel deals in 25 cities
across Canada**. The results feed the public page
[nguefackuriel.github.io/radar-vols-montreal](https://nguefackuriel.github.io/radar-vols-montreal/).

It runs on **one server with a 48 GB GPU**, with an open-weight model (**Qwen3.8-27B**, Apache 2.0
license). Two ways to serve the model, with the same calls on the agent side:

- **Ollama**, no Docker, 4-bit model (about 18 GB): works on any NVIDIA GPU, including Turing
  cards such as the Quadro RTX 8000, and inside a Jupyter container;
- **vLLM** with Docker Compose, FP8 model (about 30 GB): for Ampere GPUs or newer.

No paid API: 0 $ in tokens, however many runs.

## What this project shows

| Skill | Where |
|---|---|
| Agent orchestration as a state graph (LangGraph) | `radar/graph.py` |
| Tool-calling agent (ReAct) with guardrails: allowed domains only, every fact checked by code, errors sent back to the model so it can fix them | `radar/signals.py` |
| Context management: pages already read are removed from the context (compaction) to fit in 32k tokens | `radar/llm.py` |
| Schema-constrained JSON output (`json_schema`) + Pydantic validation + a fix-it loop | `radar/geo.py`, `radar/llm.py` |
| Self-healing extraction: if Google changes its layout, the model reads the page and each row is checked against the text | `radar/flights.py` |
| Clear split between judgment and numbers: the model never produces a price; every published number is read on Google | `radar/rules.py` |
| Evaluation in production ("shadow mode") against the original agent, with a daily report | `radar/compare.py`, `reports/` |
| Observability: every model call is logged (time, tokens) | `radar/store.py` |
| Repeatable deployment, with or without Docker; shared GPU freed after each run | `scripts/`, `docker-compose.yml` |

## How it works

```mermaid
flowchart LR
  subgraph GPU["GPU server, 48 GB"]
    V["Ollama or vLLM<br/>Qwen3.8-27B"]
  end
  subgraph A["Agent (LangGraph)"]
    S[sync] --> F[scan_flights<br/>Explorer x28] --> G[read_signals<br/>tool-calling agent] --> SF[select_flights<br/>city to airport] --> VF[verify_flights]
    VF --> H[scan_hotels<br/>25 cities] --> SH[select_hotels] --> VH[verify_hotels] --> U[update_db] --> P[publish] --> N[notify] --> R[report]
  end
  G -. tool calls .-> V
  SF -. constrained JSON .-> V
  F -. repair .-> V
  F & VF & H & VH --> B["Chromium (Playwright, Xvfb)<br/>Google Flights / Hotels"]
  G --> W["YULdeals, YOWdeals, Flytrippers"]
  P --> GH["data.json to GitHub Pages"]
  N --> M["emails (live mode)"]
```

**What the model does** (judgment): read the deal sites and turn them into leads that can be
checked, match a city shown by Google ("Archipel de Santorin") with the right airport (JTR), and
repair a broken extraction.

**What the code does** (exactness): the same JavaScript extractors as the original agent to read
Google, the same Google Flights link encoder, and the same rules to pick, confirm ("actuellement
bas" and at least 15 % off for a flight, 20 % for a hotel), expire and cap deals.

Google is read in French (`hl=fr`), and the emails and the public page are in French, so some
strings in the code are in French on purpose.

## Same results as the original agent

The rules are copied one by one (`radar/config.py` holds them all). The tests check that:

- the Google Flights links are **identical** to those of the 123 published flights;
- the hotel calendar (which Friday for each city) gives **all** the dates used by production
  over the last 6 days;
- country and region, found from the IATA code, match the published ones for every flight;
- the `data.json` export is **byte for byte** the production one, from the same data;
- the state published by production does not change when our expiry and variety rules run on it;
- the four JavaScript extractors run in a real Chromium and give the expected formats.

Two runs can never match byte for byte: Google prices move from one minute to the next, and the
original agent has some freedom when it picks candidates. That is why the gap is measured every
day in **shadow mode**: both agents start from the same state at 8:23, the open source agent sends
nothing, and a report compares new deals and expired deals, then checks each difference again.
We switch when the reports show that both agents find the same deals.

## Setup

Start with the server check (read only):

```bash
git clone https://github.com/nguefackuriel/radar-vols-agent.git
cd radar-vols-agent
bash scripts/check-server.sh        # system, sudo, GPU, containers, disk, network
```

### Option A: no Docker (Jupyter server, Turing GPU), with Ollama

For a terminal that already runs inside a container (JupyterHub, user `jovyan`), or a Turing card
(Quadro RTX 8000, RTX 6000, T4) that supports neither FP8 nor bfloat16. You need sudo for a few
system packages; everything else goes into your home folder.

```bash
bash scripts/setup-local.sh         # Xvfb, Python .venv, Chromium, Ollama, model (~18 GB), .env
nano .env                           # fill in GIT_TOKEN (see below)
bash scripts/doctor-local.sh        # ✔ / ✘ for the model, Google, the deal sites, the access keys
bash scripts/run-local.sh shadow --quick   # quick test: 2 Explorer pages and 2 cities
```

Schedule without cron or systemd (the scheduler lives as long as the container runs):

```bash
bash scripts/scheduler-start.sh          # 8:23 agent, 10:45 report (status: add "status")
tail -f data/logs/scheduler.log                        # follow
kill "$(cat data/scheduler.pid)"                       # stop
```

If the container restarts, the system packages are gone: `run-local.sh` installs them again by
itself; just start the scheduler again. Ollama keeps the model in GPU memory only during the run,
then it is stopped (`STOP_LLM_AFTER_RUN=0` to keep it).

### Option B: with Docker, with vLLM

For a machine (not a container) with an Ampere GPU or newer. If Docker is missing and your account
has sudo (Ubuntu, Debian, RHEL, Rocky, Alma, Fedora):

```bash
bash scripts/install-docker.sh      # Docker Engine + NVIDIA Container Toolkit, then tests
exit                                # log in again to use docker without sudo
```

On a shared server, tell the lab admin first: the Docker daemon changes the network rules of the
machine. The script refuses to run inside a container, where Docker cannot work.

```bash
cp .env.example .env                                   # then fill in GIT_TOKEN (see below)
docker compose build agent
docker compose up -d vllm                              # first start: about 30 GB to download
docker compose logs -f vllm                            # wait for "Application startup complete"
docker compose run --rm agent doctor                   # model, Google, deal sites, access keys
docker compose run --rm agent run --quick              # quick test: 2 Explorer pages and 2 cities
```

`doctor` shows ✔ or ✘ for: the model (JSON and tool calls), Google Flights Explorer, one flight
check, Google Hotels, the three deal sites, the production data.json, and the GitHub token and SMTP
login when they are set.

To schedule: `crontab -e` with the content of `deploy/crontab.example`, or the systemd timers:

```bash
mkdir -p ~/.config/systemd/user && cp deploy/systemd/* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now radar-run.timer radar-compare.timer
loginctl enable-linger "$USER"    # so the timers run without an open session
```

`scripts/run-daily.sh` starts vLLM, runs the agent (the model loads while Explorer is scanned), then
stops vLLM to give the GPU back to the other lab users (`STOP_LLM_AFTER_RUN=0` to keep it).

### GitHub token

GitHub, Settings, Developer settings, Fine-grained tokens: give access to `radar-vols-agent` (and,
when going live, `radar-vols-montreal`), permission **Contents: Read and write**. The token goes in
`.env` (`GIT_TOKEN=`), which is never published. Commits are made in Uriel's name.

## Commands

| Command | What it does |
|---|---|
| `radar run [--mode shadow\|live] [--only flights\|hotels] [--quick] [--no-llm]` | full run |
| `radar compare [--date YYYY-MM-DD] [--recheck] [--push]` | shadow mode report |
| `radar doctor` | checks |
| `radar sync` | import the state published by production (before going live) |
| `radar live-check` | check the GitHub token (write access to both repos) and the Gmail login, fast, prints no secret |

Without Docker: `scripts/run-local.sh`, `scripts/compare-local.sh`, `scripts/doctor-local.sh` (or,
after `. .venv/bin/activate`, `xvfb-run -a radar <command>`). With Docker:
`docker compose run --rm agent <command>`. Each run leaves in `data/runs/YYYY-MM-DD/`: `start.json`,
`data.json`, `run.json` (candidates, new deals, expired deals, model calls), `alert.txt` and the
email drafts.

## Going live

1. The reports in `reports/` show a good overlap several days in a row.
2. `radar sync` (start again from the published state).
3. In `.env`: `RADAR_MODE=live`, `GIT_TOKEN` with access to `radar-vols-montreal`, `SMTP_USER` and
   `SMTP_PASSWORD` (Gmail app password).
4. Emails go separately to Stella and to Uriel, only when there are new deals.
5. The old agent stays as a backup: it runs later in the morning and stops at once when the page
   was already published that day (`meta.lastRunAt`). After a few quiet days it is paused, not
   deleted, so it can take over again if this server is down.

In live mode each run starts from the published `data.json` when it is newer than the local
database (the backup agent published while this server was down), and the 10:45 report is skipped.

## Troubleshooting

- **Google blocks the university network** (`doctor`: 0 destinations, "unusual traffic" page): set
  `BROWSER_PROXY` (for example an `ssh -D 1080` tunnel to a machine outside the campus, then
  `BROWSER_PROXY=socks5://127.0.0.1:1080`).
- **GPU memory**: check with `nvidia-smi` what other users take. With Ollama, lower
  `OLLAMA_CONTEXT_LENGTH` (24576) and run `scripts/setup-local.sh` again. With vLLM, lower
  `VLLM_MAX_MODEL_LEN` (24576) or `VLLM_GPU_UTIL`. On an Ampere card (RTX A6000), FP8 weights use the
  Marlin kernels (W8A16); on Ada (L40S), FP8 is native.
- **Image `vllm/vllm-openai:qwen38` not found**: `VLLM_IMAGE=vllm/vllm-openai:latest` (vLLM 0.17 or newer).

## Tests

```bash
pip install -e ".[dev]" && playwright install chromium
pytest -q
```

The tests replay real Google outputs read on December 8, 2026 (`tests/fixtures/`) and the
data.json published that day; a fake browser and a fake model run the full graph with no GPU and
no network.

## License

MIT. The Qwen3.8 model is released under the Apache 2.0 license.
