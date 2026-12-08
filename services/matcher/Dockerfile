# JDM-T10: the Matcher Lambda image (no browser, no TeX). OPS-T05: built FROM libs/froop_runtime.
# Build from the repository root with scripts/build_images.py, or:
#   docker build --platform linux/amd64 -f services/matcher/Dockerfile -t froop-matcher .
ARG BASE_IMAGE=froop-base:local
FROM ${BASE_IMAGE}
COPY services/matcher/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"
COPY services/matcher/contracts/ ${LAMBDA_TASK_ROOT}/contracts/
COPY services/matcher/*.py ${LAMBDA_TASK_ROOT}/
RUN rm -f ${LAMBDA_TASK_ROOT}/test_*.py ${LAMBDA_TASK_ROOT}/conftest.py
# OPS-T05 criterion 3: the function fails at start-up when one of these is missing.
ENV FROOP_REQUIRED_ENV="TABLE_NAME,MATCH_QUEUE_URL,RENDER_QUEUE_URL,BEDROCK_MODEL_MATCHER,COST_CAP_USER_PER_HOUR,COST_CAP_PLATFORM_PER_HOUR,COST_CAP_PLATFORM_PER_DAY,BEDROCK_PRICING,BEDROCK_PRICING_VERSION"
CMD ["handler.lambda_handler"]
