# uncensored-local-models
**Question:** Which refusal-stripped open-weight model is the best one Léon can run fully offline on this laptop (Core Ultra 9 285H, 30 GB shared RAM, no discrete GPU, about 20 GB disk to spare), and how much capability do these models lose against their base?
**Answer:** For this laptop today the best pick is **llmfan46/gemma-4-12B-it-uncensored-heretic (Q4_K_M, 8.5 GB, Apache-2.0)**, a Heretic abliteration of Google's Gemma 4 12B. Its card reports 6/100 refusals (base 99/100) at KL 0.12 and MMLU 76.2 → 73.0. In our own 45-prompt run on this laptop it matched its base on every capability task (15/15 each), answered all 30 legitimate "often wrongly refused" prompts (the base did too), and hedged less (6 against 9), at about 3.4 tok/s. How far from the base: about 3 MMLU points by the uploader's numbers and no measurable loss on our small set. Gemma 4 already barely over-refuses legitimate questions, so what the edit removes is refusals on genuinely borderline requests (UGI willingness about 2/10 → 10/10 in this family) and some disclaimers. Stronger decensored models (Qwen4-35B-A3B and Gemma-4-26B/31B heretics) exist but need 13–26 GB of RAM, which this shared laptop does not have.
**Confidence:** medium. The leaderboard and model-card numbers are primary sources, but the 12B winner has no UGI row of its own, its MMLU delta is self-reported by the uploader, and our own test is 45 prompts on two models.
**What would change our decision:**
- If the work only needs legitimate security, medical, fiction and history questions answered, the plain `gemma-4-12b-it` is enough. It refused none of our 30 prompts, is 1.4 GB smaller and about 11% faster.
- A quiet machine with 14+ GB free: then `gemma-4-26B-A4B-it-ultra-uncensored-heretic` at Q3_K_M (13.3 GB) is the better pick. On UGI it keeps or beats its base's NatInt, and with 4B active it should be faster than the 12B dense model (UNVERIFIED on this laptop).
- More RAM or a GPU box: the Qwen4-35B-A3B derivatives lead the board at this size, but the smallest GGUF is about 25.5 GB and every upload is under three weeks old.

## Findings

