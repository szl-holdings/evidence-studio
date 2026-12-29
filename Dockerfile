# Evidence Studio — merge sink hologram. One writer. Not a flagship.
FROM mirror.gcr.io/library/python:3.15-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860
COPY space/server.py ./server.py
COPY space/durable_ledger.py ./durable_ledger.py
COPY space/calibration.py ./calibration.py
COPY space/index.html ./index.html
COPY space/hub_spaces.json ./hub_spaces.json
EXPOSE 7860
CMD ["python", "-u", "server.py"]

