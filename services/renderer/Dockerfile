# The Renderer image (DEL-T01 criterion 5, DEL-T07): the only image with TeX (OPS-003).
# Amazon Linux 2023 ships no TeX packages, so TeX Live is installed from CTAN in a
# build stage, with the basic scheme plus only what the Froop template uses
# (DEL-T01 criterion 3), then copied into the Lambda Python image.
# Build from the repository root:
#   docker build --platform linux/amd64 -f services/renderer/Dockerfile -t froop-renderer .

FROM public.ecr.aws/amazonlinux/amazonlinux:2023 AS tex
RUN dnf install -y perl perl-Digest-MD5 perl-File-Find perl-FindBin perl-Getopt-Long perl-Time-HiRes \
        tar gzip xz wget findutils fontconfig && dnf clean all
WORKDIR /tmp/install-tl
COPY services/renderer/texlive.profile /tmp/texlive.profile
RUN wget -q https://mirror.ctan.org/systems/texlive/tlnet/install-tl-unx.tar.gz \
    && tar -xzf install-tl-unx.tar.gz --strip-components=1 \
    && perl ./install-tl --profile=/tmp/texlive.profile --location https://mirror.ctan.org/systems/texlive/tlnet
ENV PATH=/opt/texlive/bin/x86_64-linux:$PATH
# Packages the template needs beyond the basic scheme (DEL-T01 criterion 3). The basic
# scheme already has latexsym (in LaTeX's base fonts), color and verbatim (graphics,
# tools), tabularx, hyperref, fancyhdr, babel-english, and glyphtounicode (pdftex).
RUN tlmgr install preprint titlesec marvosym enumitem \
    && fmtutil-sys --all > /dev/null && updmap-sys > /dev/null \
    && rm -rf /opt/texlive/tlpkg/backups /opt/texlive/texmf-dist/doc /opt/texlive/texmf-dist/source

FROM public.ecr.aws/lambda/python:3.12
COPY --from=tex /opt/texlive /opt/texlive
# Only /tmp is writable in Lambda: TeX's caches and the output go there (DEL-T01 criterion 5).
ENV PATH=/opt/texlive/bin/x86_64-linux:$PATH \
    TEXMFVAR=/tmp/texmf-var \
    TEXMFCACHE=/tmp/texmf-cache \
    TEXMFCONFIG=/tmp/texmf-config \
    TEXMFHOME=/tmp/texmf-home
COPY libs/experience_bank ${LAMBDA_TASK_ROOT}/experience_bank
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY services/renderer/*.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.lambda_handler"]
