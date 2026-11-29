# Local `llama.cpp` & GGUF Deployment Preparation Guide (Phase 7.1B)

This runbook specifies the reproducible local inference deployment procedure for Phase 7.1B.2 empirical benchmarking of `Qwen3.5-4B` (`Q4_K_M` GGUF) via `llama.cpp` (`llama-server`) on the target developer workstation:

- **Target Hardware Baseline (from [ADR 0006](../adr/0006-local-ai-analyst-architecture.md)):** Intel Core Ultra 7 155U with integrated Intel Graphics (unified system memory, no discrete NVIDIA CUDA GPU), 32 GB Windows host RAM, and ~15 GiB WSL2 Ubuntu VM memory allocation.
- **Current Milestone Status (Phase 7.1B.1):** Preparation and verification procedure only. **No model weights, `llama.cpp` binaries, or live `llama-server` instances are downloaded, installed, or started during Phase 7.1B.1.** Unverified release tags, commit hashes, SHA-256 digests, and hardware throughput numbers are explicitly marked `PENDING` until Phase 7.1B.2 execution.

---

## 1. Selecting and Pinning a `llama.cpp` Release or Commit

1. Query the upstream `ggml-org/llama.cpp` releases API (or GitHub release page) at the start of Phase 7.1B.2 to select the latest stable release tag supporting `Qwen3.5` architectures and `--jinja` tool calling:
   ```bash
   # Verify latest release tag without downloading binaries
   curl -s https://api.github.com/repos/ggml-org/llama.cpp/releases/latest \
     | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['tag_name'], d['target_commitish'])"
   ```
2. Record the chosen release metadata before installing:
   - **Pinned Release Tag:** `PENDING_VERIFY_AT_7_1B_2` (example format: `bXXXX`)
   - **Pinned Upstream Commit:** `PENDING_VERIFY_AT_7_1B_2`
   - **Installed Binary Version Output (`llama-server --version`):** `PENDING_VERIFY_AT_7_1B_2`

---

## 2. Choosing Windows Host Vulkan vs. WSL2 Linux CPU Runtime

Because WSL2 on this workstation exposes `/dev/dxg` without native Linux Vulkan DRM (`/dev/dri` absent per [ADR 0006](../adr/0006-local-ai-analyst-architecture.md)), two reproducible paths are supported for Phase 7.1B.2 comparison:

| Path | Runtime Binary | Intended Use | Notes |
| :--- | :--- | :--- | :--- |
| **Primary (Windows Host iGPU Vulkan)** | Official `ggml-org/llama.cpp` Windows Vulkan release archive (`llama-<tag>-bin-win-vulkan-x64.zip`) or `winget install llama.cpp` | Hardware-accelerated prompt & token generation on Intel Arc / Intel Graphics integrated GPU | Runs natively on Windows host with full 32 GB unified RAM pool and WDDM Vulkan driver (`32.0.101.6874`+). |
| **Fallback / Baseline (WSL2 CPU)** | Native Linux `llama.cpp` compiled from the exact same pinned tag inside WSL2 Ubuntu | Deterministic CPU-only latency baseline (`AVX-VNNI`) & zero cross-VM networking | Verify CPU instruction support first: `lscpu \| grep -E 'avx2\|avx_vnni'`. |

### Building Native WSL2 CPU `llama-server` (Pinned Tag)
```bash
git clone https://github.com/ggml-org/llama.cpp.git ~/src/llama.cpp
cd ~/src/llama.cpp
git checkout <PINNED_RELEASE_TAG>
cmake -B build -DGGML_NATIVE=ON -DLLAMA_CURL=OFF
cmake --build build --config Release --target llama-server -j 8
./build/bin/llama-server --version
```

---

## 3. Locating Verified `Qwen3.5-4B` `Q4_K_M` GGUF Model & Provenance

- **Candidate Model:** `Qwen3.5-4B` (`Apache-2.0` license) in `Q4_K_M` quantization (`~2.71–3.03 GB` disk footprint, leaving ample headroom for an `8192`-token KV cache inside WSL2 ~15 GiB or Windows 32 GB RAM).
- **Verified Repositories to Inspect (Phase 7.1B.2):** `Qwen/Qwen3.5-4B` (official weights/license card) and reputable GGUF conversions (`unsloth/Qwen3.5-4B-GGUF` or `lmstudio-community/Qwen3.5-4B-GGUF` / `ggml-org` when published).
- **Pre-download verification command (inspects file list and LFS SHA-256 without downloading weights):**
  ```bash
  curl -s "https://huggingface.co/api/models/<OWNER>/<REPO>/tree/main" \
    | python3 -c "import json,sys; [print(f['path'], f.get('size'), f.get('lfs',{}).get('oid')) for f in json.load(sys.stdin) if 'Q4_K_M' in f['path']]"
  ```

