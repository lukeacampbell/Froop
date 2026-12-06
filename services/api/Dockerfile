# WEB-T03: the `api` image (OPS-004). OPS-T05: built FROM the shared base image (libs/froop_runtime),
# which already holds libs/ and boto3. Build from the repository root with scripts/build_images.py, or:
#   docker build --platform linux/amd64 -f libs/froop_runtime/Dockerfile -t froop-base:local .
#   docker build --platform linux/amd64 -f services/api/Dockerfile -t froop-api .
ARG BASE_IMAGE=froop-base:local
FROM ${BASE_IMAGE}
COPY services/api/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target ${LAMBDA_TASK_ROOT}
COPY services/api/froop_api ${LAMBDA_TASK_ROOT}/froop_api
COPY services/api/handler.py ${LAMBDA_TASK_ROOT}/
# OPS-T05 criterion 3: the function fails at start-up when one of these is missing.
ENV FROOP_REQUIRED_ENV="TABLE_NAME,USER_POOL_ID,UPLOADS_BUCKET"
CMD ["handler.handler"]
