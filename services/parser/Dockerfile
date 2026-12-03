# EB-T07 criterion 1: a small image, with Python and the package only: no TeX, no OCR (OPS-004).
# Build from the repository root:  docker build -f services/parser/Dockerfile -t froop-parser .
FROM public.ecr.aws/lambda/python:3.12
COPY libs/experience_bank ${LAMBDA_TASK_ROOT}/experience_bank
COPY libs/froop_budget/__init__.py ${LAMBDA_TASK_ROOT}/froop_budget/__init__.py
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY services/parser/*.py ${LAMBDA_TASK_ROOT}/
COPY services/parser/prompts ${LAMBDA_TASK_ROOT}/prompts
RUN rm -rf ${LAMBDA_TASK_ROOT}/test_*.py ${LAMBDA_TASK_ROOT}/conftest.py ${LAMBDA_TASK_ROOT}/experience_bank/test_*.py \
        ${LAMBDA_TASK_ROOT}/experience_bank/samples ${LAMBDA_TASK_ROOT}/froop_keys/test_*.py
CMD ["handler.lambda_handler"]
