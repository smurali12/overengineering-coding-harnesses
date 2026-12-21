#!/bin/bash
# Experiment 1: pilot ablation grid. Every (model, config, task) cell once, N at a time.
# The original run used bare model aliases (haiku, sonnet); their jobs were later renamed to
# haiku-5-5__* / sonnet-5-5__*, the models those aliases pointed to at the time.
# Usage: experiments/exp1_pilot_grid.sh [parallelism]   (env: TASKS_DIR, HARBOR, TASKS, MODELS)
TASKS_DIR=${TASKS_DIR:-$HOME/terminal-bench/tasks}
HARBOR=${HARBOR:-$(command -v harbor)}
cd "$(dirname "$0")/.." || exit 1
cfg() { case $1 in
  full) echo "";;
  no_plan) echo "--ak plan=false";;
  no_tips) echo "--ak tips=false";;
  no_truncate) echo "--ak truncate=false";;
  no_verify) echo "--ak verify=false";;
  bare) echo "--ak plan=false --ak tips=false --ak verify=false";;
esac; }
cells=()
for task in ${TASKS:-session-window-debug embedding-drift-monitor}; do
  for model in ${MODELS:-haiku-5-5 sonnet-5-5}; do
    for c in full no_plan no_tips no_truncate no_verify bare; do
      cells+=("$model|$c|$task|$(cfg $c)")
    done
  done
done
run_cell() {
  IFS='|' read -r model c task flags <<< "$1"
  name="${model}__${c}__${task}"
  if [ -f "jobs/$name/result.json" ] && grep -q '"finished_at": "' "jobs/$name/result.json"; then
    echo "skip $name"; return
  fi
  rm -rf "jobs/$name"
  # shellcheck disable=SC2086
  env -u ANTHROPIC_API_KEY HARBOR_TELEMETRY=0 PYTHONPATH="$PWD" "$HARBOR" run -p "$TASKS_DIR/$task" \
    -a ablation_agent:AblationAgent --ak model="claude-$model" $flags -o "$PWD/jobs" --job-name "$name" \
    > "logs/$name.log" 2>&1
  echo "done $name: $(grep -oE 'Mean: [0-9.]+' "logs/$name.log" | tail -1)"
}
export -f run_cell; export TASKS_DIR HARBOR
mkdir -p logs jobs
printf '%s\n' "${cells[@]}" | xargs -P "${1:-3}" -I{} bash -c 'run_cell "$@"' _ {}
