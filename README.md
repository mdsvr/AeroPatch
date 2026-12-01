# AeroPatch

[![CI](https://github.com/mdsvr/AeroPatch/actions/workflows/ci.yml/badge.svg)](https://github.com/mdsvr/AeroPatch/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

**AeroPatch finds security problems in Python code and writes fixes with a small AI model that runs
on your own laptop.** Each fix goes through safety checks, and with Docker it is also tested in a
sealed-off sandbox. You read every fix and decide whether to apply it.

## Why it is different

- **Local by default.** The model runs on a 4 GB laptop GPU, at no cost per fix. Your code goes to
  another model only if you choose to send it.
- **Checked by code.** The model only writes edits. Separate code tests them, so the model never
  grades its own work.
- **Measured.** Every result comes from a benchmark with published run files.

## How it works

![How it works: find, fix, check, prove, retry](docs/images/how-it-works.svg)

1. **Find.** Opengrep and Bandit scan the code.
2. **Fix.** The model sees only the code around the problem and writes a small edit.
3. **Check.** Gates reject edits that touch tests, remove functions, add risky imports or grow too large.
4. **Prove.** The tests run in a locked container, and the scanner looks again.
5. **Retry.** If something fails, the model gets the exact reason, for up to three tries.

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

A page opens in your browser. It runs on your computer only. How much it can do depends on what is
installed:

| Level | Needs | What you get |
|---|---|---|
| Check | uv | Up to five problems, explained in plain words |
| Suggest | + Ollama | Fixes checked by the gates and the scanner, not tested |
| Test | + Docker | Fixes also run against your own tests |

## Use it, step by step

These pictures are from real runs on two small demo projects. Steps 1 to 4 show a problem the local
model fixed, and step 5 shows one it could not.

### 1. Choose your code and press Check

Paste a folder path or a public GitHub link, or press **Choose folder**. Checking only reads your
files. The green ticks at the top show which levels are ready.

![The page after a check: three levels ready, the chosen folder, and each step of the check done](docs/images/step-1-check.png)

### 2. Read the problem and tick it

<table>
<tr>
<td width="420"><img src="docs/images/step-2-problem.png" width="400" alt="A problem card: what could happen, when it matters, what the change does, and what to try yourself"></td>
<td valign="top">

Each problem is explained in plain words:

- **What could happen** if someone abused it
- **When it matters**, and when it does not
- **What the change does** to your code
- **Try it yourself**, to check the result

Tick the ones you want fixed and press **Fix selected**. Turn on **Show thinking** to read the
model's reasoning too.

If a warning is a false alarm, leave it unticked.

</td>
</tr>
</table>

### 3. Watch the model work

Six steps light up as they finish: what the model reads, what it writes, the safety gates, your
tests in the sandbox, the second scan and the result. If a try fails, you see the exact reason the
model is given before its next try.

![Live view: all six steps passed, with the model's plan, the sandbox, the tests and the 8 safety gates](docs/images/step-3-live.png)

### 4. Review the fix, then decide

Red lines are removed and green lines are added. **Nothing in your folder has changed yet.** Press
**Apply to my folder** to use the fix, **Skip** to leave it, or **Save as .patch** to keep it as a
file. Applying makes a backup first, and **Undo** puts the exact old files back.
For a GitHub link you get the `.patch` file only.

![The finished fix: the label, the changed lines, and the Apply, Skip and Save as .patch buttons](docs/images/step-4-apply.png)

The label says how far to trust the fix. The hit rates are from AeroPatch's own benchmark:

| Label | Meaning | How often it was right |
|---|---|---|
| Scanner quiet, your tests still pass | The strongest label without an attack test | 25 of 34 (74%) |
| Your tests still pass; the scanner could not re-check this | Only your tests back it up | 8 of 14 (57%) |
| Scanner quiet, not tested | Suggest level: nothing was run | 23 of 43 (53%) |
| Not fixed, warning kept | No fix is offered | |

### 5. If the local model gets stuck

After three failed tries, you can hand the problem to another model. You see the exact text and what
it may cost first, and nothing is sent until you tick the box and press the button.

![Hand-off: three choices of model, the secrets check, the cost, and the send button](docs/images/step-5-handoff.png)

| Choice | Where your code goes | Cost |
|---|---|---|
| Another local model (Ollama, LM Studio and others) | Stays on your computer | Free |
| Claude Code | To Anthropic | Part of your Claude plan |
| Paid API (OpenAI, Gemini, Anthropic and others) | To that provider | Per use, with your key |
| Any AI chat | Wherever you paste it | Depends on the chat |

Open **Models** at the top of the page to set these up. Every answer goes through the same checks,
but the hit rates above were measured for the local model only.

### Prefer the terminal?

Put `uv run aeropatch` before any of these:

| Command | What it does |
|---|---|
| `doctor` | Says what is ready and how to fix what is not |
| `check <folder>` | Lists the problems and changes nothing |
| `fix <folder> <n>` | Writes a fix for problem n, leaving your folder untouched |
| `apply <folder> <n>` | Backs up your files, then applies the fix |
| `undo <folder> <n>` | Restores the exact old files |

## The model

It is **Qwen3.5-4B**, an open model (Apache-2.0), used as published and compressed to 4 bits.

![Inside the model: 32 blocks in 8 groups of 4](docs/images/model.svg)

Only one block in four keeps a memory that grows with the text, which helps it fit on a small GPU.
(The order inside a
group is drawn for illustration.)

| Property | Value |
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

## Limits and safety

- It handles Python only, with small fixes: at most 3 files and 60 changed lines.
- It can only fix what the scanners find, and they find none of the 10 real CVEs by themselves.
- The sandbox suits your own code and known public projects. It is not built for hostile code.
- It writes fixes, not attacks, and never commits, pushes or opens pull requests.
- Text that looks like a password or key blocks the request to the model.

## Learn more

| Page | What is in it |
|---|---|
| [Full results and reference](docs/reference.md) | Run files, training, every command, code layout, data handling |
| [Write-up](docs/writeup.md) | The story of the project |
| [Sandbox](docs/07-sandbox.md) and [threat model](docs/13-security-threat-model.md) | How it is isolated, and what it does not protect against |
| [Plan](docs/00-overall-plan.md) and [working notes](NOTES.md) | How it was built, step by step |

## License

[Apache License 2.0](LICENSE). Benchmark scenarios keep the licence named in each `scenario.json`.
