#!/usr/bin/env bash
# One-word entry point for the GPU server: pulls the latest code, starts the experiment inside tmux
# (so it survives a dropped connection) and pushes the results when it finishes.
#
#   ./run.sh                 list the experiments
#   ./run.sh position        run one of them
#   tmux attach -t position  reattach after a disconnect (detach again: Ctrl-b, then d)
#   tail -50 logs/position.log   what the run printed, even after the window closed
#   (a failed run pushes logs/ to GitHub by itself; bash scripts/push_logs.sh does it by hand)
set -euo pipefail
cd "$(dirname "$0")"

QWEN=Qwen/Qwen2.5-Coder-7B-Instruct
DEEPSEEK=deepseek-ai/deepseek-coder-6.7b-instruct
# 4-bit checkpoints of the 2025-26 models (bf16 does not fit the 24 GB A5000); need scripts/setup_vllm.sh
QWEN3_CODER=cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit
QWEN38=RedHatAI/Qwen3.8-27B-INT4
# Qwen3.8's checkpoint asks for an fp8 KV cache; on the A5000 (Ampere) only FlashInfer supports that,
# and FlashInfer compiles with nvcc, which this server lacks. A bf16 cache uses vLLM's prebuilt FlashAttention.
QWEN38_ARGS="--no-thinking --text-only --enforce-eager --kv-cache-dtype bfloat16"
ALL_CONDITIONS=none,bm25,oracle,file,oracle_first,oracle_last
# Decision step: the helper named outright (oracle_hint), and a second turn in which the model checks its
# own BM25 answer for re-implemented code (bm25_check; continues the stored bm25 answers of the same run).
DECISION_CONDITIONS=bm25_check,oracle_hint
# Agentic condition: the model runs behind a vLLM OpenAI-compatible server with native tool calling.
# Tool-call parsers per model; Qwen3.8 also needs the same memory flags as above, as server options.
QWEN3_CODER_SERVE="--tool-call-parser qwen3_coder"
QWEN38_SERVE="--tool-call-parser qwen3_xml --reasoning-parser qwen3 --language-model-only --enforce-eager \
--kv-cache-dtype bfloat16 --attention-backend FLASH_ATTN"
AGENT_PORT=8011
AGENT_WORKERS=${AGENT_WORKERS:-4}   # parallel episodes; AGENT_WORKERS=2 ./run.sh agent if memory is short
SERVER_PID=

run() {     # run <model> <run name> [extra args for reuse_bench.generate]
    bash scripts/run_experiment.sh "$1" "$2" --backend hf "${@:3}"
}

run_vllm() {    # same, generating with vLLM from ~/env-vllm
    if [ ! -x "$HOME/env-vllm/bin/python" ]; then
        echo "vLLM environment missing: run ./run.sh setup-vllm first"
        return 1
    fi
    # The FlashInfer sampler JIT-compiles with nvcc, which this server lacks (vLLM's own sampler is used
    # instead); vLLM manages GPU memory itself, so the HF backend's allocator setting is left out.
    VLLM_USE_FLASHINFER_SAMPLER=0 PYTORCH_CUDA_ALLOC_CONF= GEN_PY=$HOME/env-vllm/bin/python \
        bash scripts/run_experiment.sh "$1" "$2" --backend vllm \
        --conditions "${CONDITIONS:-$ALL_CONDITIONS}" --max-model-len 20480 --chunk 128 --gpu-memory-utilization 0.95 "${@:3}"
}