---

## 4. Recording Runtime Binary & Model SHA-256 Hashes

Never run unverified binaries or unpinned model weights. Record exact SHA-256 checksums before starting Phase 7.1B.2 benchmarks:

```powershell
# Windows PowerShell (Vulkan zip + GGUF model)
Get-FileHash -Algorithm SHA256 .\llama-<tag>-bin-win-vulkan-x64.zip
Get-FileHash -Algorithm SHA256 .\Qwen3.5-4B-Q4_K_M.gguf
```

```bash
# WSL2 Linux (native llama-server binary + GGUF model)
sha256sum ~/src/llama.cpp/build/bin/llama-server ~/models/Qwen3.5-4B-Q4_K_M.gguf
```

| Artifact | Source URL / Tag | SHA-256 Digest |
| :--- | :--- | :--- |
| Windows Vulkan `llama.cpp` archive | `PENDING_VERIFY_AT_7_1B_2` | `PENDING_VERIFY_AT_7_1B_2` |
| WSL2 CPU `llama-server` binary | `PENDING_VERIFY_AT_7_1B_2` | `PENDING_VERIFY_AT_7_1B_2` |
| `Qwen3.5-4B-Q4_K_M.gguf` | `PENDING_VERIFY_AT_7_1B_2` | `PENDING_VERIFY_AT_7_1B_2` |

---

## 5. Context Size, Sampling & Budget Alignment

Configure `llama-server` to align strictly with PIP's bounded runtime policy (`domain/ai_analyst.py` and `.env.example`):

- `--ctx-size 8192`: matches `DEFAULT_CONTEXT_WINDOW_TOKENS=8192` (`AI_ANALYST_MAX_PROMPT_TOKENS=4096` + `AI_ANALYST_MAX_COMPLETION_TOKENS=768` + margin).
- `--n-predict 768` (or request-level `max_tokens=768` passed by `LlamaCppHttpClient`).
- `--parallel 1`: single-slot deterministic evaluation without splitting the 8192 KV cache across concurrent slots.
- `--seed 42` and request-level `temperature=0.0` (sent by `LlamaCppHttpClient`).
- `--threads 8` (CPU fallback; tune to physical performance cores if thermal throttling occurs).

---

## 6. Required Chat-Template & Tool-Calling Flags

PIP's `LlamaCppHttpClient` (`infrastructure/llm/llama_cpp_client.py`) uses OpenAI-compatible `POST /v1/chat/completions` with `tools` and `tool_choice="auto"`.

- **Mandatory flag:** `--jinja` enables Jinja2 chat-template rendering and native tool-call extraction inside `llama-server` (without `--jinja`, `llama-server` falls back to legacy templates that omit structured `tool_calls`).
- Verify `Qwen3.5-4B` thinking/reasoning mode behavior during smoke testing: ensure tool calls parse into `message.tool_calls[*].function` cleanly rather than leaking raw `<tool_call>` XML into `message.content`.

---

## 7. Loopback-Only HTTP Binding (`127.0.0.1`)

- Always pass `--host 127.0.0.1 --port 8081` (never `--host 0.0.0.0` or LAN IPs).
- `validate_loopback_base_url` (`infrastructure/llm/llama_cpp_client.py`) rejects any `AI_ANALYST_LLM_BASE_URL` outside `127.0.0.1`, `localhost`, or `::1` at startup.
- Keep `AI_ANALYST_PROVIDER=local_llama_cpp` and `AI_ANALYST_ALLOW_REMOTE=false` in `.env` during local evaluation.

---

## 8. WSL2-to-Windows Connectivity & 9. Mirrored vs. NAT Networking

When `llama-server.exe` runs on the Windows host (for Vulkan iGPU acceleration) while PIP's Python backend/CLI runs inside WSL2 Ubuntu:

| WSL2 Networking Mode | Behavior with `--host 127.0.0.1 --port 8081` | Recommendation |
| :--- | :--- | :--- |
| **Mirrored (`networkingMode=mirrored`)** | Windows host `127.0.0.1:8081` is directly reachable at `http://127.0.0.1:8081` inside WSL2. `validate_loopback_base_url` succeeds with zero security relaxation. | **Preferred.** Enable in `%UserProfile%\.wslconfig` under `[wsl2]`: `networkingMode=mirrored`, then run `wsl --shutdown` once. |
| **Legacy NAT (default on older WSL2 setups)** | WSL2 `127.0.0.1` is isolated from Windows `127.0.0.1`. Connecting via the Windows vEthernet IP (e.g., `172.x.x.1`) is **blocked** by `validate_loopback_base_url` and requires exposing `llama-server.exe` off-loopback. | **Do not relax `validate_loopback_base_url`.** Either enable `networkingMode=mirrored` or run native WSL2 CPU `llama-server` on WSL2 `127.0.0.1:8081`. |

