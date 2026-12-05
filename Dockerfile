# FastAPI risk + AI service (stress test, grounded Q&A, ReAct agent with regulation RAG).
# Build:  docker build -t vn-market-risk-api .
# Run:    docker run --rm -p 8000:8000 --env-file .env vn-market-risk-api
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AI_LOG_LEVEL=INFO

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .
# Bundle + committed RAG index ship with the image; the bundle is rebuilt from the committed dataset.
RUN python scripts/build_dashboard_data.py

RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