start_server() {    # start_server <model> <log file> [extra vllm serve args]
    local used
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)
    if [ "${used:-0}" -gt 2000 ]; then
        echo "The GPU already uses $used MiB. Another vLLM server running (e.g. tmux session 'qwen')?"
        echo "Stop it first (tmux kill-session -t qwen), then run this again."
        nvidia-smi
        return 1
    fi
    mkdir -p "$(dirname "$2")"
    VLLM_USE_FLASHINFER_SAMPLER=0 "$HOME/env-vllm/bin/vllm" serve "$1" --served-model-name agent \
        --host 127.0.0.1 --port "$AGENT_PORT" --seed 0 --max-model-len 20480 --gpu-memory-utilization 0.95 \
        --max-num-seqs "$AGENT_WORKERS" --enable-auto-tool-choice --disable-log-stats "${@:3}" >> "$2" 2>&1 &
    SERVER_PID=$!
    echo "vLLM server started (pid $SERVER_PID, log $2); waiting until it is ready ..."
    for _ in $(seq 240); do
        if curl -sf "http://127.0.0.1:$AGENT_PORT/health" > /dev/null; then
            echo "server ready"
            return 0
        fi
        if ! kill -0 "$SERVER_PID" 2>/dev/null; then
            echo "the server stopped during startup; last lines of $2:"
            tail -40 "$2"
            SERVER_PID=
            return 1
        fi
        sleep 5
    done
    echo "server not ready after 20 min; last lines of $2:"
    tail -40 "$2"
    stop_server
    return 1
}

stop_server() {
    if [ -n "$SERVER_PID" ]; then
        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
        SERVER_PID=
    fi
}

run_agent() {   # run_agent <model> <run name> "<vllm serve args>" [extra args for reuse_bench.generate]
    if [ ! -x "$HOME/env-vllm/bin/vllm" ]; then
        echo "vLLM environment missing: run ./run.sh setup-vllm first"
        return 1
    fi
    # shellcheck disable=SC2086  # the serve args are a word list
    start_server "$1" "results/$2/server.log" $3
    # The agent client needs only the standard library, so it runs from .venv like the evaluation.
    bash scripts/run_experiment.sh "$1" "$2" --backend agent --conditions agent \
        --server-url "http://127.0.0.1:$AGENT_PORT/v1" --served-model-name agent --workers "$AGENT_WORKERS" "${@:4}"
    stop_server
}

ensure_gpu_free() {     # before an unattended run: stop the OpenCode server, refuse if the GPU stays busy
    if tmux has-session -t qwen 2>/dev/null; then
        echo "stopping the tmux session 'qwen' (OpenCode vLLM server) to free the GPU"
        tmux kill-session -t qwen
        sleep 15
    fi
    local used
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)
    if [ "${used:-0}" -gt 2000 ]; then
        echo "The GPU still uses $used MiB; stop whatever uses it (nvidia-smi below), then start again."
        nvidia-smi
        return 1
    fi
    echo "GPU free ($used MiB used)"
}

STATUS=()
run_step() {    # run_step <experiment> <hours>
    # The step runs in its own process group. If it is still running after <hours>, the whole group
    # (generation, tests, vLLM server) is killed, so a hang cannot keep the GPU busy all night. A failed
    # or killed step does not stop the next one; finished prompts are kept, so a re-run resumes.
    local name=$1 limit=$(($2 * 3600)) start=$SECONDS pid code
    echo "=== step '$name' started $(date '+%H:%M:%S'), time limit $2 h"
    setsid bash ./run.sh "$name" --inside &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        if ((SECONDS - start > limit)); then
            echo "=== step '$name' still running after $2 h: stopping it and everything it started"
            kill -TERM -- "-$pid" 2>/dev/null || true
            sleep 60
            kill -KILL -- "-$pid" 2>/dev/null || true
            break
        fi
        sleep 30
    done
    if wait "$pid"; then code=0; else code=$?; fi
    local took="$(((SECONDS - start) / 60)) min"
    if ((SECONDS - start > limit)); then
        STATUS+=("$name: KILLED after $took (time limit)")
    elif [ "$code" -eq 0 ]; then
        STATUS+=("$name: ok ($took)")
    else
        STATUS+=("$name: FAILED with exit code $code ($took), see logs/$name.log")
    fi
    sleep 10    # let the GPU memory be released before the next step
}

finish_steps() {    # finish_steps <procedure>: print the status of every step, save it, push the logs
    echo "=== $1 finished $(date '+%Y-%m-%d %H:%M:%S')"
    printf '  %s\n' "${STATUS[@]}" | tee "logs/$1-status.txt"
    bash scripts/push_logs.sh || echo "could not push logs"
}

