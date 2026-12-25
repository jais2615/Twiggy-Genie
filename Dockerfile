FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY data data
COPY container_start.py planner.py main.py index.html run ./
ENV DB=/store/state/twiggy.db
EXPOSE 8000
CMD ["python","container_start.py"]
