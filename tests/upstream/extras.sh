#!/bin/sh
set -eu
cd /upstream
export GIT_TEST_INSTALLED=/results/bin GIT_TEST_EXEC_PATH=/results/exec
export PATH="/results/bin:/opt/git/bin:$PATH" TACHYON_GIT=/opt/git/bin/git
export TEST_OUTPUT_DIRECTORY=/results/extras
mkdir -p "$TEST_OUTPUT_DIRECTORY"
make -C t -j3 test-lint check-chainlint check-meson > /results/lint.log 2>&1 || { tail -18 /results/lint.log; exit 1; }
echo "Test lint and chainlint passed"
make -C contrib/diff-highlight
make -C contrib/subtree
ln -sf /upstream/contrib/subtree/git-subtree /results/exec/git-subtree
for group in diff-highlight subtree
do
    (
        cd "/upstream/contrib/$group/t"
        for suite in t[0-9][0-9][0-9][0-9]-*.sh
        do
            GIT_CONFIG=.git/config sh "./$suite" > "$TEST_OUTPUT_DIRECTORY/$suite.tap" 2>&1 ||
                { tail -20 "$TEST_OUTPUT_DIRECTORY/$suite.tap"; exit 1; }
            tail -2 "$TEST_OUTPUT_DIRECTORY/$suite.tap"
        done
    )
done
