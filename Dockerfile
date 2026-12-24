FROM python:3.14-slim

LABEL org.opencontainers.image.source=https://github.com/harshvani01/stock-analyser
# The daily check runs at 8:00 in this time zone.
ENV TZ=Asia/Kolkata PYTHONUNBUFFERED=1

WORKDIR /app
COPY analyser analyser

# Your files, key and results are kept here, so mount a volume on it.
RUN useradd --uid 1000 --no-create-home app && install -d -o app -g app /data
USER app
VOLUME /data

EXPOSE 8000
CMD ["python", "-m", "analyser.web", "--host", "0.0.0.0", "--data", "/data"]
