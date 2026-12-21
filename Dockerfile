FROM python:3.12-slim
WORKDIR /workspace
COPY pyproject.toml requirements.txt README.md ./
COPY app ./app
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY data ./data
RUN useradd --create-home appuser && chown -R appuser:appuser /workspace
USER appuser
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
