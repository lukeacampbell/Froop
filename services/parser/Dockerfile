# EB-T07 criterion 1: a small image, with Python and the package only: no TeX, no OCR (OPS-004).
# OPS-T05: built FROM the shared base image (libs/froop_runtime), which already holds libs/.
# Build from the repository root with scripts/build_images.py, or:  docker build -f services/parser/Dockerfile -t froop-parser .
ARG BASE_IMAGE=froop-base:local
FROM ${BASE_IMAGE}
COPY services/parser/*.py ${LAMBDA_TASK_ROOT}/
COPY services/parser/prompts ${LAMBDA_TASK_ROOT}/prompts
RUN rm -f ${LAMBDA_TASK_ROOT}/test_*.py ${LAMBDA_TASK_ROOT}/conftest.py
# OPS-T05 criterion 3: the function fails at start-up when one of these is missing.
ENV FROOP_REQUIRED_ENV="TABLE_NAME,UPLOADS_BUCKET,BEDROCK_MODEL_PARSER_LEFTOVERS,COST_CAP_USER_PER_HOUR,COST_CAP_PLATFORM_PER_HOUR,COST_CAP_PLATFORM_PER_DAY"
CMD ["handler.lambda_handler"]
