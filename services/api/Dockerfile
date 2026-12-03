# WEB-T03: the `api` image (OPS-004). Build from the repository root:
#   docker build --platform linux/amd64 -f services/api/Dockerfile -t froop-api .
FROM public.ecr.aws/lambda/python:3.12
COPY services/api/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target ${LAMBDA_TASK_ROOT}
COPY services/api/froop_api ${LAMBDA_TASK_ROOT}/froop_api
COPY services/api/handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.handler"]
