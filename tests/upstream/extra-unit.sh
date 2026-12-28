#!/bin/sh
# Run only in a fresh container since Clar regenerates its test registry.
set -eu
cd /upstream
touch t/unit-tests/u-reftable-record.c
make -j4 prefix=/opt/git USE_LIBPCRE2=YesPlease CLAR_TEST_SUITES=u-reftable-record build-unit-tests >&2
t/unit-tests/bin/unit-tests
