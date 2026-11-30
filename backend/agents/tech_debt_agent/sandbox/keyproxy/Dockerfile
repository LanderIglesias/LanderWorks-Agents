# keyproxy: guarda la clave de Anthropic fuera del sandbox y corta al pasar el tope de gasto.
# Versiones = las del .venv con las que pasan tests/tech_debt_agent/test_keyproxy.py.
FROM python:3.12-slim
RUN pip install --no-cache-dir starlette==1.3.1 uvicorn==0.49.0 httpx==0.28.1 \
    && useradd --uid 10002 --no-create-home --shell /usr/sbin/nologin keyproxy
COPY app.py /app/app.py
USER keyproxy
EXPOSE 8080 8081
CMD ["python", "/app/app.py"]
