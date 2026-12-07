#!/bin/sh
# OPS-T06: install the packages the Froop template needs beyond the basic scheme (DEL-T01 criterion 3),
# from the same mirror install-texlive.sh used (one TeX Live snapshot). Each try is bounded by a
# timeout, and there are three tries, so a stalled mirror fails the build instead of hanging it.
set -eu
repository="$(cat /tmp/ctan-mirror)/systems/texlive/tlnet"
attempt=1
until timeout 600 tlmgr --repository "$repository" install "$@"; do
    if [ "$attempt" -ge 3 ]; then
        echo "tlmgr install failed three times from $repository" >&2
        exit 1
    fi
    attempt=$((attempt + 1))
done
