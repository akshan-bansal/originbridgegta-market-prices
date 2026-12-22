FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
RUN pip install --no-cache-dir .
ENV IAES_AUTO_CREATE=0
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn iaes.api.main:app --host 0.0.0.0 --port 8000"]
