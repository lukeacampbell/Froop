#!/bin/sh
# OPS-T06: install TeX Live from CTAN without a build that can hang on one slow mirror.
# The CI job that builds the Renderer image once hung on whichever mirror mirror.ctan.org picked, so:
# mirrors are pinned and tried in order (mirror.ctan.org, which redirects, comes last); each download
# and the install are bounded by a timeout; and the whole list is tried CTAN_ATTEMPTS times. The
# mirror that worked is written to /tmp/ctan-mirror, so the later `tlmgr install` uses the same one
# (one TeX Live snapshot). If every attempt fails, the build fails with a message.
#   CTAN_MIRRORS    space-separated mirror roots (default below)
#   CTAN_ATTEMPTS   rounds over the list (default 2)
set -eu
mirrors="${CTAN_MIRRORS:-https://mirrors.mit.edu/CTAN https://ctan.math.illinois.edu https://mirror.ctan.org}"
attempts="${CTAN_ATTEMPTS:-2}"

attempt=1
while [ "$attempt" -le "$attempts" ]; do
    for mirror in $mirrors; do
        echo "TeX Live install: attempt $attempt of $attempts from $mirror"
        rm -rf /tmp/install-tl/* /opt/texlive
        if timeout 120 wget -q --tries=2 --timeout=30 -O install-tl-unx.tar.gz \
                "$mirror/systems/texlive/tlnet/install-tl-unx.tar.gz" \
            && tar -xzf install-tl-unx.tar.gz --strip-components=1 \
            && timeout 1500 perl ./install-tl --profile=/tmp/texlive.profile \
                --location "$mirror/systems/texlive/tlnet"; then
            echo "$mirror" > /tmp/ctan-mirror
            exit 0
        fi
        echo "TeX Live install from $mirror failed or timed out" >&2
    done
    attempt=$((attempt + 1))
done
echo "TeX Live could not be installed from any of: $mirrors" >&2
exit 1
