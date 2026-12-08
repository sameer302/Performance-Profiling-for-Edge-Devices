#!/usr/bin/env bash
# Example launcher script for measure.py. Give setup.py the path of a script
# like this one when your workload needs more than one command.
#
# Core pinning and thread counts are your choice (see GUIDE.md). Examples:
#   taskset -c 1-3 python3 infer.py          # leave core 0 to the profiler
#   taskset -c 0-3 python3 infer.py          # all four cores
#   OMP_NUM_THREADS=3 ...                    # match library threads to pinned cores
#
# The profiler stops this script with SIGINT. 'exec' replaces bash with the
# Python process, so the signal reaches Python directly.

cd "$(dirname "$0")"
export OMP_NUM_THREADS=3
exec taskset -c 1-3 python3 dummy_workload.py --work-ms 80 --out-dir logs
