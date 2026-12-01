# AeroPatch

[![CI](https://github.com/mdsvr/AeroPatch/actions/workflows/ci.yml/badge.svg)](https://github.com/mdsvr/AeroPatch/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

**AeroPatch finds security problems in Python code and writes fixes with a small AI model that runs
on your own laptop.** Each fix goes through safety checks, and with Docker it is also tested in a
sealed-off sandbox. You read every fix and decide whether to apply it.

![The local page: which levels are ready, the folder, and each step of the check](docs/images/ui-check.png)

## Why it is different

- **Local by default.** The model runs on a 4 GB laptop GPU, at no cost per fix. Your code goes to
  another model only if you choose to send it.
- **Checked by code.** The model only writes edits. Separate code tests them, so the model never
  grades its own work.
- **Measured.** Every result comes from a benchmark with published run files.

## How it works

```mermaid
flowchart TD
    A["Your Python project"] --> B["Scanners find a problem"]
    B --> C["AeroPatch gathers the code around it"]
    C --> D["Local model writes a fix"]
    D --> E{"8 safety gates"}
    E -- "pass" --> F["Sandbox runs the tests, network off"]
    F --> G{"Tests pass and<br/>scanner quiet?"}
    G -- "yes" --> H["Offered to you: apply or skip"]
    E -- "fail" --> R["Feedback"]
    G -- "no" --> R
    R -- "up to 3 tries" --> D
    R -- "still stuck, and you agree" --> X["Another model tries"]
    X --> E
```

1. **Find.** Opengrep and Bandit scan the code.
2. **Fix.** The model sees only the code around the problem and writes a small edit.
3. **Check.** Gates reject edits that touch tests, remove functions, add risky imports or grow too large.
4. **Prove.** The tests run in a locked container, and the scanner looks again.
5. **Retry.** If something fails, the model gets the exact reason, for up to three tries.

## The model

It is **Qwen3.5-4B**, an open model (Apache-2.0), used as published and compressed to 4 bits.

```mermaid
flowchart LR
    I["Code and finding"] --> G
    subgraph G["32 blocks: this group of 4, repeated 8 times"]
        direction LR
        a["Recurrent"] --> b["Recurrent"] --> c["Recurrent"] --> d["Full attention"]
    end
    G --> O["The edit"]
```

Only one block in four keeps a memory that grows with the text, which helps it fit on a small GPU.
(The order inside a group is drawn for illustration.)

| | |
|---|---|
| Size | 4.2 billion parameters, about 2.7 GB on disk |
| GPU memory | 3.0 GB at peak on an RTX 3050 laptop (4 GB) |
| Speed | 46.5 tokens a second, about 6 seconds per try |
| Reads at once | Up to 8,192 tokens |

## Results

Share of problems fixed within three tries, two runs pooled:

| Setup | 27 hand-built tests | 10 real CVEs |
|---|---|---|
| **Local model only** | **70%** (38 of 54) | **35%** (7 of 20) |
| Local twice, then Claude Opus 5.5 | 100% (54 of 54) | 90% (18 of 20) |
| Fine-tuned local model | 59% (32 of 54) | 15% (3 of 20) |

Fine-tuning did not help, so the original model is the one in use. The benchmark is small, so
treat small differences as ties. A fix that passes is strong evidence, not proof.

## Get started

You need [uv](https://docs.astral.sh/uv/). [Ollama](https://ollama.com/download) adds fixes, and
[Docker](https://www.docker.com/products/docker-desktop/) adds tested fixes.
For far fewer false alarms, put [Opengrep](https://github.com/opengrep/opengrep/releases) in the
`.tools` folder as `opengrep.exe` (`opengrep` on Linux or macOS).

```powershell
git clone https://github.com/mdsvr/AeroPatch
cd AeroPatch
uv sync
ollama pull qwen3.5:4b
uv run aeropatch ui
```

The page opens in your browser. Choose a folder, press **Check**, tick the problems and press
**Fix selected**.

| Level | Needs | What you get |
|---|---|---|
| Check | uv | Up to five problems, explained in plain words |
| Suggest | + Ollama | Fixes checked by the gates and the scanner, not tested |
| Test | + Docker | Fixes also run against your own tests |

Prefer the terminal? Put `uv run aeropatch` before any of these:

| Command | What it does |
|---|---|
| `doctor` | Says what is ready and how to fix what is not |
| `check <folder>` | Lists the problems and changes nothing |
| `fix <folder> <n>` | Writes a fix for problem n, leaving your folder untouched |
| `apply <folder> <n>` | Backs up your files, then applies the fix |
| `undo <folder> <n>` | Restores the exact old files |

## Limits and safety

- It handles Python only, with small fixes: at most 3 files and 60 changed lines.
- It can only fix what the scanners find, and they find none of the 10 real CVEs by themselves.
- The sandbox suits your own code and known public projects. It is not built for hostile code.
- It writes fixes, not attacks, and never commits, pushes or opens pull requests.
- Text that looks like a password or key blocks the request to the model.

## Learn more

| | |
|---|---|
| [Full results and reference](docs/reference.md) | Run files, training, every command, code layout, data handling |
| [Write-up](docs/writeup.md) | The story of the project |
| [Sandbox](docs/07-sandbox.md) and [threat model](docs/13-security-threat-model.md) | How it is isolated, and what it does not protect against |
| [Plan](docs/00-overall-plan.md) and [working notes](NOTES.md) | How it was built, step by step |

## License

[Apache License 2.0](LICENSE). Benchmark scenarios keep the licence named in each `scenario.json`.
