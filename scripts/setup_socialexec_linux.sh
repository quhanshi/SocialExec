#!/usr/bin/env bash
# Prepare dedicated Linux environments and run only the scripted, no-wallet smoke test.
set -euo pipefail
cd "$(dirname "$0")/.."
benchmark="${1:-rhs}"
case "$benchmark" in rhs|ct|hanabi|all|qwen4) ;; *) echo "usage: bash $0 [rhs|ct|hanabi|all|qwen4]" >&2; exit 2 ;; esac
[[ "$(uname -s)" == Linux ]] || { echo "Run this in the target Linux sandbox." >&2; exit 2; }

if [[ "$benchmark" == qwen4 ]]; then
    benchmark=all
    export SOCIALRSI_SANDBOX="${SOCIALRSI_SANDBOX:-docker}"
    case "$SOCIALRSI_SANDBOX" in
        docker) docker image inspect socialexec-ci:py312 socialexec-hle:54e7959 --format '{{.Id}}' ;;
        linux) command -v bwrap >/dev/null || { echo "Linux Bash workspaces require bwrap." >&2; exit 2; } ;;
        *) echo "Qwen4 Bash workspaces require docker or linux." >&2; exit 2 ;;
    esac
    # The portable package includes both upstream checkouts as local git bundles.
    for repo in external/Theory-of-Mind-in-LLMs external/hanabi-learning-environment; do
        if [[ ! -e "$repo" && -f "$repo.bundle" ]]; then
            git clone -q "$repo.bundle" "$repo"
        fi
    done
fi

# Existing upstream checkouts are read only. Never reset or replace a researcher's tree.
if [[ "$benchmark" == ct || "$benchmark" == all ]]; then
    if [[ ! -f external/Theory-of-Mind-in-LLMs/boards_50.json ]]; then
        echo "Missing external/Theory-of-Mind-in-LLMs at 21fcdb9. See docs/benchmarks_5tom/Linux沙箱.md." >&2
        exit 2
    fi
fi
if [[ "${SOCIALRSI_SANDBOX:-linux}" != docker && ( "$benchmark" == hanabi || "$benchmark" == all ) ]]; then
    if [[ ! -f external/hanabi-learning-environment/hanabi_learning_environment/pyhanabi.cc ]]; then
        echo "Missing external/hanabi-learning-environment at 54e7959. See docs/benchmarks_5tom/Linux沙箱.md." >&2
        exit 2
    fi
    command -v g++ >/dev/null || { echo "Hanabi requires g++." >&2; exit 2; }
fi

base="$PWD/.cache/socialrsi-linux"
export SOCIALRSI_SANDBOX="${SOCIALRSI_SANDBOX:-linux}" PYTHONPATH="$PWD/src"
case "$SOCIALRSI_SANDBOX" in
    linux|wasm) ;;
    docker) [[ "${1:-}" == qwen4 ]] || { echo "Docker setup is available for qwen4 only." >&2; exit 2; } ;;
    *) echo "Unknown sandbox: $SOCIALRSI_SANDBOX" >&2; exit 2 ;;
esac
mkdir -p "$base"
install_venv() {
    local target="$1"
    shift
    if [[ ! -x "$target/bin/python" && -e "$target" ]]; then
        echo "Cannot use existing non-Linux environment at $target." >&2
        exit 2
    fi
    if command -v uv >/dev/null; then
        [[ -x "$target/bin/python" ]] || uv venv --python 3.12 "$target"
        uv pip install --python "$target/bin/python" "$@"
    else
        [[ -x "$target/bin/python" ]] || python3.12 -m venv "$target"
        "$target/bin/python" -m pip install "$@"
    fi
}

host=( 'httpx[socks]>=0.27' 'openai>=1.50' 'pydantic>=2.9' pyyaml rich tqdm
       'pytest==9.1.1' 'pluggy==1.6.0' 'iniconfig==2.3.0' 'packaging==26.3' 'pygments==2.21.0' )
if [[ "${1:-}" == qwen4 ]]; then
    host+=('plotext==6.1.0' 'pytest-asyncio==1.5.0')
fi
if [[ "$benchmark" == hanabi || "$benchmark" == all ]]; then
    host+=(cffi 'numpy>=2')
fi
if [[ "$SOCIALRSI_SANDBOX" == wasm ]]; then
    host+=('wasi-python==0.1.8' 'wasmtime==51.0.0')
    export WASI_PYTHON_CACHE="${WASI_PYTHON_CACHE:-$base/wasm-cache}"
    mkdir -p -m 700 "$WASI_PYTHON_CACHE"
fi
install_venv "$base/host" "${host[@]}"
py="$base/host/bin/python"
if [[ "${1:-}" != qwen4 ]]; then
    "$py" -B -c 'from socialrsi.workspace.linux_sandbox import check_python; check_python()'
fi
if [[ "$benchmark" == rhs || "$benchmark" == all ]]; then
    # Keep the upstream opponent's NumPy pin out of the main Python environment.
    rhs="$base/rhs"
    # The Docker bridge resolves its isolated opponent at this fixed location.
    if [[ "$SOCIALRSI_SANDBOX" == docker ]]; then rhs="$PWD/.cache/rhs_tomsup_141"; fi
    install_venv "$rhs" 'tomsup==1.4.1' 'numpy==1.26.4' 'scipy==1.17.1' 'pandas==3.0.6'
    export SOCIALRSI_TOMSUP_PYTHON="$rhs/bin/python"
fi
if [[ "$SOCIALRSI_SANDBOX" != docker && ( "$benchmark" == hanabi || "$benchmark" == all ) ]]; then
    "$py" -B -m socialrsi.adapters.benchmarks.hanabi.linux_hle
fi
if [[ "${1:-}" == qwen4 ]]; then
    "$py" -B -c 'from socialrsi.experiments.socialexec_study import design; design.environment(design.games("pilot"))'
    echo "Full panel ready. Run bash scripts/qwen4_a.sh --full on A or bash scripts/qwen4_b.sh --full on B."
    exit 0
fi
"$py" -B -m socialrsi.experiments.socialexec_skill.shadow dry --benchmark "$benchmark"
echo "Run these in your shell from the repository root:"
echo 'source .cache/socialrsi-linux/host/bin/activate'
echo "export SOCIALRSI_SANDBOX=$SOCIALRSI_SANDBOX PYTHONPATH=\"\$PWD/src\""
if [[ "$SOCIALRSI_SANDBOX" == wasm ]]; then
    printf 'export WASI_PYTHON_CACHE=%q\n' "$WASI_PYTHON_CACHE"
fi
if [[ "$benchmark" == rhs || "$benchmark" == all ]]; then
    echo 'export SOCIALRSI_TOMSUP_PYTHON="$PWD/.cache/socialrsi-linux/rhs/bin/python"'
fi