experiment() {
    case "$1" in
        qwen)     run "$QWEN" qwen7b-v1 ;;
        deepseek) run "$DEEPSEEK" deepseek67b-v1 ;;
        position)   # helper always first / always last among the oracle snippets, both models
            run "$QWEN" qwen7b-v1 --conditions oracle_first,oracle_last
            run "$DEEPSEEK" deepseek67b-v1 --conditions oracle_first,oracle_last ;;
        setup-vllm) bash scripts/setup_vllm.sh ;;
        qwen3coder) run_vllm "$QWEN3_CODER" qwen3coder30b-v1 ;;
        qwen38)     run_vllm "$QWEN38" qwen38-27b-v1 $QWEN38_ARGS ;;
        new-models) # both 2025-26 models, one after the other
            run_vllm "$QWEN3_CODER" qwen3coder30b-v1
            run_vllm "$QWEN38" qwen38-27b-v1 $QWEN38_ARGS ;;
        renamed)    # contamination check: helper under a neutral name in the prompt, main conditions
            CONDITIONS=none,bm25,oracle,file run_vllm "$QWEN3_CODER" qwen3coder30b-renamed --rename-helper
            CONDITIONS=none,bm25,oracle,file run_vllm "$QWEN38" qwen38-27b-renamed $QWEN38_ARGS --rename-helper ;;
        dense)      # C2: dense retrieval (rankings in data/retrieval/dense_rankings.json), all four models,
                    # added to the main runs like the position ablation
            experiment dense-qwen7b
            experiment dense-deepseek
            experiment dense-qwen3coder
            experiment dense-qwen38 ;;
        dense-qwen7b)     run "$QWEN" qwen7b-v1 --conditions dense ;;
        dense-deepseek)   run "$DEEPSEEK" deepseek67b-v1 --conditions dense ;;
        dense-qwen3coder) CONDITIONS=dense run_vllm "$QWEN3_CODER" qwen3coder30b-v1 ;;
        dense-qwen38)     CONDITIONS=dense run_vllm "$QWEN38" qwen38-27b-v1 $QWEN38_ARGS ;;
        agent-smoke) # C3 check: 2 tasks x 2 instructions per model, ~10 min in total
            experiment agent-smoke-qwen3coder
            experiment agent-smoke-qwen38 ;;
        agent-smoke-qwen3coder) run_agent "$QWEN3_CODER" agent-smoke-qwen3coder "$QWEN3_CODER_SERVE" --limit 2 ;;
        agent-smoke-qwen38)     run_agent "$QWEN38" agent-smoke-qwen38 "$QWEN38_SERVE" --limit 2 --no-thinking ;;
        agent)      # C3: agentic search, the two 2025-26 models (the 7B models are weak at tool calling)
            experiment agent-qwen3coder
            experiment agent-qwen38 ;;
        agent-qwen3coder) run_agent "$QWEN3_CODER" qwen3coder30b-agent "$QWEN3_CODER_SERVE" ;;
        agent-qwen38)     run_agent "$QWEN38" qwen38-27b-agent "$QWEN38_SERVE" --no-thinking ;;
        c2c3)       # unattended: every C2 and C3 step, each with a time limit; see run_step
            ensure_gpu_free
            run_step dense-qwen7b 3
            run_step dense-deepseek 3
            run_step dense-qwen3coder 2
            run_step dense-qwen38 2
            run_step agent-smoke-qwen3coder 1
            run_step agent-smoke-qwen38 1
            for model in qwen3coder qwen38; do
                hours=6; [ "$model" = qwen38 ] && hours=10
                if .venv/bin/python scripts/check_agent_smoke.py "results/agent-smoke-$model"; then
                    run_step "agent-$model" "$hours"
                else
                    STATUS+=("agent-$model: SKIPPED, smoke check failed")
                fi
            done
            finish_steps c2c3 ;;
        decision)   # unattended: hint and self-check, all four models, added to the main runs; the two
                    # vLLM models first (fast), so their results are in even if the GPU is needed early
            ensure_gpu_free
            run_step decision-qwen3coder 2
            run_step decision-qwen38 3
            run_step decision-qwen7b 4
            run_step decision-deepseek 5
            finish_steps decision ;;
        decision-qwen3coder) CONDITIONS=$DECISION_CONDITIONS run_vllm "$QWEN3_CODER" qwen3coder30b-v1 ;;
        decision-qwen38)     CONDITIONS=$DECISION_CONDITIONS run_vllm "$QWEN38" qwen38-27b-v1 $QWEN38_ARGS ;;
        decision-qwen7b)     run "$QWEN" qwen7b-v1 --conditions "$DECISION_CONDITIONS" ;;
        decision-deepseek)   run "$DEEPSEEK" deepseek67b-v1 --conditions "$DECISION_CONDITIONS" ;;
        *) return 1 ;;
    esac
}

