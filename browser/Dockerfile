FROM mcr.microsoft.com/playwright/python:v1.49.1-noble
ENV PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends tor curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir playwright==1.49.1 flask gunicorn
WORKDIR /app
COPY . /app
EXPOSE 8200
CMD ["/app/entrypoint.sh"]
