FROM public.ecr.aws/lambda/python:3.12
COPY services/scraper/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target ${LAMBDA_TASK_ROOT}
COPY libs/froop_keys ${LAMBDA_TASK_ROOT}/froop_keys
COPY services/scraper/description_text.py services/scraper/jobicy.py services/scraper/dynamo_discovery.py services/scraper/handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.lambda_handler"]
