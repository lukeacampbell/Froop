# OPS-T05 criterion 1: the shared base image (OPS-004): the Lambda Python runtime plus the
# shared libs/ packages, built first. Each function's image starts FROM it and adds only its own
# code and dependencies. Build from the repository root (scripts/build_images.py does this):
#   docker build --platform linux/amd64 -f libs/froop_runtime/Dockerfile -t froop-base:local .
FROM public.ecr.aws/lambda/python:3.12
COPY libs/froop_runtime/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target "${LAMBDA_TASK_ROOT}"
COPY libs/froop_runtime/__init__.py libs/froop_runtime/__main__.py ${LAMBDA_TASK_ROOT}/froop_runtime/
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY libs/froop_budget ${LAMBDA_TASK_ROOT}/froop_budget
COPY libs/experience_bank ${LAMBDA_TASK_ROOT}/experience_bank
# Tests, fixtures, and docs stay out of every image.
RUN find ${LAMBDA_TASK_ROOT}/froop_keys ${LAMBDA_TASK_ROOT}/froop_budget ${LAMBDA_TASK_ROOT}/experience_bank \
        \( -name 'test_*.py' -o -name 'conftest.py' -o -name '*.md' \) -delete \
    && rm -rf ${LAMBDA_TASK_ROOT}/experience_bank/samples ${LAMBDA_TASK_ROOT}/experience_bank/contracts
COPY libs/froop_runtime/entrypoint.sh /froop-entrypoint.sh
RUN chmod 755 /froop-entrypoint.sh
# Each image sets its own CMD (the handler) and FROOP_REQUIRED_ENV.
ENTRYPOINT ["/froop-entrypoint.sh"]
