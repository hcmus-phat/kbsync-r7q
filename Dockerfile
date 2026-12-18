FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY config.py scraper.py converter.py uploader.py main.py bot.py ask.py store_info.py ./

# Run as an unprivileged user; it only needs to write the Markdown output.
RUN useradd --create-home app && chown app /app
USER app

# `docker run IMAGE` and `docker run IMAGE main.py` both run the job once.
ENTRYPOINT ["python"]
CMD ["main.py"]
