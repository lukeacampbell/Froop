# OPS-011: a small HTTP client, no browser. OPS-T05: built FROM the shared base image (libs/froop_runtime).
# Build from the repository root with scripts/build_images.py, or:
#   docker build --platform linux/amd64 -f services/scraper/Dockerfile -t froop-scraper .
ARG BASE_IMAGE=froop-base:local
FROM ${BASE_IMAGE}
COPY services/scraper/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt --target ${LAMBDA_TASK_ROOT}
COPY services/scraper/description_text.py services/scraper/jobicy.py services/scraper/dynamo_discovery.py services/scraper/handler.py ${LAMBDA_TASK_ROOT}/
# OPS-T05 criterion 3: the function fails at start-up when one of these is missing.
ENV FROOP_REQUIRED_ENV="TABLE_NAME,SCRAPE_QUEUE_URL"
CMD ["handler.lambda_handler"]
