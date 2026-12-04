# DEL-T07 criterion 1: the Notifier's own small image (no TeX). Build from the repository root:
#   docker build -f services/notifier/Dockerfile -t froop-notifier .
FROM public.ecr.aws/lambda/python:3.12
COPY services/notifier/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY services/notifier/*.py ${LAMBDA_TASK_ROOT}/
RUN rm -f ${LAMBDA_TASK_ROOT}/test_*.py
CMD ["handler.lambda_handler"]
