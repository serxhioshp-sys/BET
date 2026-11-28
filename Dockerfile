FROM python:3.12-slim

WORKDIR /app
COPY server.py index.html ./
RUN mkdir -p /var/data
ENV HOST=0.0.0.0
ENV PAPERPLAY_DATA_FILE=/var/data/paperplay-data.json
EXPOSE 8000
CMD ["python", "server.py"]
