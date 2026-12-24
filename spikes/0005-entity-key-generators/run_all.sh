#!/bin/sh
# M2 -> M3 -> M4 -> M5 on the durable profile, resumable (throwaway).
# A mode that gives up on one cell ("no quiet run in 5 tries") is started again with --resume
# after a pause, up to 20 times; the gate and its thresholds are unchanged.
cd "$(dirname "$0")/../.."
export SPIKE_QUIET_MAX_WAIT_S=${SPIKE_QUIET_MAX_WAIT_S:-21600}
S=spikes/0005-entity-key-generators/load.py
for m in fk window lti open; do
  n=0
  until uv run python $S $m --port 26433 --resume; do
    n=$((n + 1))
    if [ "$n" -ge 20 ]; then echo "GAVE UP on $m"; exit 1; fi
    echo "# restart $n of $m after a 300 s pause ($(date))"
    sleep 300
  done
done
echo "ALL DONE"
