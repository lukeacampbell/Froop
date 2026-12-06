# DEL-T07 criterion 1: the Notifier's own small image (no TeX). OPS-T05: built FROM the shared base
# image (libs/froop_runtime). Build from the repository root with scripts/build_images.py, or:
#   docker build --platform linux/amd64 -f services/notifier/Dockerfile -t froop-notifier .
ARG BASE_IMAGE=froop-base:local
FROM ${BASE_IMAGE}
COPY services/notifier/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"
COPY services/notifier/*.py ${LAMBDA_TASK_ROOT}/
RUN rm -f ${LAMBDA_TASK_ROOT}/test_*.py
# OPS-T05 criterion 3: the function fails at start-up when one of these is missing.
ENV FROOP_REQUIRED_ENV="TABLE_NAME,RESUMES_BUCKET,SES_SENDER_ADDRESS,SIGNING_KEY_SECRET_ARN,CLOUDFRONT_KEY_PAIR_ID,RESUME_LINK_DOMAIN,DIGEST_LINK_TTL_SECONDS"
CMD ["handler.lambda_handler"]
