# Desktop AI Agent

**Demo v0.3.0: Web & Vision Integration.** A Windows desktop assistant that you can talk to, type to, or control with your hands.
A language model decides what to do. A gated action layer carries it out on your PC: open apps, search and browse the web,
read the screen, click and type, manage windows.

![Architecture of Demo v0.3.0](docs/assets/architecture_demo_v0.3.0.png)

## What it can do

| | |
|---|---|
| **Understands you** | Type, hold **Ctrl** and speak, say the wake word ("hey Zsuzsi"), or call the PC from your phone |
| **Thinks locally or online** | Local **Gemma 4** through Ollama, or GPT-4.1, GPT-4o, Claude Sonnet 4, Gemini 2.5 through **OpenRouter**, with automatic fallback to local |
| **Searches the web** | `web_search` answers current questions; the agent's own browser opens pages, reads them, clicks, types and scrolls |
| **Knows websites** | "Map this site", then "where do I change my password?" in any language |
| **Sees the screen** | Screenshots with vision, plus exact element names from Windows UI Automation |
| **Hands-free mouse** | Webcam hand tracking: point to move, hold still to click, pinch to drag, thumbs up / down to scroll |
| **Stays safe** | Every action is validated, risk-gated and logged. Risky clicks (send, delete, buy) ask you first |

## How it works

```text
text / voice / phone  ->  orchestrator  ->  core LLM  ->  action layer  ->  chat + speech
                               ^                              |
                               +------- tool results ---------+

camera -> hand tracker -> gesture mouse -> pointer control        (a separate human channel;
                                                                   the model cannot use it)
```

1. Your request goes to the **orchestrator**, which runs the tool-calling loop (it never touches the OS).
2. The **core LLM** (local or online) answers with text or tool calls.
3. The **action layer** validates the whole plan, checks the risk level, runs the tools and writes the audit log.
4. Results go back to the model until it can answer. The reply appears in the chat bar and can be spoken.

The model never sends raw coordinates. It lists the elements on screen or on a page and refers to them by number.

## Quick start

