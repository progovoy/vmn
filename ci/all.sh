#!/usr/bin/env bash
# Run the checks as a Muster pipeline (ci/pipeline.py) and print one summary.
#
#   ci/all.sh           the full run, on the commit checked out here, in a checkout
#                       of its own. Passing its tests lets the commit be pushed to master
#   ci/all.sh --fast    lint, typecheck and the quick suites, on this folder as it is
#   ci/all.sh --resume  the last full run again: only the stages that did not pass
#   ci/all.sh --ui      these runs in Muster's web page, live, until Ctrl-C
#   SKIP="lint typecheck" ci/all.sh    leave stages out by name (a test stage left
#                       out clears no push)
exec python3 "$(dirname "$0")/run_checks.py" "$@"
