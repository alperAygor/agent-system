FROM python:3.11-slim

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn httpx pydantic cachetools

COPY search_api.py /app/search_api.py

EXPOSE 8090
CMD ["uvicorn", "search_api:app", "--host", "0.0.0.0", "--port", "8090"]
