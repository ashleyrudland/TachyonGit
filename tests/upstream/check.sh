#!/bin/sh
# Run from the project root after building tests/upstream/Dockerfile.
set -eu
: "${1:?usage: sh tests/upstream/check.sh NEW_OUTPUT_DIRECTORY}"
mkdir "$1"
out=$(cd "$1" && pwd -P)
image=tachyongit-upstream:v254-arm64
box=
cleanup () {
    if test -n "$box"; then docker stop -t 1 "$box" >/dev/null; box=; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
docker run --rm --pull=never --network none -i "$image" sh < tests/upstream/extra-unit.sh > "$out/extra-unit.tap"
# Serial controls avoid competing with another complete test matrix.
for mode in stock client
do
    dest="$out/$mode"
    mkdir "$dest"
    box=$(docker run --rm -d --init --pull=never --network none --shm-size=1g "$image" sleep infinity)
    docker cp tests/upstream/run.py "$box:/tmp/run.py"
    docker exec "$box" python3 -u /tmp/run.py "$mode" --prepare
    docker exec -i "$box" sh < tests/upstream/extras.sh
    # Keep evidence when any assertion fails. compare.py checks completeness
    # and returns a non-zero status for any unexpected failures.
    docker exec "$box" python3 -u /tmp/run.py "$mode" --jobs "${JOBS:-6}" || test "$?" = 1
    docker exec "$box" sh -ec 'cd /results && tar -cf - all/*.json all/*.tap all/test-results/*.counts extras/*.tap extras/test-results/*.counts lint.log' > "$dest/evidence.tar"
    tar -xf "$dest/evidence.tar" -C "$dest"
    cleanup
done
python3 -B tests/upstream/compare.py --stock "$out/stock" --client "$out/client" \
   --extra-unit "$out/extra-unit.tap" --output "$out/comparison.json"
