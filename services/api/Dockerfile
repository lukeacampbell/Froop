# WEB-T03: the `api` image (OPS-004). Build from the repository root:
#   docker build --platform linux/amd64 -f services/api/Dockerfile -t froop-api .
FROM public.ecr.aws/lambda/python:3.12
COPY services/api/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target ${LAMBDA_TASK_ROOT}
# Shared packages the API imports (libs/). The key builders arrived with WEB-T05.
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY libs/experience_bank ${LAMBDA_TASK_ROOT}/experience_bank
COPY services/api/froop_api ${LAMBDA_TASK_ROOT}/froop_api
COPY services/api/handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.handler"]
