FROM python:3.12-slim

WORKDIR /app
COPY server.py ./
COPY public ./public
RUN mkdir -p /var/data
ENV HOST=0.0.0.0
ENV PAPERPLAY_DB_FILE=/var/data/paperplay.sqlite3
EXPOSE 8000
CMD ["python", "server.py"]
