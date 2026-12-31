#!/bin/bash
# Offline test of the rollback.sh persist slice expectations. No hardware, no network.
cd "$(dirname "$0")" || exit 1
tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
export ART=$tmp ART_SUMS_SHA=unused EVID=$tmp
source ./common.sh
gcc -O2 -std=gnu11 -DHOST_TEST -o "$tmp/slices" test_rollback_slices.c || exit 1
fail=0
want() { # k expected
  local got; got=$(persist_slice "$1" $PERSIST_BAD)
  [ "$got" = "$2" ] || { echo "slice $1: got '$got' want '$2'"; fail=1; }
}
# This unit: offset length first_block blocks blocks_written bad_skipped
want 0 "0 8388608 0 64 64 2"
want 10 "83886080 8388608 640 64 62 2"
want 11 "92274688 3145728 704 24 24 2"
# Real layout, none, first block, slice boundary, slice 11 ends, several slices.
for bad in "$PERSIST_BAD" "" "0" "63 64" "639 640" "703 704" "727" "10 650 720"; do
  for k in $(seq 0 11); do persist_slice "$k" $bad; done | "$tmp/slices" $bad ||
    { echo "FAIL bad blocks: '$bad'"; fail=1; }
done
[ $fail = 0 ] && echo "rollback slice tests passed"
exit $fail
