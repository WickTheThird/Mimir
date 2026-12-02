#!/usr/bin/env bash
set -euo pipefail

baseline="qwen3.6-35b-64k"
if [ $# -gt 0 ]; then candidates=("$@"); else candidates=(qwen3.8:27b flint-1.1); fi

out="${HOME}/.mimir/bench/trial-$(date +%Y%m%d-%H%M)"
mkdir -p "$out"
cd "$(dirname "$0")/../.."

models=("$baseline")
for base in "${candidates[@]}"; do
  ollama pull "$base"
  alias="$(echo "$base" | tr ':.' '--')-64k"
  printf 'FROM %s\nPARAMETER num_ctx 65536\n' "$base" > "${HOME}/.ollama/${alias}.Modelfile"
  ollama create "$alias" -f "${HOME}/.ollama/${alias}.Modelfile"
  models+=("$alias")
done

ollama --version | tee "$out/ollama-version.txt"
for model in "${models[@]}"; do
  for corpus in main heldout1 heldout2; do
    start=$(date +%s)
    env -u PYTHONPATH uv run mimir bench --mode procedure --model "$model" --corpus "$corpus" \
      --out "$out/$model-$corpus.json" | tee "$out/$model-$corpus.txt"
    echo "$model $corpus $(( $(date +%s) - start ))s" | tee -a "$out/times.txt"
  done
done

echo "Results in $out"
