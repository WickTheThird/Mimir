#!/usr/bin/env bash
set -euo pipefail

out="${HOME}/.mimir/bench/trial-$(date +%Y%m%d-%H%M)"
mkdir -p "$out"
cd "$(dirname "$0")/../.."

ollama pull qwen3.6:35b
printf 'FROM qwen3.6:35b\nPARAMETER num_ctx 65536\n' > "${HOME}/.ollama/qwen36-35b-64k.Modelfile"
ollama create qwen3.6-35b-64k -f "${HOME}/.ollama/qwen36-35b-64k.Modelfile"

for model in qwen3.6-64k qwen3.6-35b-64k; do
  for corpus in main heldout1 heldout2; do
    start=$(date +%s)
    env -u PYTHONPATH uv run mimir bench --mode procedure --model "$model" --corpus "$corpus" \
      --out "$out/$model-$corpus.json" | tee "$out/$model-$corpus.txt"
    echo "$model $corpus $(( $(date +%s) - start ))s" | tee -a "$out/times.txt"
  done
done

echo "Results in $out"