usage() {
    cat <<'EOF'
usage: ./run.sh <experiment>

  qwen       main conditions, Qwen2.5-Coder-7B        (~4-5 h)
  deepseek   main conditions, deepseek-coder-6.7b     (~4-5 h)
  position   helper first/last in the oracle context,
             both models                              (~2 h per model)

  setup-vllm  one-time: vLLM in ~/env-vllm (~/env stays untouched)
  qwen3coder  Qwen3-Coder-30B-A3B (4-bit), all six conditions, vLLM
  qwen38      Qwen3.8-27B (4-bit, thinking off), all six conditions, vLLM
  new-models  qwen3coder, then qwen38
  renamed     contamination check: both new models with the helper
              renamed in the prompt (~15 min + ~2.5 h)

  c2c3         everything below, unattended (overnight, ~10-14 h): each
               step with a time limit, full agent runs only after a
               passing smoke check, status in logs/c2c3-status.txt
  dense        C2: dense retrieval, all four models, added to the
               main runs (~1 h + 1 h + 30 min + 45 min)
  agent-smoke  C3 check: agentic search on 2 tasks per model (~10 min)
  agent        C3: agentic search, Qwen3-Coder then Qwen3.8
               (~2-3 h + ~4-6 h); stop other vLLM servers first
  (single steps: dense-qwen7b, dense-deepseek, dense-qwen3coder,
   dense-qwen38, agent-smoke-qwen3coder, agent-smoke-qwen38,
   agent-qwen3coder, agent-qwen38)

  decision     decision step, unattended (~5-7 h), all four models
               added to the main runs: oracle_hint (the helper named
               outright) and bm25_check (the model checks its own BM25
               answer for re-implemented code); order qwen3coder,
               qwen38, qwen7b, deepseek; status in logs/decision-status.txt
  (single steps: decision-qwen3coder, decision-qwen38,
   decision-qwen7b, decision-deepseek)

Finished parts are skipped, so re-running the same experiment resumes it.
EOF
}

NAME=${1:-}
if [ -n "$NAME" ] && [ "${2:-}" != "--pulled" ] && ! grep -q "^        $NAME)" "$0"; then
    # A new experiment may exist only in the newest code: update, then check again with that version.
    git pull --ff-only -q && exec bash ./run.sh "$NAME" --pulled
fi
[ "${2:-}" = "--pulled" ] && set -- "$NAME"
if [ -z "$NAME" ] || ! grep -q "^        $NAME)" "$0"; then
    usage
    exit 1
fi

if [ "${2:-}" != "--inside" ]; then
    # Update the code first, then start a fresh copy of this script in tmux.
    git pull --ff-only || echo "warning: git pull failed, running with local code"
    if tmux has-session -t "$NAME" 2>/dev/null; then
        echo "'$NAME' is already running; showing it (detach: Ctrl-b, then d)"
        exec tmux attach -t "$NAME"
    fi
    exec tmux new -s "$NAME" "bash ./run.sh $NAME --inside; echo; echo 'finished - press Enter to close'; read"
fi

# Keep everything this run prints, in case the tmux window is gone by the time you look.
mkdir -p logs
exec > >(tee -a "logs/$NAME.log") 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') starting '$NAME' (code $(git rev-parse --short HEAD))"
on_exit() {
    local code=$1
    stop_server     # an agent run that failed must not leave its vLLM server holding the GPU
    echo "=== $(date "+%Y-%m-%d %H:%M:%S") stopped with exit code $code"
    # A failed run pushes nothing else; push the log so the error can be read on GitHub.
    [ "$code" -eq 0 ] || bash scripts/push_logs.sh || echo "could not push logs"
}
trap 'on_exit $?' EXIT
experiment "$NAME"
echo "experiment '$NAME' done"
