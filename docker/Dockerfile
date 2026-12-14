FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY kg_builder /app/kg_builder
COPY graph_db /app/graph_db
COPY text2cypher /app/text2cypher
COPY visualization /app/visualization

ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "unittest", "discover", "-s", "kg_builder/tests", "-v"]