Verify active WSL2 loopback reachability from WSL2 before running benchmarks:
```bash
cat /mnt/c/Users/$USER/.wslconfig 2>/dev/null || echo "No .wslconfig found"
curl -fsS http://127.0.0.1:8081/health
```

---

## 10. Startup & Shutdown Procedures

### Windows Host Vulkan Startup (PowerShell)
```powershell
.\llama-server.exe `
  -m .\Qwen3.5-4B-Q4_K_M.gguf `
  --host 127.0.0.1 `
  --port 8081 `
  --ctx-size 8192 `
  --parallel 1 `
  --jinja `
  -ngl 99 `
  -fa on `
  --seed 42
```
- **Shutdown:** `Ctrl+C` in the terminal or `Stop-Process -Name llama-server`.

### WSL2 CPU Startup (Bash)
```bash
~/src/llama.cpp/build/bin/llama-server \
  -m ~/models/Qwen3.5-4B-Q4_K_M.gguf \
  --host 127.0.0.1 \
  --port 8081 \
  --ctx-size 8192 \
  --parallel 1 \
  --threads 8 \
  --jinja \
  --seed 42
```
- **Shutdown:** `Ctrl+C` or `pkill -f llama-server`.

---

## 11. Basic Completion & Tool-Calling Smoke Tests (Run in Phase 7.1B.2)

```bash
# 1. Health & loaded model check
curl -fsS http://127.0.0.1:8081/health
curl -fsS http://127.0.0.1:8081/v1/models

# 2. Deterministic text completion check
curl -fsS http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"Qwen3.5-4B-Q4_K_M","temperature":0.0,"max_tokens":64,"messages":[{"role":"user","content":"Reply with OK only."}]}'

# 3. Native tool-calling schema check
curl -fsS http://127.0.0.1:8081/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model":"Qwen3.5-4B-Q4_K_M",
    "temperature":0.0,
    "max_tokens":128,
    "messages":[{"role":"user","content":"List available stores in Zoca."}],
    "tools":[{"type":"function","function":{"name":"get_intelligence_context","description":"List authorized stores.","parameters":{"type":"object","properties":{"source_code":{"type":"string"}},"additionalProperties":false}}}],
    "tool_choice":"auto"
  }'
```
Verify the response contains `choices[0].message.tool_calls[0].function.name == "get_intelligence_context"` and valid JSON `arguments`.

---

## 12. CPU vs. Vulkan Benchmark Methodology

1. Warm the model with 1 smoke request before timing cold vs. warm latency.
2. Execute the **5-case smoke subset** first (`eval-01`, `eval-02`, `eval-07`, `eval-15`, `eval-17`), then **19-case `k=1`**, then **19-case `k=3`** using `evaluate-ai-analyst --mode local_llama_cpp` (see [Phase 7 Evaluation Spec](../testing/phase-7-ai-eval-spec.md)).
3. Record for both Windows Vulkan and WSL2 CPU:
   - Prompt evaluation speed (`prompt_tok/s`) and generation speed (`eval_tok/s`) from `llama-server` logs.
   - PIP end-to-end `mean_latency_ms` and `p95_latency_ms` (`p50 <= 35s`, `p95 <= 75s`, hard timeout `90s`).
   - Peak RSS / unified GPU memory usage (`Get-Process llama-server` / `free -h`).

---

## 13. Expected Resource Constraints & Troubleshooting

- **Memory ceiling:** `Qwen3.5-4B` `Q4_K_M` (~3 GB) + `8192`-context KV cache + `llama-server` runtime stays around `~4–5.5 GB`, comfortably within both the 15 GiB WSL2 cap and 32 GB Windows host RAM. If multiple heavy Docker containers run simultaneously inside WSL2, monitor `free -h` to avoid swap thrashing.
- **Tool call fails to parse (`LlmMalformedResponseError` or empty `tool_calls`):** Confirm `--jinja` is passed and test `llama-server` with the exact curl tool-calling probe in Section 11; check if reasoning/thinking tokens consumed `max_tokens=768` before emitting `content`.
- **Timeout (`90s`) on multi-tool cases (`eval-09` with 4 tools):** Compare WSL2 CPU vs Windows Vulkan throughput; verify `-ngl 99` offloaded all layers to Intel Arc Vulkan rather than falling back silently to CPU.
- **Connection refused from WSL2 to Windows `llama-server.exe`:** Check `networkingMode=mirrored` in `.wslconfig` (Section 8) or run native WSL2 CPU `llama-server` bound to `127.0.0.1:8081`.