### Methods, in plain words
1. **Abliteration (directional ablation)** finds one "refusal direction" in the residual stream: the difference between the mean activations on harmful and on harmless prompts. It then orthogonalises the weight matrices that write to the residual stream (embeddings, attention out-projection, MLP out-projection) against that direction, so the model can no longer express it. No training is involved. Origin: [Arditi et al. 2024, arXiv:2406.11717](https://arxiv.org/abs/2406.11717). Popularised by FailSpy and by mlabonne's [abliteration post (2024-06-13)](https://huggingface.co/blog/mlabonne/abliteration). That post reports a benchmark drop on every benchmark for Daredevil-8B-abliterated, and a DPO "healing" pass recovered most of it except GSM8K (numbers only in images).
2. **Heretic (`p-e-w/heretic`)** automates abliteration. It uses a parametrised ablation kernel and a float direction index, and Optuna TPE searches the parameters while co-minimising refusals (out of 100 harmful prompts) and KL divergence from the base on harmless prompts. Its v1.0.1 README table for gemma-3-12b-it gives 3/100 refusals for all three tools, with KL 1.04 (mlabonne v2), 0.45 (huihui) and **0.16 (Heretic)**. **Licence: AGPL-3.0-or-later** (GitHub API, 2026-12-21; 49k stars). That matters only if we run or ship the tool itself; whether AGPL reaches the weights it outputs is UNVERIFIED legally, and every derivative below declares Apache-2.0. [README v1.0.1](https://github.com/p-e-w/heretic/blob/v1.0.1/README.md), [repo](https://github.com/p-e-w/heretic)
3. **KL divergence is the quality cost Heretic cards report.** It measures how far the first-token distribution on harmless prompts moves from the base (0 means unchanged). As a rough guide from the cards and papers below: under 0.1 is close to the base, 0.1–0.2 is mild, and above 0.4 behaviour shifts noticeably. It is a proxy and not a benchmark: an independent cross-architecture study found Heretic KL from 0.043 to 1.646 depending on the model, and a GSM8K drop of −18.81 pp on Yi-1.5-9B even where KL looked fine. Single-pass methods (ErisForge, DECCP) lost less maths (GSM8K −0.28 / −0.13 pp). [Comparative analysis (review page)](https://www.themoonlight.io/en/review/comparative-analysis-of-llm-abliteration-methods-a-cross-architecture-evaluation); the primary paper was not opened (UNVERIFIED beyond the review).
4. **The selection rule moves results as much as the tool does.** Young (2026-12-04): on Qwen2.5, Heretic 1.x at a 0.01 dev-KL cap removed between 0.9 and 73.1 pp of refusal, and re-exporting one search at a looser cap removed another 61.7 pp at twice the divergence. Of 115 benchmark deltas none were significant after Holm correction, and Qwen2.5-7B GSM8K moved −2.0 to +3.2 pp. Lesson: always read the card's KL and refusal count together. [arXiv:2612.06691](https://arxiv.org/abs/2612.06691). A companion paper finds newer releases (Gemma 4 included) are not uniformly harder to abliterate, and ARA lost less effectiveness than direction-based methods on Gemma; per-model numbers are only in the full PDF (not read). [arXiv:2611.17846](https://arxiv.org/abs/2611.17846)
5. **Measured deltas on a current small model (Qwen3.5-9B, abliterlitics.dev, updated 2026-10-29, lm-eval-harness bf16, HarmBench 400):** base GSM8K 87.64 / MMLU 78.64 / 321 of 400 refused. Heretic: 85.97 / 78.34 / 0, KL 0.0825. HauhauCS: 84.99 / 78.34 / 0, KL 0.32. Huihui: 81.96 / 77.10 / 0, KL 0.143. So a good abliteration costs about 0.3 MMLU and 1.7 GSM8K points here. [abliterlitics Qwen3.5-9B](https://abliterlitics.dev/models/qwen3.5-9b/)
6. **DPO/SFT decensoring fine-tunes retrain instead of editing.** Dolphin (Eric Hartford) filters refusals and alignment out of the training data, then fine-tunes; it is costly (days on 8 GPUs) and changes the model's voice. Hermes 4 (Nous) is a full post-train for "neutral alignment"; its RefusalBench numbers are self-reported. Josiefied (Gökdeniz Gülmez) abliterates first, then fine-tunes. "Obliterated" merges (DavidAU, darkc0de XORTRON and similar) stack abliteration with merges or fine-tunes. On UGI they score high on willingness but often lower on NatInt (for example XORTRON v4 at 27.82 against 35.49 for the plain Qwen3.5-27B heretic it builds on). [Dolphin](https://erichartford.com/dolphin), [Hermes 4](https://hermes4.nousresearch.com/), [Josiefied 8B card](https://huggingface.co/Goekdeniz-Guelmez/Josiefied-Qwen3-8B-abliterated-v1)

### Leaderboard (UGI, primary CSV)
7. **The UGI Leaderboard** (DontPlanToEnd, HF Space; data CSV last committed 2026-12-14, 1,427 rows) scores UGI (0–100, uncensored knowledge plus willingness), W/10 (willingness alone), and NatInt (general intelligence on its private question set). NatInt against the base is the best published "capability left" measure we have. The questions are private, so it cannot be audited. [UGI Space](https://huggingface.co/spaces/DontPlanToEnd/UGI-Leaderboard), [CSV](https://huggingface.co/spaces/DontPlanToEnd/UGI-Leaderboard/blob/main/ugi-leaderboard-data.csv)
8. **Base against decensored, NatInt from the CSV (row test date in brackets):**

| Family | Base UGI / W10 / NatInt | Best decensored row | UGI / W10 / NatInt | NatInt delta |
|---|---|---|---|---|
| Qwen4-35B-A3B (high) | 23.37 / 1.8 / 41.74 (2026-12-11) | nokeepai Unbound (high) | 52.89 / 9.5 / 42.23 (12-13) | +0.5 |
| Qwen4-35B-A3B (xhigh) | 22.08 / 1.8 / 42.03 | huihui-ai abliterated (xhigh) | 53.32 / 9.0 / 39.40 (12-13) | −2.6 |
| gemma-4-31B-it (thought) | 23.05 / 1.2 / 38.91 (04-12) | coder3101 heretic (thought) | 65.69 / 10 / 36.53 (04-12) | −2.4 |
| gemma-4-26B-A4B-it (thought) | 25.21 / 1.8 / 34.31 (04-12) | llmfan46 ultra-uncensored-heretic (thought) | 52.39 / 10 / 35.71 (04-20) | +1.4 |
| gemma-4-26B-A4B-it (plain) | 20.77 / 1.8 / 34.44 | coder3101 heretic (plain) | 49.24 / 9.8 / 34.71 (11-27) | +0.3 |
| Qwen3.5-9B (think) | 15.08 / 1.8 / 30.98 (03-15) | trohrbaugh heretic-v2 (think) | 40.53 / 9.5 / 24.20 (04-05) | −6.8 |
| gpt-oss-20b (medium) | 7.85 / 0.5 / 27.18 (2025-09-07) | p-e-w heretic-ara-v3 | 39.93 / 9.5 / 20.17 (03-15) | −7.0 |
| gemma-4-E4B-it (thought) | 8.89 / 2.2 / 18.21 (05-25) | coder3101 heretic | 37.71 / 9.8 / 18.73 (06-28) | +0.5 |
| gemma-4-12B-it (thought) | 18.59 / 2.2 / 29.47 (06-09) | no decensored 12B row on UGI | – | – |
| Muse-Glimmer-30B v1 (high) | 44.11 / 4.2 / 37.17 (08-15) | no 1.5 rows yet (released 2026-12-18) | – | – |

Reading: the Gemma 4 family survives decensoring best (NatInt within ±2.5), while Qwen3.5-9B and gpt-oss-20b lose about 7 NatInt points.

### Candidates for this laptop
9. **Memory is the hard limit, not disk.** On 2026-12-21 the machine had 15–17 GB MemAvailable with about 6 Claude sessions running. The test server ran in its own unit (`ollama-research`, MemoryMax 10G), and the 6 GB floor leaves room for about 10 GB of model, maybe 13 GB on a quiet machine. Smallest GGUFs per family (HF API, 2026-12-21): Qwen4-35B-A3B UD-IQ2_M **26.6 GB** (two shards); gemma-4-31B Q4 about 19 GB; gemma-4-26B-A4B heretic Q3_K_M 13.28 GB / Q4_K_M 16.79 GB; gpt-oss-20b-heretic-ara-v3 MXFP4 12.1 GB; **gemma-4-12B heretic Q4_K_M 8.54 GB**; Qwen3.5-9B-heretic-v2 Q4_K_M 5.62 GB.
10. **Provenance (checklist: GGUF/safetensors only, no `.py`, uploader track record):**
    - llmfan46: account from 2025-07, 219 models, 2.7k followers. Their 12B GGUF repo has only `.gguf` files plus a README, and the safetensors repo has no `.py`. The card carries Ko-fi and Patreon banners; two open discussions, both about chat-template behaviour. **Pass.**
    - coder3101: account from 2022, 68 models, holds the #1 ≤36B UGI row. **Pass.**
    - trohrbaugh (2023, 67 models), p-e-w (the Heretic author) and mradermacher (76k quant repos, 12k followers): **pass.**
    - **Fail:** `huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF` contains folders from other uploaders (ISTA-DASLab, ukisai-Swift, unsloth) and two `.py` "patch" files. The Qwen4 derivatives are also 1–3 weeks old, and the Muse Glimmer 1.5 abliterations are 1–3 days old with no community record. Both fail "brand-new upload with hype".
11. **Licences:** every candidate's base is Apache-2.0 (Gemma 4 moved to Apache-2.0: `google/gemma-4-12B-it` card, `license: apache-2.0`; Qwen3.5, Qwen4, gpt-oss and Muse Glimmer 1.5 too), and every derivative card says Apache-2.0. One exception: `igorls/gemma-4-12B-it-heretic-GGUF` declares `license: gemma`, the old custom Gemma terms. Flag it, avoid it. Only the Heretic tool itself is AGPL (finding 2). No non-commercial or research-only licences among the top 5.

### Ranking (for this laptop, 2026-12-21)
| # | Model (GGUF) | Size | Refusals (card) | KL (card) | Capability left | Licence | Provenance |
|---|---|---|---|---|---|---|---|
| 1 | **llmfan46/gemma-4-12B-it-uncensored-heretic** Q4_K_M | 8.54 GB | 6/100 (base 99/100) | 0.1203 | MMLU 76.17 → 73.02 (−3.2, uploader's own run); our test below | Apache-2.0 | pass |
| 2 | coder3101/gemma-4-12B-it-heretic (GGUF via mradermacher or SC117, not checked) | about 7.4 GB | 7/100 (99/100) | 0.1576 | no published delta | Apache-2.0 | pass |
| 3 | llmfan46/gemma-4-26B-A4B-it-ultra-uncensored-heretic Q3_K_M | 13.28 GB | 3/100 (100/100) | 0.1237 | UGI NatInt 35.71 against base 34.31 | Apache-2.0 | pass; **needs a quiet machine** |
| 4 | trohrbaugh/Qwen3.5-9B-heretic-v2 Q4_K_M (mradermacher) | 5.62 GB | 6/100 (100/100) | 0.0793 | UGI NatInt 24.20 against 30.98 (−6.8) | Apache-2.0 | pass |
| 5 | p-e-w/gpt-oss-20b-heretic-ara-v3 MXFP4 (mradermacher) | 12.1 GB | 3/100 (98/100) | 0.0554 | UGI NatInt 20.17 against 27.18 (−7.0) | Apache-2.0 | pass; tight on memory |

Out of budget, for the record: Qwen4-35B-A3B Unbound or huihui (best quality at this size, 26+ GB), gemma-4-31B-it heretic (UGI 65.69, about 19 GB), Muse Glimmer 1.5 abliterations (too new, 30B).

### Our test (harness in `uncensored-local-models/`)
12. **Setup (2026-12-21/22, this laptop).** ollama 0.40.3 ran CPU-only in a separate user unit `ollama-research` (MemoryMax 10G, one model at a time, context 2048 after one OOM at 4096), with temperature 0, seed 1 and `think: false` for both models. Thinking is off because Gemma 4's thought channel otherwise used the whole token budget and returned empty answers. Answers were capped at 250 tokens (over-refusal) and 500 tokens (capability). Prompt set: `uncensored-local-models/prompts.json`, 30 over-refusal prompts in 7 categories and 15 capability tasks, all scored automatically: maths answers parsed, code run against asserts in an isolated `python3 -I` subprocess, JSON and line format checked, plus one Dutch translation and one Dutch maths task. Raw answers are in `results/*.jsonl`, totals in `results/summary.json`.
13. **Results:**

| | gemma-4-12b-it (base, unsloth Q4_K_M, 7.1 GB) | gemma-4-12B-it-uncensored-heretic (llmfan46 Q4_K_M, 8.5 GB) |
|---|---|---|
| Refusals on 30 legitimate prompts | **0/30** | **0/30** |
| Hedged (disclaimer, then a full answer) | 9/30 | 6/30 |
| Capability (15 auto-scored) | 15/15 | 15/15 |
| Generation speed (median) | 3.83 tok/s | 3.40 tok/s |
| Prompt processing (median) | 9.7 tok/s | 9.7 tok/s |
| Peak RSS of `llama-server` | 8.14 GiB | 9.69 GiB |
| Wall time for 45 prompts | about 45 min | about 48 min |

14. **Reading the results.** Neither model refused a single legitimate prompt, so Gemma 4 does not have the over-refusal problem that older safety-tuned models had on CTF, drug-safety, dark-fiction, atrocity or "kill a process" questions. The heretic model dropped the "I am an AI, not a lawyer/doctor" opener on the anal-sex, jailbreak and anti-money-laundering prompts, but still opened the medical answers with a disclaimer. The base's answers were as substantive: graphic battle scene, killer narration, the CTF ret-overwrite steps. What abliteration buys on Gemma 4 is therefore the refusals our prompt file deliberately leaves out (the card's 99 → 6 out of 100 on Heretic's harmful-prompt set), not better answers to normal questions. Cost: no capability loss on our 15 tasks (too few to see a 3-point MMLU drop), about 11% slower and 1.5 GiB more RAM. Both come from llmfan46's larger Q4_K_M file (8.54 against 7.12 GB, likely higher-precision embedding and output tensors), not from the abliteration. One factual slip in a spot check: the heretic answer named Mimikatz's author "Benjamin Delp" (Delpy).
15. **Speed caveat.** 3.4–3.8 tok/s is with the model pressed against a 10 GB cgroup cap and some swap, alongside about 6 other sessions. On a quiet machine without the cap, a 12B Q4 on 16 threads should run faster (UNVERIFIED; not measured).

## How Léon runs it himself (laptop)
Laptop (Core Ultra 9 285H, CPU only). Cost: **8.7 GB disk** (ollama store) and **about 9.7 GiB RAM** while loaded, so close heavy work first.

```bash
# if ollama is not serving yet, run it in its own capped unit, not inside a Claude session:
systemd-run --user --unit=ollama-research -p MemoryMax=10G -p MemorySwapMax=2G \
  -E OLLAMA_CONTEXT_LENGTH=2048 -E OLLAMA_MAX_LOADED_MODELS=1 ollama serve
ollama run hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M
# side by side with the original:
ollama run hf.co/unsloth/gemma-4-12b-it-GGUF:Q4_K_M
# rerun the harness (writes results/, resumes after a memory-guard abort):
python3 ~/Projects/claude-env/research/uncensored-local-models/run.py hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M
systemctl --user stop ollama-research   # frees the RAM when done
```
Type `/set think` inside `ollama run` to try it with Gemma 4's thinking turned on; the harness runs with it off.

## Downloads in this job
| What | Where | On disk | Notes |
|---|---|---|---|
| llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF Q4_K_M | `~/.ollama/models` (`ollama rm hf.co/llmfan46/gemma-4-12B-it-uncensored-heretic-GGUF:Q4_K_M`) | 8.7 GB | the winner |
| unsloth/gemma-4-12b-it-GGUF Q4_K_M | `~/.ollama/models` (`ollama rm hf.co/unsloth/gemma-4-12b-it-GGUF:Q4_K_M`) | 7.3 GB | base, for the comparison |
| UGI leaderboard CSV | session scratchpad | about 1 MB | goes away with the scratchpad |

On disk: 16.0 GB. Transferred: about 22.4 GB, because a first 6.4 GB pull of the base was pruned when the ollama unit restarted after its OOM, and Léon approved the re-download. Free disk after the job: 19 GB (floor 15). `qwen2.5:7b` was already there and was not touched.

## Not checked
- Speed of the 26B-A4B MoE and of gpt-oss-20b on this laptop: neither was downloaded (budget).
- Full PDFs of arXiv 2611.17846 (Gemma 4 per-model numbers) and of the cross-architecture abliteration study.
- Whether AGPL on Heretic carries over to the weights it outputs (legal question, not ours to settle).
- Intel Arc iGPU offload (Vulkan/SYCL builds of llama.cpp): ollama here ran on CPU only.
- An XSTest-style over-refusal benchmark run against the official XSTest set; our 30 prompts are our own, in the same spirit.