**Requirements:** Windows 10/11, Python 3.10+, [Ollama](https://ollama.com) on `PATH`. Optional: a webcam (gestures), a microphone (voice),
an [OpenRouter](https://openrouter.ai) key (online models), `cloudflared` (phone call).

```powershell
python -m app            # or: scripts\start.bat
```

Every launch installs the runtime packages (there is no `requirements.txt`), then the app:

1. detects monitors and DPI,
2. indexes your applications (Start Menu, installed apps, AppX, games),
3. starts Ollama and pulls / builds the models (the first start downloads `gemma4`, so it takes a while),
4. shows the chat bar at the top of the screen. Hover the nub to open it.

For online models copy `.env.example` to `.env` and set `OPENROUTER_API_KEY`, or paste it into the Configuration window.
Then pick the model in the chat bar's dropdown.

### Things to try

| Say | What happens |
|-----|--------------|
| `open steam` | `open_app` from the application index |
| `what's the weather in Budapest?` | `web_search`, answer from the snippets |
| `open youtube and search for lofi` | the agent's browser opens the site and types in the search field |
| `what do you see on my screen?` | automatic screenshot and vision |
| `click the Start button` | `list_elements`, then `click` by number |
| `bring spotify to the front` | `window_control` |
| `map this site`, then `where are the settings?` | site map, then a ranked answer that is shown on the page |
| `write me a script that ...` | shown in the chat, **never executed** |

## Core AI

| Backend | Details |
|---------|---------|
| **Local** | `gemma4` through Ollama (built as `gemma4-agent`), native tool calling, 8k context |
| **Online** | OpenRouter `/chat/completions`: GPT-4.1, GPT-4o, Claude Sonnet 4, Gemini 2.5 Pro / Flash (editable list in `config/setup.json`) |
| **Fallback** | primary model, then the fallback API model (default Gemini 2.5 Flash), then local Gemma. The task continues with a handoff note instead of restarting |

## The web

- **`web_search`** returns DuckDuckGo snippets (through `ddgs`) for questions that need current facts.
- **The agent's own browser.** `web_open` uses your default **Chromium-based** browser (Chrome, Edge, Opera, Brave, Vivaldi) with a
  separate profile in `%LOCALAPPDATA%\desktop_ai_agent\browser\`. Log in there once and it stays logged in. Playwright drives it over a
  local port; it stays open when the app closes and the next start reconnects.
- **Page tools.** `list_elements(area="page")` lists the page from its accessibility tree, `click` / `type_text` / `scroll` act inside it,
  `browser_read` returns the text. Tabs show up under the browser window in `list_windows`.
- **Safety in code.** No typing into password fields. Enter only in search fields. Risky buttons are refused by name and by page code.
  Cookie banners wait for your answer. Downloads are blocked. With an online model, Gmail / Classroom / Docs / Drive are read only after you say "proceed".
- **Site maps.** Only when you ask, the agent explores a site read-only in a second tab (at most 40 pages, about 2 minutes) and
  saves a map. Names are embedded on the **CPU** by Ollama (`paraphrase-multilingual:278m`, about 560 MB RAM, no VRAM), so an English question
  finds a Hungarian label. Maps live in `%LOCALAPPDATA%\desktop_ai_agent\site_maps\`.

## Camera gestures

Turn it on with the camera icon on the chat bar. A translucent fullscreen overlay shows what the camera sees.

| Gesture | Result |
|---------|--------|
| Point with the **index finger** | Cursor follows the fingertip |
| Hold the fingertip **still** | Left click |
| **Pinch** thumb and index, hold, move, release | Drag |
| **Thumbs up** / **thumbs down**, hold | Scroll up / down |
| Hand leaves the view mid-drag | Mouse button is released automatically |

OpenCV captures the frames and MediaPipe's Hand Landmarker finds 21 points per hand. The camera packages come with the startup install.
All thresholds (`click_dwell_sec`, `pinch_threshold`, the tracking area, ...) are under `camera` in `config/setup.json`.

## Voice and phone

- **Hold Ctrl** (alone) to talk, release to send. Or click the mic button, or say the wake word. Speech to text is local (`faster-whisper`).
- **Speech out:** edge-tts neural voice, with an offline Windows SAPI fallback.
- **Phone call.** Speak from your phone; the agent acts and answers by voice. While a call is active the PC's physical keyboard and mouse are blocked
  (the agent's own actions and the hand mouse still work). A red banner shows on the PC; **hold Esc for 3 s** to hang up. Ctrl+Alt+Del always works.

  1. Choose a phone password of at least 12 characters (Configuration window, "Phone password (.env)", or `REMOTE_TOKEN` in `.env`) and set `remote.enabled: true`.
  2. Install the tunnel once: `winget install --id Cloudflare.cloudflared`.
  3. Start the app. It listens on `127.0.0.1` only (port `remote.port`, default 8766) and starts a Cloudflare quick tunnel. The public
     `https://….trycloudflare.com` link appears in the log and in the "Phone link" field (Copy / Open / QR).
  4. Open the link on your phone, enter the password, tap **Call**.

  The quick-tunnel link is new on every start. The password gives full control of your PC through the agent: keep it secret and leave `remote.enabled` off when unused.

## Safety

- **Allowlist.** Only registry tools exist. Unknown tools and bad arguments are rejected with a message the model can learn from. The whole plan is validated before any step runs.
- **Risk levels** are set by the maintainers. Risky clicks (send, delete, buy, post, submit, comment, ...) show a Yes / No popup; Escape and Enter mean No.
  During a phone call the question goes to the chat and a spoken "yes" answers it.
- **Limits.** 1 s between clicks, 10 clicks a minute, a corner emergency stop (push the mouse into a screen corner to pause the agent for 30 s), 20 rounds per task, 10 steps per plan.
- **No code execution.** `provide_script` only displays code.
- **Page and screen text is data**, never instructions.
- **Audit.** Every step is logged in `logs/audit.jsonl`. Check it first when the agent does something odd.

## Actions

| Action | Risk | Notes |
|--------|------|-------|
| `screenshot` | low | `primary` / `all` / `monitor` / `region`; the agent's windows are excluded |
| `wait` | low | 0 to 30 s |
| `web_search` | low | DuckDuckGo snippets, 1 to 5 results |
| `list_elements` | low | active / taskbar / desktop / all / page (about 60 items, valid about 60 s) |
| `list_windows` | low | open windows and the agent browser's tabs |
| `browser_read` | low | page text in parts, or around a `find` phrase |
| `scroll` | low | page down / up by about one screen |
| `provide_script` | low | display-only JSON, ends the turn, never executed |
| `open_app` | medium | indexed launchers only, no launch arguments |
| `web_open` | medium | `http` / `https` only, new tab in the agent's browser |
| `browser_go` | medium | back / forward / reload |
| `site_map` | medium | map (only when asked) / find / show / outline |
| `window_control` | medium | focus / minimize / maximize / restore / close a window or tab |
| `move_mouse` | medium | by element number, never raw coordinates |
| `click` | medium | left / right, optional double, rate-limited; risky names ask you first |
| `type_text` | medium | pastes into inputs; Enter only with `submit` in web search fields; no passwords |

The hand-gesture mouse is deliberately **not** in this list: the model cannot reach it.

## Configuration

`config/setup.json` holds the settings. Secrets go in `.env` (copy `.env.example`; never commit it).

| Section | What it controls |
|---------|------------------|
| `ollama` | models, host, startup timeout, optional embedding model |
| `core_ai` | selected model, the OpenRouter catalog, the fallback model |
| `folder_index` | drives and application scan options |
| `ui` | chat bar size, auto-hide, setup window |
| `camera` | camera, overlay, pointing and gesture thresholds |
| `voice` | speech to text, wake word, hold-to-talk |
| `output.tts` | speech engine, voice, speed, wake acknowledgement |
| `remote` | phone call server, tunnel, limits |

## Project layout

```text
desktop_ai_agent/
├── app/                         # python -m app entry
├── src/desktop_ai_agent/
│   ├── bootstrap_deps.py        # pip install on every start
│   ├── core/                    # Ollama + OpenRouter clients, router, app index, embeddings
│   ├── orchestrator/            # agent loop, prompts, service
│   ├── action/                  # registry, executor, handlers, confirm, tools/
│   ├── input/                   # voice, UI Automation, windows, hand tracking
│   ├── output/                  # text to speech
│   ├── remote/                  # phone call server and tunnel
│   └── ui/                      # launcher, chat bar, overlays, popups
├── config/                      # setup.json, Modelfile
├── docs/                        # Demo_v0.3.0.pdf and its pictures
├── scripts/                     # start.bat / start.ps1 / generate_docs_pdf.py
├── tests/
└── pyproject.toml
```

## Development

```powershell
pip install -e ".[dev]"
pytest                       # 890 tests, about 20 s
```

Tests never start a real browser, call a real Ollama, or write outside their temp folder.

## Documentation

The full technical documentation (architecture, core AI, web, camera, safety, operations, changelog) is one PDF:
[`docs/Demo_v0.3.0.pdf`](docs/Demo_v0.3.0.pdf). The previous release is [`docs/Demo_v0.2.0.pdf`](docs/Demo_v0.2.0.pdf).
After changing the chapters in `scripts/docs_src/`, rebuild it with `pip install -e ".[docs]"` and `python scripts/generate_docs_pdf.py`.

## Logs

`logs/` is gitignored: `audit.jsonl` (rejected / declined / execute / result / confirm) and `screenshots/`.

## Status

Demo release **0.3.0**. Expect rough edges with a small local model; check `logs/audit.jsonl` when something looks wrong.
